"""Identity unit tests: Descope session verification with locally signed tokens (no network)."""

from __future__ import annotations

import json
import time
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from phimai.core.config import AuthMode, Settings
from phimai.core.errors import (
    AuthenticationUnavailableError,
    ConfigurationError,
    ForbiddenError,
    UnauthenticatedError,
)
from phimai.identity.factory import build_verifier
from phimai.identity.principal import IdentityProvider, VerifiedSubject
from phimai.identity.service import IdentityService
from phimai.identity.verifier import (
    DescopeSessionVerifier,
    TestIdentityVerifier,
    UnconfiguredVerifier,
)
from phimai.persistence.users import UserRecord

PROJECT_ID = "P2TestProject0000000000000"
KID = "test-key"
SETTINGS: dict[str, Any] = {
    "env": "test",
    "database_url": "postgresql+psycopg://u:p@127.0.0.1:5432/phimai",
    "redis_cache_url": "redis://:c@127.0.0.1:6379/0",
    "redis_broker_url": "redis://:b@127.0.0.1:6380/0",
}


def _key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


SIGNING_KEY = _key()
OTHER_KEY = _key()


def _jwk(private: rsa.RSAPrivateKey) -> dict[str, Any]:
    jwk = RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    return {**jwk, "kid": KID, "alg": "RS256", "use": "sig"}


def _token(
    *,
    key: rsa.RSAPrivateKey = SIGNING_KEY,
    drop: tuple[str, ...] = (),
    headers: dict[str, Any] | None = None,
    **overrides: Any,
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": "U2abcDEF123_-x",
        "iss": f"https://api.descope.com/{PROJECT_ID}",
        "aud": [PROJECT_ID],
        "drn": "DS",
        "iat": now,
        "exp": now + 600,
    }
    claims.update(overrides)
    for name in drop:
        claims.pop(name, None)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": KID, **(headers or {})})


@pytest.fixture
async def verifier() -> Any:
    v = DescopeSessionVerifier(PROJECT_ID, public_key=_jwk(SIGNING_KEY))
    yield v
    await v.aclose()


async def test_valid_session_token(verifier: DescopeSessionVerifier) -> None:
    result = await verifier.verify(_token())
    assert result == VerifiedSubject(IdentityProvider.DESCOPE, "U2abcDEF123_-x")


async def test_issuer_may_be_bare_project_id(verifier: DescopeSessionVerifier) -> None:
    assert (await verifier.verify(_token(iss=PROJECT_ID))).subject == "U2abcDEF123_-x"


@pytest.mark.parametrize(
    "token_factory",
    [
        pytest.param(lambda: _token(exp=int(time.time()) - 60), id="expired"),
        pytest.param(lambda: _token(nbf=int(time.time()) + 600), id="not-yet-valid"),
        pytest.param(lambda: _token(key=OTHER_KEY), id="signed-by-other-key"),
        pytest.param(lambda: _token(drn="DSR"), id="refresh-token"),
        pytest.param(lambda: _token(drop=("drn",)), id="no-token-type"),
        pytest.param(
            lambda: _token(iss="https://api.descope.com/POtherProject000"), id="other-iss"
        ),
        pytest.param(lambda: _token(iss=f"https://evil.example/{PROJECT_ID}x"), id="iss-suffix"),
        pytest.param(lambda: _token(drop=("iss",)), id="no-iss"),
        pytest.param(lambda: _token(aud=["POtherProject000"]), id="other-audience"),
        pytest.param(lambda: _token(drop=("sub",)), id="no-sub"),
        pytest.param(lambda: _token(sub="user@example.com"), id="sub-with-bad-chars"),
        pytest.param(lambda: _token(sub="x" * 129), id="sub-too-long"),
        pytest.param(lambda: _tamper(_token()), id="tampered-payload"),
        pytest.param(lambda: _hs256_confusion(), id="hs256-with-public-key"),
        pytest.param(lambda: _alg_none(), id="alg-none"),
        pytest.param(lambda: "a.b.c", id="garbage"),
        pytest.param(lambda: "", id="empty"),
        pytest.param(lambda: "not a jwt", id="not-jwt-shape"),
        pytest.param(lambda: "a" * 4000 + "." + "b" * 4000 + "." + "c" * 200, id="oversized"),
    ],
)
async def test_rejected_tokens(verifier: DescopeSessionVerifier, token_factory: Any) -> None:
    with pytest.raises(UnauthenticatedError):
        await verifier.verify(token_factory())


