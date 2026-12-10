"""Provider selection. Mock in non-production; live adapters do not exist yet and are refused."""

from __future__ import annotations

from phimai.core.config import ProviderMode, Settings
from phimai.core.errors import ConfigurationError, ProviderNotEnabledError
from phimai.providers.contracts import ProviderSet
from phimai.providers.mock import build_mock_providers


def build_providers(settings: Settings) -> ProviderSet:
    if settings.provider_mode is ProviderMode.MOCK:
        if settings.is_production:  # defence in depth: Settings already rejects this combination
            raise ConfigurationError("mock providers are forbidden in production")
        return build_mock_providers()
    raise ProviderNotEnabledError(
        "live providers require owner approval and verified vendor contracts (P08/P11)"
    )
