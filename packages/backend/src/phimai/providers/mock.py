"""Deterministic mock providers for local development, CI and staging.

Outputs depend only on request *content* (not ``operation_id``), so identical requests yield
byte-identical results. Media are small but structurally valid (PNG, WAV). The mock video provider
returns a JSON descriptor, not an MP4: real container output is produced by the render pipeline
(P09). Mocks make no network calls and cost nothing; they are refused in production.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import struct
import wave
import zlib
from array import array

from phimai.core.contracts import StrictModel
from phimai.providers.contracts import (
    AspectRatio,
    EmbeddingRequest,
    EmbeddingResponse,
    ImageRequest,
    LLMRequest,
    LLMResponse,
    MediaResult,
    OperationId,
    ProviderJobState,
    ProviderSet,
    RerankRequest,
    RerankResponse,
    SoundRequest,
    SpeechRequest,
    VideoJobStatus,
    VideoSubmitRequest,
)

MOCK_PROVIDER = "mock"
_AUDIO_SAMPLE_RATE = 16_000
_SPEECH_MS_PER_CHAR = 60
_SPEECH_MAX_MS = 30_000
_VIDEO_DIMENSIONS = {
    AspectRatio.PORTRAIT_9_16: (720, 1280),
    AspectRatio.LANDSCAPE_16_9: (1280, 720),
}


def _content_digest(request: StrictModel) -> bytes:
    payload = request.model_dump(mode="json", exclude={"operation_id"})
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).digest()


def _media(model: str, content_type: str, data: bytes, **dims: int | None) -> MediaResult:
    return MediaResult(
        provider=MOCK_PROVIDER,
        model=model,
        content_type=content_type,
        data=data,
        checksum_sha256=hashlib.sha256(data).hexdigest(),
        **dims,
    )


def solid_png(width: int, height: int, rgb: bytes) -> bytes:
    """Minimal valid 8-bit RGB PNG filled with one colour (streamed compression, bounded RAM)."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    row = b"\x00" + rgb * width
    compressor = zlib.compressobj(9)
    idat = b"".join(compressor.compress(row) for _ in range(height)) + compressor.flush()
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    )


def tone_wav(duration_ms: int, frequency_hz: float, amplitude: int = 2000) -> bytes:
    """Mono 16-bit PCM WAV containing a quiet sine tone."""
    frames = _AUDIO_SAMPLE_RATE * duration_ms // 1000
    step = 2 * math.pi * frequency_hz / _AUDIO_SAMPLE_RATE
    samples = array("h", (int(amplitude * math.sin(step * i)) for i in range(frames)))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(_AUDIO_SAMPLE_RATE)
        out.writeframes(samples.tobytes())
    return buffer.getvalue()


class MockLLMProvider:
    name = MOCK_PROVIDER

    async def complete(self, request: LLMRequest) -> LLMResponse:
        digest = _content_digest(request).hex()
        text = f"[mock-llm {request.model}] {digest[:16]}"
        input_words = sum(len(m.content.split()) for m in request.messages)
        input_words += len(request.system_prompt.split())
        return LLMResponse(
            provider=self.name,
            model=request.model,
            text=text,
            input_tokens=input_words,
            output_tokens=min(len(text.split()), request.max_output_tokens),
        )


class MockEmbeddingProvider:
    name = MOCK_PROVIDER

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        vectors = tuple(
            self._vector(request.model, text, request.dimensions) for text in request.texts
        )
        return EmbeddingResponse(
            provider=self.name,
            model=request.model,
            dimensions=request.dimensions,
            vectors=vectors,
            input_tokens=sum(len(text.split()) for text in request.texts),
        )

    @staticmethod
    def _vector(model: str, text: str, dimensions: int) -> tuple[float, ...]:
        raw: list[float] = []
        counter = 0
        seed = f"{model}\x00{text}".encode()
        while len(raw) < dimensions:
            block = hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
            raw.extend((byte - 127.5) / 127.5 for byte in block)
            counter += 1
        raw = raw[:dimensions]
        norm = math.sqrt(sum(value * value for value in raw)) or 1.0
        return tuple(value / norm for value in raw)


_WORD = re.compile(r"\w+")


class MockReranker:
    """Deterministic stand-in for the cross-encoder: the share of the query's words found in
    each document, in [0, 1]. Paired with mock embeddings only (Settings enforces it)."""

    name = MOCK_PROVIDER

    async def rerank(self, request: RerankRequest) -> RerankResponse:
        query = set(_WORD.findall(request.query.casefold()))
        scores = tuple(
            len(query & set(_WORD.findall(document.casefold()))) / len(query) if query else 0.0
            for document in request.documents
        )
        return RerankResponse(provider=self.name, model=request.model, scores=scores)


