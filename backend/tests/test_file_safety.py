"""File safety checks before parsing (design §4.1): type from content, size limit, encrypted or corrupt PDFs and
macro-enabled Office files rejected. Fixtures are built in memory; no real documents are needed."""

import io
import zipfile

import pymupdf
import pytest

from app.pipeline.s1_ingest.file_safety import check_file


def make_pdf(pages: int = 2, text: str = "Red Herring Prospectus", **save_kw) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"{text} page {i + 1}")
    return doc.tobytes(**save_kw)


def make_zip(names: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in names.items():
            z.writestr(name, data)
    return buf.getvalue()


OOXML_XLSX = {"[Content_Types].xml": b"<Types/>", "xl/workbook.xml": b"<workbook/>"}


def test_valid_pdf_passes_with_page_count():
    r = check_file(make_pdf(3), "rhp.pdf")
    assert r.ok and r.mime_type == "application/pdf" and r.page_count == 3 and r.reason is None


def test_renamed_exe_is_rejected():
    r = check_file(b"MZ\x90\x00" + b"\x00" * 200, "rhp.pdf")
    assert not r.ok and "executable" in r.reason


def test_extension_is_ignored_type_comes_from_content():
    r = check_file(make_pdf(1), "exposure.csv")
    assert r.ok and r.mime_type == "application/pdf"


def test_encrypted_pdf_is_rejected():
    data = make_pdf(1, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    r = check_file(data, "locked.pdf")
    assert not r.ok and "encrypted" in r.reason


def test_corrupt_pdf_is_rejected():
    r = check_file(b"%PDF-1.7\n" + b"\x00garbage" * 50, "broken.pdf")
    assert not r.ok and ("corrupt" in r.reason or "no pages" in r.reason)


def test_a_cut_off_pdf_is_rejected_though_it_still_opens():
    """Half a download of an RHP opened with all 441 pages, 33 of them blank, and was accepted."""
    data = make_pdf(40)
    short = data[:int(len(data) * 0.9)]
    with pymupdf.open(stream=short, filetype="pdf") as doc:
        assert doc.page_count == 40 and doc.is_repaired
    r = check_file(short, "rhp.pdf")
    assert not r.ok and "incomplete PDF" in r.reason and "download it again" in r.reason
    assert check_file(data + b"\n" * 20, "rhp.pdf").ok                # bytes after the end mark do no harm


def test_oversize_file_is_rejected():
    r = check_file(make_pdf(1), "rhp.pdf", max_bytes=100)
    assert not r.ok and "size limit" in r.reason


def test_empty_file_is_rejected():
    r = check_file(b"", "empty.pdf")
    assert not r.ok and "empty" in r.reason


def test_csv_and_markdown_text_pass():
    assert check_file(b"limit_name,limit_inr\nIssuer,1000\n", "exposure_summary.csv").mime_type == "text/csv"
    assert check_file("# Policy\n\nSIM-3.1 Credit rating ₹".encode(), "policy.md").mime_type == "text/markdown"


def test_binary_junk_is_rejected():
    r = check_file(bytes(range(256)) * 4, "file.csv")
    assert not r.ok and "not a supported type" in r.reason


def test_png_passes():
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), 0)
    r = check_file(pix.tobytes("png"), "scan.png")
    assert r.ok and r.mime_type == "image/png"


def test_clean_xlsx_passes():
    r = check_file(make_zip(OOXML_XLSX), "template.xlsx")
    assert r.ok and r.mime_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def test_macro_enabled_office_file_is_rejected():
    r = check_file(make_zip({**OOXML_XLSX, "xl/vbaProject.bin": b"\x00macro"}), "template.xlsx")
    assert not r.ok and "macro" in r.reason


def test_plain_zip_is_rejected():
    r = check_file(make_zip({"a.txt": b"x"}), "bundle.zip")
    assert not r.ok


def test_result_records_that_no_malware_scanner_ran():
    r = check_file(make_pdf(1), "rhp.pdf")
    assert r.malware_scan == "not configured"


@pytest.mark.parametrize("pages", [1, 5])
def test_text_layer_pages_are_counted(pages):
    r = check_file(make_pdf(pages), "x.pdf")
    assert r.pages_with_text == pages


def test_unmapped_glyphs_are_not_a_usable_text_layer():
    from app.pipeline.s1_ingest.file_safety import has_usable_text
    assert not has_usable_text("\x01\x02 \x03\x04\x05\x06\x07\x08\x06\t\n \x02\x0b\x02\x0c\n" * 3)   # e-paper scan
    assert not has_usable_text("443")                                                             # page number only
    assert has_usable_text("Bids can be made for a minimum of 21 Equity Shares")
    assert has_usable_text("बोली न्यूनतम 21 इक्विटी शेयरों के लिए लगाई जा सकती है")               # Devanagari counts
