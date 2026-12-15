"""The sandboxed parser: real files in a child process with resource limits (no mocks)."""

from __future__ import annotations

import base64
import io
import sys
import zipfile
from pathlib import Path

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from pypdf import PdfWriter

from phimai.security.sandbox import ParseOutput, run_parser
from phimai.security.upload_policy import FileType, RejectReason, UploadRejectedError

CONTENT_TYPES = (
    '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
    'content-types"/>'
)
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def docx(body: str, extra: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        document = f"<w:document {W}><w:body>{body}</w:body></w:document>"
        archive.writestr("word/document.xml", document)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def paragraph(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def text_pdf(text: str) -> bytes:
    """A one-page PDF with real text, assembled by hand (xref offsets computed)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n".encode()
    out += f"startxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def rejected(file_type: FileType, data: bytes) -> RejectReason:
    with pytest.raises(UploadRejectedError) as info:
        run_parser(file_type, data)
    return info.value.reason


# ---- text ------------------------------------------------------------------------------------


def test_txt_utf8_normalised_to_nfc() -> None:
    raw = "Cảnh 1.\r\nNỘI - NGÀY\x07\r\n\r\n".encode()
    out = run_parser(FileType.TXT, raw)
    assert out.text == "Cảnh 1.\nNỘI - NGÀY"
    assert out.text is not None
    assert "̉" not in out.text


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
def test_txt_bom_encodings(encoding: str) -> None:
    assert run_parser(FileType.TXT, "Xin chào".encode(encoding)).text == "Xin chào"


def test_txt_rejects_non_utf8() -> None:
    assert rejected(FileType.TXT, "Xin chào".encode("cp1258")) is RejectReason.UNSUPPORTED_ENCODING


def test_txt_rejects_whitespace_only() -> None:
    assert rejected(FileType.TXT, b" \n\t \r\n") is RejectReason.EMPTY


# ---- docx ------------------------------------------------------------------------------------


def test_docx_text_extracted() -> None:
    out = run_parser(FileType.DOCX, docx(paragraph("Cảnh 1") + paragraph("Mai bước vào.")))
    assert out.text == "Cảnh 1\nMai bước vào."


def test_docx_rejects_macros() -> None:
    data = docx(paragraph("x"), {"word/vbaProject.bin": b"macro"})
    assert rejected(FileType.DOCX, data) is RejectReason.UNSAFE_ARCHIVE


def test_docx_rejects_compression_bomb() -> None:
    data = docx(paragraph("x"), {"word/media/pad.bin": b"\0" * (5 * 1024 * 1024)})
    assert rejected(FileType.DOCX, data) is RejectReason.UNSAFE_ARCHIVE


def test_docx_rejects_too_many_entries() -> None:
    data = docx(paragraph("x"), {f"customXml/item{i}.xml": b"<a/>" for i in range(2001)})
    assert rejected(FileType.DOCX, data) is RejectReason.UNSAFE_ARCHIVE


def test_docx_rejects_xml_entities() -> None:
    body = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        f"<w:document {W}><w:body>{paragraph('&x;')}</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("word/document.xml", body)
    assert rejected(FileType.DOCX, buffer.getvalue()) is RejectReason.PARSE_FAILED


def test_docx_rejects_plain_zip() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("readme.txt", "hi")
    assert rejected(FileType.DOCX, buffer.getvalue()) is RejectReason.TYPE_MISMATCH


# ---- pdf -------------------------------------------------------------------------------------


def test_pdf_text_and_pages() -> None:
    out = run_parser(FileType.PDF, text_pdf("Scene 1. Mai enters."))
    assert out.pages == 1
    assert out.text == "Scene 1. Mai enters."


def test_pdf_without_text_is_empty() -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    assert rejected(FileType.PDF, buffer.getvalue()) is RejectReason.EMPTY


def test_pdf_encrypted_rejected() -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("secret")
    buffer = io.BytesIO()
    writer.write(buffer)
    assert rejected(FileType.PDF, buffer.getvalue()) is RejectReason.ENCRYPTED


def test_pdf_too_many_pages() -> None:
    writer = PdfWriter()
    for _ in range(501):
        writer.add_blank_page(width=10, height=10)
    buffer = io.BytesIO()
    writer.write(buffer)
    assert rejected(FileType.PDF, buffer.getvalue()) is RejectReason.TOO_MANY_PAGES


def test_pdf_garbage_rejected() -> None:
    assert rejected(FileType.PDF, b"%PDF-1.7\n" + b"\xff" * 2000) is RejectReason.PARSE_FAILED


# ---- images ----------------------------------------------------------------------------------


def _image_bytes(fmt: str, size: tuple[int, int] = (64, 48), **save: object) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buffer, fmt, **save)
    return buffer.getvalue()


def _decoded(out: ParseOutput) -> Image.Image:
    assert out.image_b64 is not None
    return Image.open(io.BytesIO(base64.b64decode(out.image_b64)))


def test_jpeg_reencoded_without_exif() -> None:
    exif = Image.Exif()
    exif[0x010F] = "SecretCam"  # Make
    exif[0x8825] = {2: (10.0, 0.0, 0.0)}  # GPS IFD
    data = _image_bytes("JPEG", exif=exif.tobytes())
    out = run_parser(FileType.JPEG, data)
    assert (out.width, out.height, out.content_type) == (64, 48, "image/jpeg")
    image = _decoded(out)
    assert image.format == "JPEG"
    assert not image.getexif()
    assert b"SecretCam" not in base64.b64decode(out.image_b64 or "")


def test_png_text_chunks_removed() -> None:
    info = PngInfo()
    info.add_text("Comment", "home address")
    out = run_parser(FileType.PNG, _image_bytes("PNG", pnginfo=info))
    image = _decoded(out)
    assert image.format == "PNG"
    assert "Comment" not in image.info


def test_webp_roundtrip() -> None:
    out = run_parser(FileType.WEBP, _image_bytes("WEBP"))
    assert _decoded(out).format == "WEBP"


def test_image_declared_type_must_match_decoder() -> None:
    assert rejected(FileType.JPEG, _image_bytes("PNG")) is RejectReason.PARSE_FAILED


def test_image_side_limit() -> None:
    buffer = io.BytesIO()
    Image.new("1", (9000, 1)).save(buffer, "PNG")
    assert rejected(FileType.PNG, buffer.getvalue()) is RejectReason.IMAGE_TOO_LARGE


def test_image_pixel_bomb() -> None:
    buffer = io.BytesIO()
    Image.new("1", (8000, 8000)).save(buffer, "PNG")  # 64 M pixels, a few KB compressed
    assert len(buffer.getvalue()) < 100_000
    assert rejected(FileType.PNG, buffer.getvalue()) is RejectReason.IMAGE_TOO_LARGE


def test_truncated_image_rejected() -> None:
    assert rejected(FileType.PNG, _image_bytes("PNG")[:40]) is RejectReason.PARSE_FAILED


# ---- process limits --------------------------------------------------------------------------


def test_wall_clock_limit() -> None:
    with pytest.raises(UploadRejectedError) as info:
        run_parser(FileType.TXT, b"hello", wall_seconds=0.001)
    assert info.value.reason is RejectReason.PARSE_FAILED


def test_child_gets_empty_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PHIMAI_DATABASE_URL", "postgresql://secret")
    # The parser never sees the parent's environment: run a probe through the same mechanism.
    import subprocess

    from phimai.security import sandbox

    seen = subprocess.run(
        [sys.executable, "-I", "-c", "import os; print(sorted(os.environ))"],
        env=sandbox.CHILD_ENV,
        preexec_fn=sandbox._apply_limits,
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    assert "PHIMAI_DATABASE_URL" not in seen


def test_child_cannot_write_files(tmp_path: Path) -> None:
    import subprocess

    from phimai.security import sandbox

    target = f"{tmp_path}/out.bin"
    result = subprocess.run(  # noqa: S603 - fixed argv
        [
            sys.executable,
            "-I",
            "-c",
            f"import os, signal; signal.signal(signal.SIGXFSZ, signal.SIG_IGN); "
            f"fd = os.open({target!r}, os.O_WRONLY | os.O_CREAT); os.write(fd, b'x' * 10)",
        ],
        env={},
        preexec_fn=sandbox._apply_limits,
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0
    assert b"File too large" in result.stderr  # EFBIG: not one byte written
    assert (tmp_path / "out.bin").stat().st_size == 0


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="RLIMIT_AS is Linux-only")
def test_child_memory_capped() -> None:
    import subprocess

    from phimai.security import sandbox

    result = subprocess.run(
        [sys.executable, "-I", "-c", "x = bytearray(2 * 1024**3)"],
        env={},
        preexec_fn=sandbox._apply_limits,
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0
    assert b"MemoryError" in result.stderr
