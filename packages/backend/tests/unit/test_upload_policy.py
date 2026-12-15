"""Upload policy: declared type, extension and magic bytes must agree; limits are the owner's."""

from __future__ import annotations

import pytest

from phimai.security.upload_policy import (
    MAX_BYTES,
    MIB,
    FileType,
    RejectReason,
    UploadKind,
    UploadRejectedError,
    check_content,
    sanitize_filename,
    type_for_declared,
)

DOCX_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def test_owner_limits() -> None:
    assert MAX_BYTES[UploadKind.SCRIPT] == 10 * MIB
    assert MAX_BYTES[UploadKind.REFERENCE_IMAGE] == 8 * MIB


@pytest.mark.parametrize(
    ("kind", "name", "content_type", "expected"),
    [
        (UploadKind.SCRIPT, "kich-ban.txt", "text/plain", FileType.TXT),
        (UploadKind.SCRIPT, "Kịch Bản.DOCX", DOCX_CT, FileType.DOCX),
        (UploadKind.SCRIPT, "a.pdf", "application/pdf", FileType.PDF),
        (UploadKind.REFERENCE_IMAGE, "a.jpeg", "image/jpeg", FileType.JPEG),
        (UploadKind.REFERENCE_IMAGE, "a.JPG", "image/jpeg", FileType.JPEG),
        (UploadKind.REFERENCE_IMAGE, "a.png", "image/png", FileType.PNG),
        (UploadKind.REFERENCE_IMAGE, "a.webp", "image/webp", FileType.WEBP),
    ],
)
def test_accepted_declarations(
    kind: UploadKind, name: str, content_type: str, expected: FileType
) -> None:
    assert type_for_declared(kind, name, content_type) is expected


@pytest.mark.parametrize(
    ("kind", "name", "content_type"),
    [
        (UploadKind.SCRIPT, "a.txt", "application/pdf"),  # extension and type disagree
        (UploadKind.SCRIPT, "a.png", "image/png"),  # image is not a script
        (UploadKind.REFERENCE_IMAGE, "a.pdf", "application/pdf"),
        (UploadKind.REFERENCE_IMAGE, "a.svg", "image/svg+xml"),  # SVG can carry script
        (UploadKind.REFERENCE_IMAGE, "a.gif", "image/gif"),
        (UploadKind.SCRIPT, "a.doc", "application/msword"),
        (UploadKind.SCRIPT, "a.txt.exe", "text/plain"),
        (UploadKind.SCRIPT, "a.txt", "text/plain; charset=utf-8"),
    ],
)
def test_rejected_declarations(kind: UploadKind, name: str, content_type: str) -> None:
    with pytest.raises(UploadRejectedError) as info:
        type_for_declared(kind, name, content_type)
    assert info.value.reason is RejectReason.UNSUPPORTED_TYPE


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\x\\kich ban.txt", "kich ban.txt"),
        ("a\x00b\u202e.txt", "ab.txt"),  # NUL and bidi override removed
        ("Ki\u0323ch.txt", "Kịch.txt"),  # NFC
        ("  .hidden.txt. ", "hidden.txt"),
        ("x" * 500, "x" * 200),
        ("///", ""),
    ],
)
def test_sanitize_filename(raw: str, expected: str) -> None:
    assert sanitize_filename(raw) == expected


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 16
PDF = b"%PDF-1.7\n"
ZIP = b"PK\x03\x04" + b"\0" * 16
WEBP = b"RIFF\0\0\0\0WEBPVP8 "


@pytest.mark.parametrize(
    ("expected", "data", "kind"),
    [
        (FileType.PNG, PNG, UploadKind.REFERENCE_IMAGE),
        (FileType.JPEG, JPEG, UploadKind.REFERENCE_IMAGE),
        (FileType.WEBP, WEBP, UploadKind.REFERENCE_IMAGE),
        (FileType.PDF, PDF, UploadKind.SCRIPT),
        (FileType.DOCX, ZIP, UploadKind.SCRIPT),
        (FileType.TXT, "Cảnh 1. Nội.".encode(), UploadKind.SCRIPT),
        (FileType.TXT, "\ufeffxin chào".encode("utf-16"), UploadKind.SCRIPT),
    ],
)
def test_content_matches(expected: FileType, data: bytes, kind: UploadKind) -> None:
    check_content(expected, data, kind)


@pytest.mark.parametrize(
    ("expected", "data", "kind", "reason"),
    [
        (FileType.JPEG, PNG, UploadKind.REFERENCE_IMAGE, RejectReason.TYPE_MISMATCH),
        (FileType.PNG, b"<svg onload=alert(1)>", UploadKind.REFERENCE_IMAGE, "type_mismatch"),
        (FileType.TXT, PDF, UploadKind.SCRIPT, RejectReason.TYPE_MISMATCH),  # disguised PDF
        (FileType.TXT, ZIP, UploadKind.SCRIPT, RejectReason.TYPE_MISMATCH),
        (FileType.TXT, b"MZ\x90\x00\x03\x00", UploadKind.SCRIPT, RejectReason.TYPE_MISMATCH),
        (FileType.PDF, b"", UploadKind.SCRIPT, RejectReason.EMPTY),
        (
            FileType.PNG,
            PNG + b"\0" * (8 * MIB),
            UploadKind.REFERENCE_IMAGE,
            RejectReason.TOO_LARGE,
        ),
    ],
)
def test_content_rejected(
    expected: FileType, data: bytes, kind: UploadKind, reason: RejectReason
) -> None:
    with pytest.raises(UploadRejectedError) as info:
        check_content(expected, data, kind)
    assert info.value.reason == reason
