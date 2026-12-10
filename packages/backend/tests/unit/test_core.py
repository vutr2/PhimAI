from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from phimai.core.clock import FixedClock, SystemClock
from phimai.core.errors import DependencyUnavailableError, ErrorCode, NotFoundError
from phimai.core.ids import is_safe_request_id, new_request_id


def test_fixed_clock_advances_only_explicitly() -> None:
    clock = FixedClock(datetime(2026, 12, 5, tzinfo=UTC))
    start = clock.now()
    clock.advance(timedelta(minutes=5))
    assert clock.now() - start == timedelta(minutes=5)
    with pytest.raises(ValueError, match="timezone-aware"):
        FixedClock(datetime(2026, 12, 5))


def test_system_clock_is_utc() -> None:
    assert SystemClock().now().tzinfo is UTC


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        (new_request_id(), True),
        ("abc-DEF_12345", True),
        ("short", False),
        ("x" * 65, False),
        ("abc\nINJECTED log line", False),
        ("../../etc/passwd", False),
    ],
)
def test_request_id_validation(value: str, ok: bool) -> None:
    assert is_safe_request_id(value) is ok


def test_errors_carry_stable_codes_and_safe_messages() -> None:
    err = NotFoundError("project 123 missing for tenant 9")
    assert err.code is ErrorCode.NOT_FOUND
    assert err.http_status == 404
    assert err.safe_message == "Resource not found."
    assert DependencyUnavailableError().http_status == 503
