"""Build the configured identity service. Called only by composition roots."""

from __future__ import annotations

from phimai.core.config import AuthMode, Environment, Settings
from phimai.core.errors import ConfigurationError
from phimai.identity.service import IdentityService, UserDirectory
from phimai.identity.verifier import (
    DescopeSessionVerifier,
    SessionVerifier,
    TestIdentityVerifier,
    UnconfiguredVerifier,
)


def build_verifier(settings: Settings) -> SessionVerifier:
    if settings.auth_mode is AuthMode.TEST:
        # Settings already refuse test mode outside local/test; checked again here.
        if settings.env not in {Environment.LOCAL, Environment.TEST}:
            raise ConfigurationError("test identity requested outside local/test")
        return TestIdentityVerifier()
    if settings.descope_project_id is None:
        return UnconfiguredVerifier()
    return DescopeSessionVerifier(settings.descope_project_id)


def build_identity_service(settings: Settings, directory: UserDirectory) -> IdentityService:
    return IdentityService(build_verifier(settings), directory)