def _tamper(token: str) -> str:
    header, _payload, signature = token.split(".")
    other_payload = _token(sub="SomeoneElse").split(".")[1]
    return f"{header}.{other_payload}.{signature}"


def _hs256_confusion() -> str:
    # Classic alg confusion: HMAC "signed" with the public key bytes. Must not verify.
    now = int(time.time())
    claims = {"sub": "attacker", "iss": PROJECT_ID, "drn": "DS", "exp": now + 600}
    header = jwt.utils.base64url_encode(b'{"alg":"HS256","kid":"test-key","typ":"JWT"}').decode()
    payload = jwt.utils.base64url_encode(json.dumps(claims).encode()).decode()
    return f"{header}.{payload}.c2lnbmF0dXJl"


def _alg_none() -> str:
    header = jwt.utils.base64url_encode(b'{"alg":"none","kid":"test-key"}').decode()
    payload = jwt.utils.base64url_encode(b'{"sub":"attacker","drn":"DS"}').decode()
    return f"{header}.{payload}.c2ln"


async def test_test_identity_verifier() -> None:
    verifier = TestIdentityVerifier()
    assert await verifier.verify("test.alice") == VerifiedSubject(IdentityProvider.TEST, "alice")
    for bad in ("alice", "test.", "test.a b", "test." + "x" * 129, "Test.alice"):
        with pytest.raises(UnauthenticatedError):
            await verifier.verify(bad)


async def test_unconfigured_verifier_fails_closed_with_503() -> None:
    with pytest.raises(AuthenticationUnavailableError):
        await UnconfiguredVerifier().verify(_token())


def test_build_verifier_by_mode() -> None:
    assert isinstance(build_verifier(Settings(**SETTINGS, auth_mode="test")), TestIdentityVerifier)
    assert isinstance(build_verifier(Settings(**SETTINGS)), UnconfiguredVerifier)
    descope = build_verifier(Settings(**SETTINGS, descope_project_id=PROJECT_ID))
    assert isinstance(descope, DescopeSessionVerifier)


def test_test_identity_refused_outside_local_and_test() -> None:
    with pytest.raises(ValueError, match="test identity"):
        Settings(**{**SETTINGS, "env": "staging", "auth_mode": "test"})
    # Defence in depth: the factory re-checks even if settings were constructed unvalidated.
    forged = Settings.model_construct(**{**SETTINGS, "env": "staging"}, auth_mode=AuthMode.TEST)
    with pytest.raises(ConfigurationError):
        build_verifier(forged)


class FakeDirectory:
    def __init__(self, disabled: set[str] | None = None) -> None:
        self.ids: dict[tuple[str, str], UUID] = {}
        self.disabled = disabled or set()

    async def resolve(self, provider: str, subject: str) -> UUID | None:
        if subject in self.disabled:
            return None
        return self.ids.setdefault((provider, subject), uuid4())

    async def get(self, user_id: UUID) -> UserRecord | None:
        return None


async def test_service_maps_subject_to_stable_user_id() -> None:
    directory = FakeDirectory()
    service = IdentityService(TestIdentityVerifier(), directory)
    first = await service.authenticate("test.alice")
    again = await service.authenticate("test.alice")
    other = await service.authenticate("test.bob")
    assert first.user_id == again.user_id != other.user_id
    assert first.provider is IdentityProvider.TEST


async def test_service_rejects_disabled_account() -> None:
    service = IdentityService(TestIdentityVerifier(), FakeDirectory(disabled={"mallory"}))
    with pytest.raises(ForbiddenError):
        await service.authenticate("test.mallory")
