"""Run the upload parser in a separate, resource-limited process (handouts §6, skills S03).

Limits per run: CPU seconds, address space (Linux), no file writes (RLIMIT_FSIZE 0), few file
descriptors, no core dumps, an empty environment, isolated interpreter (-I -B) and a wall-clock
timeout. A run that hits a limit is a rejected upload, not a retry.

Not yet enforced at OS level: network isolation (the parser never opens sockets, but a namespace
or a network-less container is still needed before production; ADR 0009).
macOS cannot cap address space; the memory limit applies on Linux (the worker container).
"""

from __future__ import annotations

import json
import subprocess  # nosec B404
import sys
from dataclasses import dataclass
from typing import Any

from phimai.security.upload_policy import FileType, RejectReason, UploadRejectedError

CPU_SECONDS = 20
WALL_SECONDS = 30
MEMORY_BYTES = 1024 * 1024 * 1024
MAX_OUTPUT_BYTES = 40 * 1024 * 1024
# The whole child environment: nothing from the worker (database URL, keys) is inherited.
CHILD_ENV = {"LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}


@dataclass(frozen=True, slots=True)
class ParseOutput:
    text: str | None = None
    pages: int | None = None
    image_b64: str | None = None
    content_type: str | None = None
    width: int | None = None
    height: int | None = None


def _apply_limits() -> None:  # runs in the child between fork and exec
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS + 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))


def run_parser(
    file_type: FileType, data: bytes, *, wall_seconds: float = WALL_SECONDS
) -> ParseOutput:
    argv = [sys.executable, "-I", "-B", "-m", "phimai.security.parse_worker", file_type.value]
    try:
        # Fixed argv (this interpreter and a module name), no shell, nothing from the upload.
        completed = subprocess.run(  # noqa: S603  # nosec B603
            argv,
            input=data,
            capture_output=True,
            timeout=wall_seconds,
            env=CHILD_ENV,
            preexec_fn=_apply_limits,
            close_fds=True,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise UploadRejectedError(RejectReason.PARSE_FAILED, "time limit") from None
    if completed.returncode != 0:
        raise UploadRejectedError(RejectReason.PARSE_FAILED, f"parser exit {completed.returncode}")
    if len(completed.stdout) > MAX_OUTPUT_BYTES:
        raise UploadRejectedError(RejectReason.PARSE_FAILED, "output too large")
    try:
        result: dict[str, Any] = json.loads(completed.stdout)
    except ValueError:
        raise UploadRejectedError(RejectReason.PARSE_FAILED, "unreadable parser output") from None
    if not isinstance(result, dict):
        raise UploadRejectedError(RejectReason.PARSE_FAILED, "unreadable parser output")
    if result.get("ok") is not True:
        try:
            reason = RejectReason(str(result.get("reason")))
        except ValueError:
            reason = RejectReason.PARSE_FAILED
        raise UploadRejectedError(reason, str(result.get("detail", ""))[:200])
    return ParseOutput(
        text=result.get("text"),
        pages=result.get("pages"),
        image_b64=result.get("image_b64"),
        content_type=result.get("content_type"),
        width=result.get("width"),
        height=result.get("height"),
    )
