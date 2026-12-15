"""Minimal clamd client (INSTREAM over TCP). No third-party library; the protocol is small.

clamd replies ``stream: OK`` for clean data or ``stream: <signature> FOUND`` for a detection.
Anything else (timeouts, size limit errors, unknown replies) raises ``ScannerUnavailableError``:
the upload stays unpromoted and is retried, never accepted unscanned.
"""

from __future__ import annotations

import socket
import struct
from dataclasses import dataclass

_CHUNK = 64 * 1024


class ScannerUnavailableError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class ScanResult:
    clean: bool
    signature: str | None = None


class ClamdScanner:
    def __init__(self, host: str, port: int = 3310, timeout_seconds: float = 30.0) -> None:
        self._address = (host, port)
        self._timeout = timeout_seconds

    def _exchange(self, payload_chunks: list[bytes], command: bytes) -> str:
        try:
            with socket.create_connection(self._address, timeout=self._timeout) as sock:
                sock.sendall(command)
                for chunk in payload_chunks:
                    sock.sendall(chunk)
                reply = bytearray()
                while not reply.endswith(b"\0") and len(reply) < 4096:
                    part = sock.recv(4096)
                    if not part:
                        break
                    reply.extend(part)
        except OSError as exc:
            raise ScannerUnavailableError(f"clamd unreachable: {type(exc).__name__}") from exc
        return bytes(reply).rstrip(b"\0").decode("utf-8", "replace").strip()

    def ping(self) -> bool:
        return self._exchange([], b"zPING\0") == "PONG"

    def scan(self, data: bytes) -> ScanResult:
        chunks = [
            struct.pack("!L", len(piece)) + piece
            for piece in (data[i : i + _CHUNK] for i in range(0, len(data), _CHUNK))
        ]
        chunks.append(struct.pack("!L", 0))
        reply = self._exchange(chunks, b"zINSTREAM\0")
        if reply == "stream: OK":
            return ScanResult(clean=True)
        if reply.startswith("stream: ") and reply.endswith(" FOUND"):
            signature = reply.removeprefix("stream: ").removesuffix(" FOUND").strip()
            return ScanResult(clean=False, signature=signature[:200])
        raise ScannerUnavailableError(f"unexpected clamd reply: {reply[:120]!r}")
