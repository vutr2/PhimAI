"""Parser process for untrusted uploads. Run only through ``sandbox.run_parser``.

Reads one file from stdin and writes one JSON object to stdout. It runs in a separate process
with CPU, memory, file-size and descriptor limits, an empty environment and no writable files, so
a hostile document can at worst exhaust its own limits. It never opens network connections.

Output: {"ok": true, "text": ..., "pages": n} for scripts,
{"ok": true, "image_b64": ..., "content_type": ..., "width": w, "height": h} for images,
or {"ok": false, "reason": <RejectReason>, "detail": ...}.
"""

from __future__ import annotations

import base64
import io
import json
import sys
import unicodedata
import warnings
import zipfile
from typing import Any

from phimai.security.upload_policy import (
    MAX_IMAGE_PIXELS,
    MAX_IMAGE_SIDE,
    MAX_PDF_PAGES,
    MAX_TEXT_CHARS,
    MAX_ZIP_ENTRIES,
    MAX_ZIP_RATIO,
    MAX_ZIP_UNCOMPRESSED_BYTES,
    MIB,
    TYPE_RULES,
    FileType,
    RejectReason,
    UploadRejectedError,
)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def normalize_text(raw: str) -> str:
    text = unicodedata.normalize("NFC", raw.replace("\r\n", "\n").replace("\r", "\n"))
    text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c) != "Cc")
    text = "\n".join(line.rstrip() for line in text.split("\n")).strip()
    if not text:
        raise UploadRejectedError(RejectReason.EMPTY)
    if len(text) > MAX_TEXT_CHARS:
        raise UploadRejectedError(RejectReason.TOO_LONG, f"{len(text)} characters")
    return text


def parse_txt(data: bytes) -> dict[str, Any]:
    if data.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    else:
        encoding = "utf-8"
    try:
        decoded = data.decode(encoding)
    except UnicodeDecodeError:
        raise UploadRejectedError(RejectReason.UNSUPPORTED_ENCODING, "use UTF-8") from None
    return {"text": normalize_text(decoded), "pages": None}


def _inspect_zip(archive: zipfile.ZipFile) -> None:
    infos = archive.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise UploadRejectedError(RejectReason.UNSAFE_ARCHIVE, "too many entries")
    total = 0
    for info in infos:
        if info.flag_bits & 0x1:
            raise UploadRejectedError(RejectReason.ENCRYPTED)
        total += info.file_size
        if info.file_size > 0 and info.compress_size == 0:
            raise UploadRejectedError(RejectReason.UNSAFE_ARCHIVE, "invalid sizes")
        if info.compress_size and info.file_size / info.compress_size > MAX_ZIP_RATIO:
            raise UploadRejectedError(RejectReason.UNSAFE_ARCHIVE, "compression ratio")
        if info.filename.lower().endswith("vbaproject.bin"):
            raise UploadRejectedError(RejectReason.UNSAFE_ARCHIVE, "macros")
    if total > MAX_ZIP_UNCOMPRESSED_BYTES:
        raise UploadRejectedError(RejectReason.UNSAFE_ARCHIVE, "uncompressed size")


def parse_docx(data: bytes) -> dict[str, Any]:
    from defusedxml import ElementTree

    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise UploadRejectedError(RejectReason.TYPE_MISMATCH, "not a zip archive") from None
    with archive:
        _inspect_zip(archive)
        names = set(archive.namelist())
        if "word/document.xml" not in names or "[Content_Types].xml" not in names:
            raise UploadRejectedError(RejectReason.TYPE_MISMATCH, "not a Word document")
        with archive.open("word/document.xml") as handle:
            xml = handle.read(MAX_ZIP_UNCOMPRESSED_BYTES + 1)
    if len(xml) > MAX_ZIP_UNCOMPRESSED_BYTES:
        raise UploadRejectedError(RejectReason.UNSAFE_ARCHIVE, "document too large")
    try:
        root = ElementTree.fromstring(xml, forbid_dtd=True)
    except Exception as exc:  # noqa: BLE001 - any XML failure (incl. DTD/entity refusal) rejects
        raise UploadRejectedError(RejectReason.PARSE_FAILED, type(exc).__name__) from None
    paragraphs = []
    for paragraph in root.iter(f"{_W}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{_W}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{_W}tab":
                parts.append("\t")
            elif node.tag in {f"{_W}br", f"{_W}cr"}:
                parts.append("\n")
        paragraphs.append("".join(parts))
    return {"text": normalize_text("\n".join(paragraphs)), "pages": None}


def parse_pdf(data: bytes) -> dict[str, Any]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise UploadRejectedError(RejectReason.ENCRYPTED)
        count = len(reader.pages)
        if count > MAX_PDF_PAGES:
            raise UploadRejectedError(RejectReason.TOO_MANY_PAGES, str(count))
        texts = [page.extract_text() or "" for page in reader.pages]
    except PdfReadError as exc:
        raise UploadRejectedError(RejectReason.PARSE_FAILED, type(exc).__name__) from None
    return {"text": normalize_text("\n\n".join(texts)), "pages": count}


_PIL_FORMATS = {FileType.JPEG: "JPEG", FileType.PNG: "PNG", FileType.WEBP: "WEBP"}


def parse_image(file_type: FileType, data: bytes) -> dict[str, Any]:
    from PIL import Image, ImageOps, UnidentifiedImageError

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    expected = _PIL_FORMATS[file_type]
    try:
        with Image.open(io.BytesIO(data), formats=[expected]) as image:
            width, height = image.size
            if width > MAX_IMAGE_SIDE or height > MAX_IMAGE_SIDE:
                raise UploadRejectedError(RejectReason.IMAGE_TOO_LARGE, f"{width}x{height}")
            image.seek(0)  # first frame only (animated WebP/APNG)
            image.load()
            clean = ImageOps.exif_transpose(image)
            mode = "RGBA" if clean.mode in {"RGBA", "LA", "P", "PA"} else "RGB"
            if file_type is FileType.JPEG:
                mode = "RGB"
            clean = clean.convert(mode)
            out = io.BytesIO()
            # Re-encode without EXIF, XMP, ICC or text chunks: strips GPS and device metadata.
            if file_type is FileType.JPEG:
                clean.save(out, "JPEG", quality=92, optimize=True)
            elif file_type is FileType.PNG:
                clean.save(out, "PNG", optimize=True)
            else:
                clean.save(out, "WEBP", quality=90, method=4)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise UploadRejectedError(RejectReason.IMAGE_TOO_LARGE, "pixel count") from None
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise UploadRejectedError(RejectReason.PARSE_FAILED, type(exc).__name__) from None
    encoded = out.getvalue()
    return {
        "image_b64": base64.b64encode(encoded).decode("ascii"),
        "content_type": TYPE_RULES[file_type].content_type,
        "width": clean.width,
        "height": clean.height,
    }


def parse(file_type: FileType, data: bytes) -> dict[str, Any]:
    if file_type is FileType.TXT:
        return parse_txt(data)
    if file_type is FileType.DOCX:
        return parse_docx(data)
    if file_type is FileType.PDF:
        return parse_pdf(data)
    return parse_image(file_type, data)


def main() -> int:
    file_type = FileType(sys.argv[1])
    data = sys.stdin.buffer.read(10 * MIB + 1)
    try:
        result: dict[str, Any] = {"ok": True, **parse(file_type, data)}
    except UploadRejectedError as exc:
        result = {"ok": False, "reason": exc.reason.value, "detail": exc.detail[:200]}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
