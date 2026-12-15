"""clamd INSTREAM client against a fake clamd that checks the wire framing."""

from __future__ import annotations

import socket
import struct
import threading
from collections.abc import Callable, Iterator

import pytest

from phimai.security.clamav import ClamdScanner, ScannerUnavailableError

Reply = Callable[[bytes, bytes], bytes]


def _recv_exact(conn: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        part = conn.recv(size - len(data))
        if not part:
            raise ConnectionError("short read")
        data += part
    return data


class FakeClamd:
    def __init__(self, reply: Reply) -> None:
        self.reply = reply
        self.received: list[tuple[bytes, bytes]] = []
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                command = b""
                while not command.endswith(b"\0"):
                    command += conn.recv(1)
                payload = b""
                if command == b"zINSTREAM\0":
                    while True:
                        (size,) = struct.unpack("!L", _recv_exact(conn, 4))
                        if size == 0:
                            break
                        payload += _recv_exact(conn, size)
                self.received.append((command, payload))
                conn.sendall(self.reply(command, payload))

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def clamd() -> Iterator[Callable[[Reply], FakeClamd]]:
    servers: list[FakeClamd] = []

    def start(reply: Reply) -> FakeClamd:
        server = FakeClamd(reply)
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.close()


def test_clean_stream_is_framed_in_chunks(clamd: Callable[[Reply], FakeClamd]) -> None:
    server = clamd(lambda cmd, data: b"stream: OK\0")
    data = bytes(range(256)) * 1000  # 256 000 bytes: several 64 KiB chunks
    result = ClamdScanner("127.0.0.1", server.port, 5).scan(data)
    assert result.clean
    assert result.signature is None
    assert server.received == [(b"zINSTREAM\0", data)]


def test_detection_returns_signature(clamd: Callable[[Reply], FakeClamd]) -> None:
    server = clamd(lambda cmd, data: b"stream: Eicar-Test-Signature FOUND\0")
    result = ClamdScanner("127.0.0.1", server.port, 5).scan(b"x")
    assert not result.clean
    assert result.signature == "Eicar-Test-Signature"


@pytest.mark.parametrize(
    "reply",
    [b"INSTREAM size limit exceeded. ERROR\0", b"\0", b"stream: weird\0"],
)
def test_unexpected_reply_is_unavailable_never_clean(
    clamd: Callable[[Reply], FakeClamd], reply: bytes
) -> None:
    server = clamd(lambda cmd, data: reply)
    with pytest.raises(ScannerUnavailableError):
        ClamdScanner("127.0.0.1", server.port, 5).scan(b"x")


def test_unreachable_scanner_is_unavailable() -> None:
    probe = socket.create_server(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    with pytest.raises(ScannerUnavailableError):
        ClamdScanner("127.0.0.1", port, 1).scan(b"x")


def test_ping(clamd: Callable[[Reply], FakeClamd]) -> None:
    server = clamd(lambda cmd, data: b"PONG\0")
    assert ClamdScanner("127.0.0.1", server.port, 5).ping()
