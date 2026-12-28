"""
Content-type sniffing, size limit, encrypted/corrupt PDF rejection. Runs before anything parses a file.

The type comes from the bytes, never the extension. Accepted: PDF, PNG, JPEG, Office Open XML (xlsx, docx) and
UTF-8 text (CSV, Markdown, plain). Rejected: executables, encrypted or corrupt PDFs, PDFs cut off in the download
(the end mark is missing and the file had to be repaired: pages at the end would be missing without a word), PDFs
with no pages, macro-enabled Office files (the prototype rejects rather than strips macros), other zips, binary
junk, empty and oversize files. No malware scanner is wired in the prototype: the result says "not configured" so the gap is
visible, and the AWS plan adds one (design §10.2).

Inputs:   file bytes, declared file name (kept only for messages), size limit
Outputs:  SafetyResult: ok, mime_type, reason, page_count, pages_with_text, malware_scan; has_usable_text()
Tests:    tests/test_file_safety.py: renamed .exe as .pdf is rejected
Design:   docs/design.md §4.1
Status:   done (see docs/file-ownership.md)
"""

import io
import zipfile
from dataclasses import dataclass

from app.config import settings

PDF, PNG, JPEG, CSV, MD, TXT = "application/pdf", "image/png", "image/jpeg", "text/csv", "text/markdown", "text/plain"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

_EXECUTABLE_MAGIC = (b"MZ", b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"#!")


@dataclass(frozen=True)
class SafetyResult:
    ok: bool
    mime_type: str | None
    reason: str | None = None
    page_count: int | None = None
    pages_with_text: int | None = None          # PDF pages with a usable text layer; the rest need OCR
    malware_scan: str = "not configured"


def has_usable_text(text: str, min_chars: int = 20) -> bool:
    """True if a page's text layer holds real text. Counts letters and digits only, so a layer of unmapped glyphs
    (control characters, as in e-paper scans) or a lone page number counts as no text: the page needs OCR."""
    return sum(1 for c in text if c.isalnum()) >= min_chars


_TAIL = 2048                                            # a whole PDF ends with its %%EOF mark


def _reject(reason: str, mime: str | None = None) -> SafetyResult:
    return SafetyResult(False, mime, reason)


def _check_pdf(data: bytes) -> SafetyResult:
    import pymupdf
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:  # PyMuPDF raises its own error types for damaged files
        return _reject(f"corrupt PDF ({type(e).__name__})", PDF)
    with doc:
        if doc.needs_pass or doc.is_encrypted:
            return _reject("encrypted PDF: ask the source for an unprotected copy", PDF)
        if doc.page_count == 0:
            return _reject("corrupt PDF: no pages", PDF)
        if doc.is_repaired and b"%%EOF" not in data[-_TAIL:]:      # it opens, with every page, some of them blank
            return _reject("incomplete PDF: the end of the file is missing, so it was cut off; download it again", PDF)
        try:
            with_text = sum(1 for page in doc if has_usable_text(page.get_text("text")))
        except Exception as e:
            return _reject(f"corrupt PDF: pages cannot be read ({type(e).__name__})", PDF)
        return SafetyResult(True, PDF, page_count=doc.page_count, pages_with_text=with_text)


def _check_zip(data: bytes) -> SafetyResult:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist())
    except zipfile.BadZipFile:
        return _reject("corrupt zip container")
    if "[Content_Types].xml" not in names:
        return _reject("zip archive is not a supported type (only xlsx and docx)")
    if any(n.lower().endswith("vbaproject.bin") for n in names):
        return _reject("macro-enabled Office file: save it without macros and upload again")
    if any(n.startswith("xl/") for n in names):
        return SafetyResult(True, XLSX)
    if any(n.startswith("word/") for n in names):
        return SafetyResult(True, DOCX)
    return _reject("Office file is not a supported type (only xlsx and docx)")


def _text_type(data: bytes, file_name: str) -> str | None:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    if any(c in text for c in "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x0e\x0f"):
        return None
    lines = [ln for ln in text.splitlines() if ln.strip()][:5]
    if lines and all(ln.count(",") >= 1 for ln in lines) and len({ln.count(",") for ln in lines}) <= 2:
        return CSV
    if text.lstrip().startswith("#") or file_name.lower().endswith(".md"):
        return MD
    return TXT


def check_file(data: bytes, file_name: str, *, max_bytes: int | None = None) -> SafetyResult:
    limit = settings.max_upload_mb * 1024 * 1024 if max_bytes is None else max_bytes
    if not data:
        return _reject("empty file")
    if len(data) > limit:
        return _reject(f"file is {len(data):,} bytes, over the size limit of {limit:,} bytes")
    if data.startswith(_EXECUTABLE_MAGIC):
        return _reject("executable or script content (whatever its file name says)")
    if data.startswith(b"%PDF-"):
        return _check_pdf(data)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return SafetyResult(True, PNG)
    if data.startswith(b"\xff\xd8\xff"):
        return SafetyResult(True, JPEG)
    if data.startswith(b"PK\x03\x04"):
        return _check_zip(data)
    mime = _text_type(data, file_name)
    if mime:
        return SafetyResult(True, mime)
    return _reject("not a supported type (PDF, PNG, JPEG, xlsx, docx, CSV or text)")
