"""Typed provider request/response contracts and adapter protocols.

``operation_id`` is the durable operation identifier recorded before the call; adapters forward it
as an idempotency key where the vendor supports one.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol

from pydantic import Field

from phimai.core.contracts import StrictModel

MAX_MEDIA_BYTES = 200 * 1024 * 1024
OperationId = str


class AspectRatio(StrEnum):
    PORTRAIT_9_16 = "9:16"
    LANDSCAPE_16_9 = "16:9"


class ProviderJobState(StrEnum):
    SUBMITTED = "submitted"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ChatMessage(StrictModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=200_000)


class LLMRequest(StrictModel):
    operation_id: OperationId = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=100)
    system_prompt: str = Field(max_length=100_000)
    messages: tuple[ChatMessage, ...] = Field(min_length=1, max_length=200)
    max_output_tokens: int = Field(ge=1, le=32_000)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)


class LLMResponse(StrictModel):
    provider: str
    model: str
    text: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class EmbeddingRequest(StrictModel):
    operation_id: OperationId = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=100)
    texts: tuple[str, ...] = Field(min_length=1, max_length=256)
    dimensions: int = Field(ge=8, le=4096)


class EmbeddingResponse(StrictModel):
    provider: str
    model: str
    dimensions: int
    vectors: tuple[tuple[float, ...], ...]
    input_tokens: int = Field(ge=0)


class RerankRequest(StrictModel):
    operation_id: OperationId = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=100)
    query: str = Field(min_length=1, max_length=4000)
    documents: tuple[str, ...] = Field(min_length=1, max_length=100)


class RerankResponse(StrictModel):
    provider: str
    model: str
    scores: tuple[float, ...]


class MediaResult(StrictModel):
    """Bytes returned by a provider. Callers still validate type/size/duration before storing."""

    provider: str
    model: str
    content_type: str
    data: bytes = Field(max_length=MAX_MEDIA_BYTES)
    checksum_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    duration_ms: int | None = Field(default=None, ge=0)


class ImageRequest(StrictModel):
    operation_id: OperationId = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=1, max_length=4000)
    width: int = Field(ge=64, le=4096)
    height: int = Field(ge=64, le=4096)
    seed: int | None = Field(default=None, ge=0)
    reference_asset_ids: tuple[str, ...] = Field(default=(), max_length=8)


class VideoSubmitRequest(StrictModel):
    operation_id: OperationId = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=1, max_length=4000)
    aspect_ratio: AspectRatio
    duration_ms: int = Field(ge=1000, le=15_000)
    seed: int | None = Field(default=None, ge=0)
    reference_asset_ids: tuple[str, ...] = Field(default=(), max_length=8)


class VideoJobStatus(StrictModel):
    provider_job_id: str
    operation_id: OperationId
    state: ProviderJobState
    result: MediaResult | None = None
    error_code: str | None = None


class SpeechRequest(StrictModel):
    operation_id: OperationId = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=100)
    voice_id: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=5000)
    language: str = Field(default="vi", pattern=r"^[a-z]{2}$")


class SoundRequest(StrictModel):
    operation_id: OperationId = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=1, max_length=1000)
    duration_ms: int = Field(ge=500, le=30_000)


class LLMProvider(Protocol):
    name: str

    async def complete(self, request: LLMRequest) -> LLMResponse: ...


class EmbeddingProvider(Protocol):
    name: str

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse: ...


class RerankProvider(Protocol):
    name: str

    async def rerank(self, request: RerankRequest) -> RerankResponse: ...


class ImageProvider(Protocol):
    name: str

    async def generate_image(self, request: ImageRequest) -> MediaResult: ...


class VideoProvider(Protocol):
    """Asynchronous provider: submit, then poll or receive an authenticated callback."""

    name: str

    async def submit(self, request: VideoSubmitRequest) -> VideoJobStatus: ...

    async def get_status(self, provider_job_id: str) -> VideoJobStatus: ...

    async def find_by_operation(self, operation_id: OperationId) -> VideoJobStatus | None:
        """Reconcile an unknown submission outcome before any retry (handouts §9)."""
        ...


class SpeechProvider(Protocol):
    name: str

    async def synthesize(self, request: SpeechRequest) -> MediaResult: ...


class SoundProvider(Protocol):
    name: str

    async def generate_sound(self, request: SoundRequest) -> MediaResult: ...


@dataclass(frozen=True, slots=True)
class ProviderSet:
    llm: LLMProvider
    embedding: EmbeddingProvider
    image: ImageProvider
    video: VideoProvider
    speech: SpeechProvider
    sound: SoundProvider
