"""
OCR for scanned pages: Tesseract word boxes in the same form as the text layer's (design §4.2).

- When: a page with no usable text layer (text_layer.has_usable_text) is rendered and read by Tesseract (the API
  image installs tesseract-ocr with English and Hindi; Amazon Textract takes over in AWS). The words keep their
  boxes, converted to PDF points in display coordinates, so citations, reading order and every extractor work on an
  OCR page exactly as on a text page. Pages record the engine (Page.ocr_engine) and candidates read from them carry
  method OCR (never Text), so the resolver counts them as a separate reading.
- Layout: "page" (Tesseract's automatic segmentation: a newspaper ad's columns, a table's wrapped names line by
  line) or "table", which adds a second pass reading the page as one block of rows and keeps from it only the words
  the first pass missed (merge_passes: short, isolated words such as a lone serial "8."). The caller picks by
  document type (text_layer.OCR_TABLE_DOCS: a letter of allocation tables).
- Resolution: RENDER_DPI, capped so the longer side stays within MAX_SIDE_PX; a page that is one scanned image is
  upscaled by a whole factor of the image's own resolution (dpi_for: a 72 dpi e-paper page at 144 dpi).
- "table" layout only (a newspaper ad's solid colour band is not a rule, and its white text would go with it):
  a shaded header's grey fill (WHITEN and lighter) is whitened, and every straight dark run longer than
  RULE_MIN_INCH (no glyph is that long) is painted white with EDGE pixels either side (remove_rules), so a ruled
  table's borders are not read as "|", "}" or "0" between the figures.
- Clean-ups (clean), all documented, never a guess at a digit: a fragment read a second time inside a larger
  word's box ("1.56%" plus "°" from the ring of its "%") is dropped; the rupee sign read as "%", "@", "<" or "*"
  directly before a digit becomes "₹" ("%665.00" -> "₹665.00": a percent sign never precedes its number); an
  Indian-grouped number split after a comma ("10,00,04," + "100.00") is joined when the two words touch on one
  line. A ₹ misread as a digit ("72" for "₹2") is not repairable here: the same figure in another document makes
  it a Conflicting value, never a silent pick.
- Quality: the page's mean word confidence is stored with its words; a page below LOW_CONFIDENCE is listed in the
  parse audit event's ocr_notes. Tesseract not installed (a local machine): the page keeps no words, also noted.

Inputs:   the document's bytes and a page index
Outputs:  OcrPage (words as (x0, y0, x1, y1, text, block, line, word), mean confidence, DPI, engine)
Tests:    tests/test_ocr.py: TSV to words in points, the clean-ups, rule removal, the second pass, resolution,
          parse-to-candidate flow as method OCR; with Tesseract: the anchor scan matches the text-layer letter row
          by row, and the Jansatta ad's fields equal the English ad's
Design:   docs/design.md §4.2, §9.3
Status:   done (see docs/file-ownership.md)
"""

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import pymupdf

ENGINE = "tesseract"
RENDER_DPI = 400
MAX_SIDE_PX = 6000
LOW_CONFIDENCE = Decimal("70")
RULE_MIN_INCH = 0.6
EDGE = 2                                    # pixels wiped on each side of a rule
DARK = 200                                   # table rules print grey: anything not near-white counts
WHITEN: int | None = DARK                    # lighter than a rule: background (a shaded header)
_RUPEE = re.compile(r"^[%@<*](?=\d)")
_SPLIT_HEAD = re.compile(r"^₹?[\d,]*\d,$")
_SPLIT_TAIL = re.compile(r"^\d[\d,]*(?:\.\d+)?\)?[.,;:]?$")


@dataclass
class OcrPage:
    page_index: int
    words: list[tuple] = field(default_factory=list)
    mean_confidence: Decimal | None = None
    dpi: int = RENDER_DPI
    engine: str = ENGINE
    note: str | None = None


def tesseract_path() -> str | None:
    return shutil.which("tesseract") or next(
        (p for p in (r"C:\Program Files\Tesseract-OCR\tesseract.exe", "/usr/bin/tesseract") if Path(p).exists()), None)