class MockImageProvider:
    name = MOCK_PROVIDER

    async def generate_image(self, request: ImageRequest) -> MediaResult:
        rgb = _content_digest(request)[:3]
        data = solid_png(request.width, request.height, rgb)
        return _media(request.model, "image/png", data, width=request.width, height=request.height)


class MockVideoProvider:
    """Simulates a remote asynchronous provider. Its job table stands in for vendor-side state.

    ``submit`` is idempotent per ``operation_id``; jobs complete after ``polls_until_complete``
    status calls so callers exercise the poll path.
    """

    name = MOCK_PROVIDER

    def __init__(self, polls_until_complete: int = 1) -> None:
        if polls_until_complete < 0:
            raise ValueError("polls_until_complete must be >= 0")
        self._polls_until_complete = polls_until_complete
        self._jobs: dict[str, tuple[VideoSubmitRequest, int]] = {}
        self._by_operation: dict[OperationId, str] = {}

    async def submit(self, request: VideoSubmitRequest) -> VideoJobStatus:
        existing = self._by_operation.get(request.operation_id)
        if existing is not None:
            return await self._status(existing, count_poll=False)
        job_id = "mockvid_" + hashlib.sha256(request.operation_id.encode()).hexdigest()[:24]
        self._jobs[job_id] = (request, 0)
        self._by_operation[request.operation_id] = job_id
        return VideoJobStatus(
            provider_job_id=job_id,
            operation_id=request.operation_id,
            state=ProviderJobState.SUBMITTED,
        )

    async def get_status(self, provider_job_id: str) -> VideoJobStatus:
        return await self._status(provider_job_id, count_poll=True)

    async def find_by_operation(self, operation_id: OperationId) -> VideoJobStatus | None:
        job_id = self._by_operation.get(operation_id)
        return None if job_id is None else await self._status(job_id, count_poll=False)

    async def _status(self, provider_job_id: str, *, count_poll: bool) -> VideoJobStatus:
        if provider_job_id not in self._jobs:
            return VideoJobStatus(
                provider_job_id=provider_job_id,
                operation_id="unknown",
                state=ProviderJobState.FAILED,
                error_code="job_not_found",
            )
        request, polls = self._jobs[provider_job_id]
        if count_poll:
            polls += 1
            self._jobs[provider_job_id] = (request, polls)
        if polls < self._polls_until_complete:
            state = ProviderJobState.RUNNING if polls else ProviderJobState.SUBMITTED
            return VideoJobStatus(
                provider_job_id=provider_job_id, operation_id=request.operation_id, state=state
            )
        width, height = _VIDEO_DIMENSIONS[request.aspect_ratio]
        descriptor = {
            "mock": True,
            "content_digest": _content_digest(request).hex(),
            "aspect_ratio": request.aspect_ratio.value,
            "duration_ms": request.duration_ms,
        }
        data = json.dumps(descriptor, sort_keys=True).encode()
        result = _media(
            request.model,
            "application/vnd.phimai.mock-video+json",
            data,
            width=width,
            height=height,
            duration_ms=request.duration_ms,
        )
        return VideoJobStatus(
            provider_job_id=provider_job_id,
            operation_id=request.operation_id,
            state=ProviderJobState.SUCCEEDED,
            result=result,
        )


class MockSpeechProvider:
    name = MOCK_PROVIDER

    async def synthesize(self, request: SpeechRequest) -> MediaResult:
        duration = min(max(len(request.text) * _SPEECH_MS_PER_CHAR, 500), _SPEECH_MAX_MS)
        frequency = 180 + _content_digest(request)[0]
        data = tone_wav(duration, frequency)
        return _media(request.model, "audio/wav", data, duration_ms=duration)


class MockSoundProvider:
    name = MOCK_PROVIDER

    async def generate_sound(self, request: SoundRequest) -> MediaResult:
        frequency = 300 + 4 * _content_digest(request)[0]
        data = tone_wav(request.duration_ms, frequency)
        return _media(request.model, "audio/wav", data, duration_ms=request.duration_ms)


def build_mock_providers(video_polls_until_complete: int = 1) -> ProviderSet:
    return ProviderSet(
        llm=MockLLMProvider(),
        embedding=MockEmbeddingProvider(),
        image=MockImageProvider(),
        video=MockVideoProvider(polls_until_complete=video_polls_until_complete),
        speech=MockSpeechProvider(),
        sound=MockSoundProvider(),
    )
