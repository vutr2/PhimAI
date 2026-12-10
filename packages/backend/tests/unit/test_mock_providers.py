from __future__ import annotations

import hashlib
import io
import math
import struct
import wave
import zlib
from typing import Any

import pytest
from pydantic import ValidationError

from phimai.core.config import Settings
from phimai.core.errors import ProviderNotEnabledError
from phimai.providers.contracts import (
    AspectRatio,
    ChatMessage,
    EmbeddingRequest,
    ImageRequest,
    LLMRequest,
    ProviderJobState,
    SoundRequest,
    SpeechRequest,
    VideoSubmitRequest,
)
from phimai.providers.factory import build_providers
from phimai.providers.mock import (
    MockEmbeddingProvider,
    MockImageProvider,
    MockLLMProvider,
    MockSoundProvider,
    MockSpeechProvider,
    MockVideoProvider,
    build_mock_providers,
)

SETTINGS: dict[str, Any] = {
    "env": "local",
    "database_url": "postgresql+psycopg://u:p@127.0.0.1:5432/phimai",
    "redis_cache_url": "redis://:p@127.0.0.1:6379/0",
    "redis_broker_url": "redis://:p@127.0.0.1:6380/0",
}


async def test_llm_is_deterministic_and_ignores_operation_id() -> None:
    provider = MockLLMProvider()
    base = {
        "model": "mock-llm-v1",
        "system_prompt": "Bạn là đạo diễn.",
        "messages": (ChatMessage(role="user", content="Viết kịch bản 30 giây"),),
        "max_output_tokens": 256,
    }
    first = await provider.complete(LLMRequest(operation_id="op-1", **base))
    second = await provider.complete(LLMRequest(operation_id="op-2", **base))
    assert first == second
    assert first.provider == "mock"
    assert first.input_tokens > 0


async def test_embeddings_are_unit_vectors_and_deterministic() -> None:
    provider = MockEmbeddingProvider()
    request = EmbeddingRequest(
        operation_id="op", model="mock-embed-v1", texts=("Cảnh 1", "Cảnh 2"), dimensions=64
    )
    first = await provider.embed(request)
    again = await provider.embed(request)
    assert first.vectors == again.vectors
    assert first.vectors[0] != first.vectors[1]
    for vector in first.vectors:
        assert len(vector) == 64
        assert math.isclose(math.sqrt(sum(v * v for v in vector)), 1.0, rel_tol=1e-9)


async def test_image_is_valid_png_with_requested_size() -> None:
    result = await MockImageProvider().generate_image(
        ImageRequest(
            operation_id="op", model="mock-image-v1", prompt="hoàng hôn", width=96, height=64
        )
    )
    assert result.content_type == "image/png"
    assert result.data.startswith(b"\x89PNG\r\n\x1a\n")
    width, height = struct.unpack(">II", result.data[16:24])
    assert (width, height) == (96, 64) == (result.width, result.height)
    assert hashlib.sha256(result.data).hexdigest() == result.checksum_sha256
    idat_len = struct.unpack(">I", result.data[33:37])[0]
    raw = zlib.decompress(result.data[41 : 41 + idat_len])
    assert len(raw) == 64 * (1 + 96 * 3)


async def test_video_async_lifecycle_is_idempotent_and_reconcilable() -> None:
    provider = MockVideoProvider(polls_until_complete=2)
    request = VideoSubmitRequest(
        operation_id="op-v1",
        model="mock-video-v1",
        prompt="Nhân vật bước vào phòng",
        aspect_ratio=AspectRatio.PORTRAIT_9_16,
        duration_ms=4000,
    )
    assert await provider.find_by_operation("op-v1") is None
    submitted = await provider.submit(request)
    assert submitted.state is ProviderJobState.SUBMITTED
    duplicate = await provider.submit(request)
    assert duplicate.provider_job_id == submitted.provider_job_id

    first_poll = await provider.get_status(submitted.provider_job_id)
    assert first_poll.state is ProviderJobState.RUNNING
    done = await provider.get_status(submitted.provider_job_id)
    assert done.state is ProviderJobState.SUCCEEDED
    assert done.result is not None
    assert (done.result.width, done.result.height, done.result.duration_ms) == (720, 1280, 4000)

    reconciled = await provider.find_by_operation("op-v1")
    assert reconciled is not None
    assert reconciled.state is ProviderJobState.SUCCEEDED

    missing = await provider.get_status("does-not-exist")
    assert missing.state is ProviderJobState.FAILED


async def test_speech_and_sound_are_valid_wav_with_expected_duration() -> None:
    speech = await MockSpeechProvider().synthesize(
        SpeechRequest(operation_id="op", model="mock-tts-v1", voice_id="voice-a", text="Xin chào")
    )
    sound = await MockSoundProvider().generate_sound(
        SoundRequest(operation_id="op", model="mock-sfx-v1", prompt="mưa rơi", duration_ms=1500)
    )
    for result in (speech, sound):
        with wave.open(io.BytesIO(result.data)) as wav:
            measured_ms = wav.getnframes() * 1000 // wav.getframerate()
        assert measured_ms == result.duration_ms
    assert sound.duration_ms == 1500


def test_contracts_reject_unknown_and_out_of_range_fields() -> None:
    with pytest.raises(ValidationError):
        ImageRequest(operation_id="op", model="m", prompt="p", width=10, height=64)
    with pytest.raises(ValidationError):
        VideoSubmitRequest(
            operation_id="op", model="m", prompt="p", aspect_ratio="4:3", duration_ms=4000
        )
    with pytest.raises(ValidationError):
        SpeechRequest(operation_id="op", model="m", voice_id="v", text="hi", url="http://evil")  # type: ignore[call-arg]


def test_factory_returns_mocks_and_refuses_live() -> None:
    providers = build_providers(Settings(**SETTINGS))
    assert providers.llm.name == "mock"
    with pytest.raises(ProviderNotEnabledError):
        build_providers(Settings(**{**SETTINGS, "provider_mode": "live"}))


def test_build_mock_providers_complete_set() -> None:
    providers = build_mock_providers()
    assert {
        providers.llm.name,
        providers.embedding.name,
        providers.image.name,
        providers.video.name,
        providers.speech.name,
        providers.sound.name,
    } == {"mock"}