def dpi_for(width_pt: float, height_pt: float, image_dpi: float | None = None) -> int:
    """RENDER_DPI within MAX_SIDE_PX; a page that is one scanned image is upscaled by a whole factor of the image's
    own resolution (2x of a 72 dpi e-paper scan: every source pixel becomes the same block, and the rupee sign
    stays a rupee sign rather than a digit)."""
    cap = min(RENDER_DPI, MAX_SIDE_PX / max(width_pt, height_pt) * 72)
    if image_dpi:
        return int(image_dpi * max(1, int(cap // image_dpi)))
    return int(cap)


def _image_dpi(page: pymupdf.Page) -> float | None:
    """The resolution of the page's image when one image covers the page."""
    images = page.get_images(full=True)
    if len(images) != 1:
        return None
    rects = page.get_image_rects(images[0][0])
    if not rects or rects[0].width < page.rect.width * 0.9:
        return None
    return round(images[0][2] / rects[0].width * 72, 1)


def remove_rules(gray: bytes, width: int, height: int, min_run: int) -> bytes:
    """Paint white every horizontal or vertical run of dark pixels at least min_run long (table borders)."""
    ink = gray.translate(bytes(1 if v < DARK else 0 for v in range(256)))
    run, out = b"\x01" * min_run, bytearray(gray)
    for y in range(height):                                         # horizontal rules
        row, start = ink[y * width:(y + 1) * width], 0
        while (i := row.find(run, start)) >= 0:
            j = i + min_run
            while j < width and row[j]:
                j += 1
            for yy in range(max(0, y - EDGE), min(height, y + EDGE + 1)):     # with its anti-aliased edges
                out[yy * width + i:yy * width + j] = b"\xff" * (j - i)
            start = j
    for x in range(width):                                          # vertical rules
        col, start = ink[x::width], 0
        while (i := col.find(run, start)) >= 0:
            j = i + min_run
            while j < height and col[j]:
                j += 1
            for xx in range(max(0, x - EDGE), min(width, x + EDGE + 1)):
                out[i * width + xx:j * width + xx:width] = b"\xff" * (j - i)
            start = j
    return bytes(out)


def parse_tsv(tsv: str, dpi: int) -> tuple[list[tuple], list[Decimal]]:
    """Tesseract TSV (level 5 = word) to words in PDF points, with their confidences."""
    scale = Decimal(72) / Decimal(dpi)
    words, confs = [], []
    lines = tsv.splitlines()
    head = lines[0].split("\t") if lines else []
    for line in lines[1:]:
        cols = dict(zip(head, line.split("\t"), strict=False))
        text = (cols.get("text") or "").strip()
        if cols.get("level") != "5" or not text:
            continue
        x, y, w, h = (Decimal(cols[k]) for k in ("left", "top", "width", "height"))
        box = [float(round(v * scale, 2)) for v in (x, y, x + w, y + h)]
        line_no = int(cols["par_num"]) * 1000 + int(cols["line_num"])
        words.append((*box, text, int(cols["block_num"]), line_no, int(cols["word_num"])))
        confs.append(Decimal(cols.get("conf") or "0"))
    return words, confs


def _inside(a: tuple, b: tuple) -> bool:
    """Most of word a's box lies within the larger word b's box."""
    ix = min(a[2], b[2]) - max(a[0], b[0])
    iy = min(a[3], b[3]) - max(a[1], b[1])
    area = (a[2] - a[0]) * (a[3] - a[1])
    return ix > 0 and iy > 0 and area < (b[2] - b[0]) * (b[3] - b[1]) and ix * iy >= area / 2


def clean(words: list[tuple]) -> list[tuple]:
    """The three documented clean-ups: a glyph fragment read again inside a larger word; a rupee glyph before a
    digit; an Indian-grouped number split after a comma."""
    words = [w for w in words if not any(_inside(w, o) for o in words if o is not w)]
    out: list[tuple] = []
    for w in words:
        w = (*w[:4], _RUPEE.sub("₹", w[4]), *w[5:])
        prev = out[-1] if out else None
        if (prev is not None and (prev[5], prev[6]) == (w[5], w[6]) and _SPLIT_HEAD.match(prev[4])
                and _SPLIT_TAIL.match(w[4]) and w[0] - prev[2] <= (prev[3] - prev[1]) * 0.6):
            out[-1] = (prev[0], min(prev[1], w[1]), w[2], max(prev[3], w[3]), prev[4] + w[4], *prev[5:])
            continue
        out.append(w)
    return out


PSM = {"page": ("3",), "table": ("3", "6")}   # Tesseract page segmentation passes per layout


def _overlaps(a: tuple, b: tuple) -> bool:
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def merge_passes(first: list[tuple], second: list[tuple]) -> list[tuple]:
    """The first pass's words, plus each word of the second pass that overlaps none of them (a short word the first
    segmentation missed, such as a lone serial "8."), on lines of its own."""
    extra = [(*w[:5], w[5] + 10_000, *w[6:]) for w in second if not any(_overlaps(w, f) for f in first)]
    return first + extra


def ocr_page(data: bytes, page_index: int, *, layout: str = "page", lang: str = "eng", timeout: int = 180) -> OcrPage:
    exe = tesseract_path()
    if exe is None:
        return OcrPage(page_index, note="Tesseract is not installed here: page not read")
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        page = pdf[page_index]
        dpi = dpi_for(page.rect.width, page.rect.height, _image_dpi(page))
        pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
        px = pix.samples
        if layout == "table":                    # not on a newspaper page: a solid band is not a rule
            px = remove_rules(px, pix.width, pix.height, int(RULE_MIN_INCH * dpi))
            if WHITEN is not None:                                   # a shaded header's grey fill to white
                px = px.translate(bytes(255 if v >= WHITEN else v for v in range(256)))
        png = pymupdf.Pixmap(pymupdf.csGRAY, pix.width, pix.height, px, False).tobytes("png")
    words: list[tuple] = []
    confs: list[Decimal] = []
    for n, psm in enumerate(PSM[layout]):
        run = subprocess.run([exe, "stdin", "stdout", "-l", lang, "--psm", psm, "tsv"], input=png,
                             capture_output=True, timeout=timeout, check=False)
        if run.returncode != 0:
            return OcrPage(page_index, dpi=dpi, note=f"Tesseract failed: {run.stderr.decode(errors='replace')[:200]}")
        got, got_confs = parse_tsv(run.stdout.decode("utf-8", errors="replace"), dpi)
        if n == 0:
            words, confs = clean(got), got_confs
        else:
            words = merge_passes(words, clean(got))
    mean = (sum(confs, Decimal(0)) / len(confs)).quantize(Decimal("0.1")) if confs else None
    return OcrPage(page_index, words, mean, dpi)
