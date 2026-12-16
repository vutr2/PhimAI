"""Provider selection. Mock in non-production; live adapters do not exist yet and are refused."""

from __future__ import annotations

from phimai.core.config import EmbeddingBackend, ProviderMode, RerankBackend, Settings
from phimai.core.errors import ConfigurationError, ProviderNotEnabledError
from phimai.providers.contracts import EmbeddingProvider, ProviderSet, RerankProvider
from phimai.providers.local import LocalEmbeddingProvider, LocalReranker
from phimai.providers.mock import MockEmbeddingProvider, MockReranker, build_mock_providers


def build_providers(settings: Settings) -> ProviderSet:
    if settings.provider_mode is ProviderMode.MOCK:
        if settings.is_production:  # defence in depth: Settings already rejects this combination
            raise ConfigurationError("mock providers are forbidden in production")
        return build_mock_providers()
    raise ProviderNotEnabledError(
        "live providers require owner approval and verified vendor contracts (P08/P11)"
    )


def build_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Embeddings are chosen separately from the other providers (ADR 0012)."""
    if settings.embedding_backend is EmbeddingBackend.LOCAL:
        if settings.embedder_url is None:  # Settings enforces it; never trust that silently
            raise ConfigurationError("local embeddings need embedder_url")
        return LocalEmbeddingProvider(
            settings.embedder_url,
            settings.embedding_model,
            settings.embedding_dimensions,
            settings.embedder_timeout_seconds,
        )
    if settings.is_production:  # defence in depth: Settings already rejects this combination
        raise ConfigurationError("mock embeddings are forbidden in production")
    return MockEmbeddingProvider()


def build_reranker(settings: Settings) -> RerankProvider:
    """Rerank is always on (owner decision 2026-12-16, ADR 0012): there is no "none"."""
    if settings.rerank_backend is RerankBackend.LOCAL:
        if settings.embedder_url is None:  # Settings enforces it; never trust that silently
            raise ConfigurationError("the local reranker needs embedder_url")
        return LocalReranker(
            settings.embedder_url, settings.rerank_model, settings.embedder_timeout_seconds
        )
    if settings.is_production:  # defence in depth: Settings already rejects this combination
        raise ConfigurationError("mock rerank is forbidden in production")
    return MockReranker()
