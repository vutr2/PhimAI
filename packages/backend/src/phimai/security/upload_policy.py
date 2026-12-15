"""Upload policy (P02, owner-approved 2026-12-11): what may be uploaded, how big, and how it is
recognised. Declared type, file extension and magic bytes must all agree.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from enum import StrEnum

MIB = 1024 * 1024


class UploadKind(StrEnum):
    SCRIPT = "script"
    REFERENCE_IMAGE = "reference_image"


class FileType(StrEnum):
    TXT = "txt"
    DOCX = "docx"
    PDF = "pdf"
    JPEG = "jpeg"
    PNG = "png"
    WEBP = "webp"


@dataclass(frozen=True, slots=True)
class TypeRule:
    content_type: str
    extensions: tuple[str, ...]


TYPE_RULES: dict[FileType, TypeRule] = {
    FileType.TXT: TypeRule("text/plain", (".txt",)),
    FileType.DOCX: TypeRule(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document", (".docx",)
    ),
    FileType.PDF: TypeRule("application/pdf", (".pdf",)),
    FileType.JPEG: TypeRule("image/jpeg", (".jpg", ".jpeg")),
    FileType.PNG: TypeRule("image/png", (".png",)),
    FileType.WEBP: TypeRule("image/webp", (".webp",)),
}

KIND_TYPES: dict[UploadKind, frozenset[FileType]] = {
    UploadKind.SCRIPT: frozenset({FileType.TXT, FileType.DOCX, FileType.PDF}),
    UploadKind.REFERENCE_IMAGE: frozenset({FileType.JPEG, FileType.PNG, FileType.WEBP}),
}

MAX_BYTES: dict[UploadKind, int] = {
    UploadKind.SCRIPT: 10 * MIB,
    UploadKind.REFERENCE_IMAGE: 8 * MIB,
}

# Parser limits (decompression, pages, pixels, output). Initial values, not benchmarks.
MAX_TEXT_CHARS = 3_000_000
MAX_PDF_PAGES = 500
MAX_ZIP_ENTRIES = 2_000
MAX_ZIP_UNCOMPRESSED_BYTES = 100 * MIB
MAX_ZIP_RATIO = 100
MAX_IMAGE_PIXELS = 40_000_000
MAX_IMAGE_SIDE = 8_192
MAX_FILENAME_CHARS = 200


class RejectReason(StrEnum):
    TOO_LARGE = "too_large"
    SIZE_MISMATCH = "size_mismatch"
    TYPE_MISMATCH = "type_mismatch"
    UNSUPPORTED_TYPE = "unsupported_type"
    MALWARE = "malware"
    UNSAFE_ARCHIVE = "unsafe_archive"
    ENCRYPTED = "encrypted"
    TOO_MANY_PAGES = "too_many_pages"
    TOO_LONG = "too_long"
    EMPTY = "empty"
    UNSUPPORTED_ENCODING = "unsupported_encoding"
    PARSE_FAILED = "parse_failed"
    IMAGE_TOO_LARGE = "image_too_large"
    EXPIRED = "expired"
    PROJECT_DELETED = "project_deleted"


class UploadRejectedError(Exception):
    def __init__(self, reason: RejectReason, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason.value)
        self.reason = reason
        self.detail = detail


def sanitize_filename(raw: str) -> str:
    """Display name only (never a storage key): NFC, no paths or control characters, bounded."""
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C").strip(" .")
    return name[:MAX_FILENAME_CHARS]


def type_for_declared(kind: UploadKind, filename: str, content_type: str) -> FileType:
    """The single file type the declaration names, or reject. Content is checked later."""
    lowered = filename.lower()
    for file_type in KIND_TYPES[kind]:
        rule = TYPE_RULES[file_type]
        if content_type == rule.content_type and lowered.endswith(rule.extensions):
            return file_type
    raise UploadRejectedError(RejectReason.UNSUPPORTED_TYPE, f"{kind}: {content_type}")


def sniff(data: bytes) -> FileType | None:
    """Recognise binary formats by magic bytes. ``None`` means "no known binary signature"."""
    if data.startswith(b"%PDF-"):
        return FileType.PDF
    if data.startswith(b"PK\x03\x04"):
        return FileType.DOCX  # confirmed (or refused) by the archive inspection in the parser
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return FileType.PNG
    if data.startswith(b"\xff\xd8\xff"):
        return FileType.JPEG
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return FileType.WEBP
    return None


def check_content(expected: FileType, data: bytes, kind: UploadKind) -> None:
    if len(data) > MAX_BYTES[kind]:
        raise UploadRejectedError(RejectReason.TOO_LARGE)
    if not data:
        raise UploadRejectedError(RejectReason.EMPTY)
    found = sniff(data)
    if expected is FileType.TXT:
        if found is not None or (b"\x00" in data[:8192] and not _utf16_bom(data)):
            raise UploadRejectedError(RejectReason.TYPE_MISMATCH, "binary content in a text upload")
        return
    if found is not expected:
        raise UploadRejectedError(RejectReason.TYPE_MISMATCH, f"expected {expected}, found {found}")


def _utf16_bom(data: bytes) -> bool:
    return data.startswith((b"\xff\xfe", b"\xfe\xff"))
