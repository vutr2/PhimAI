"""Repository-wide pytest configuration.

Unit tests must be hermetic: they never see the developer's PHIMAI_* environment (the Makefile
exports .env for host tools). Only tests marked ``integration`` or ``e2e`` read real settings.
"""

from __future__ import annotations

import os

import pytest

from phimai.core.config import get_settings


@pytest.fixture(autouse=True)
def _isolate_phimai_environment(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    if request.node.get_closest_marker("integration") or request.node.get_closest_marker("e2e"):
        return
    for key in list(os.environ):
        if key.startswith("PHIMAI_"):
            monkeypatch.delenv(key)
    get_settings.cache_clear()
