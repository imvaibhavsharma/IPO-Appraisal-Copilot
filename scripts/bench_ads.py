"""The price band ads of other companies: what the readers take from each, against what it prints (data/bench/ads.yaml).

    python scripts/bench_ads.py --download     fetch the public PDFs into data/raw/bench/ads (not in git)
    python scripts/bench_ads.py                read every ad on disk and score it

Only the rules for ads are run (text_fields.extract_document), on the PDF's text layer: a scanned ad needs the whole pipeline.
"""

import argparse
import hashlib
import sys
import urllib.request
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

import yaml  # noqa: E402

FOLDER = REPO / "data" / "raw" / "bench" / "ads"
ENDS = {"band": ("issue.price_band_lower", "issue.price_band_upper"),
        "pe": ("valuation.pe_printed_lower", "valuation.pe_printed_upper"),
        "split": ("issue.qib_pct", "issue.nib_pct", "issue.retail_pct")}
ONE = {"face": "issue.face_value", "lot": "issue.lot_size", "discount": "issue.employee_discount", "anchor": "issue.anchor_date",
       "opens": "issue.bid_open", "closes": "issue.bid_close", "listing": "issue.listing_date",
       "exchanges": "issue.listing_exchanges"}


def ads() -> list[dict]:
    return yaml.safe_load((REPO / "data" / "bench" / "ads.yaml").read_text(encoding="utf-8"))["ads"]


def expected(printed: dict) -> dict[str, Any]:
    """Every field of the key, None where the ad prints nothing."""
    out = {f: printed.get(k) for k, f in ONE.items()}
    for key, fields in ENDS.items():
        out |= dict(zip(fields, printed.get(key) or [None] * len(fields), strict=True))
    return {f: Decimal(str(v)) / (100 if f.endswith("_pct") else 1) if isinstance(v, int | float) else v for f, v in out.items()}


def read(pdf: Path) -> dict[str, list[Any]]:
    import pymupdf

    from app.pipeline.s2_parse.text_layer import page_words
    from app.pipeline.s4_extract.text_fields import TextPage, extract_document

    with pymupdf.open(pdf) as doc:
        pages = [TextPage(i, "Price band advertisement", page_words(doc[i])) for i in range(doc.page_count)]
    got: dict[str, list[Any]] = {}
    for c in extract_document("price_band_ad_en", pages).candidates:
        got.setdefault(c.field_name, []).append(c.value)
    return got


def score(got: dict[str, list[Any]], printed: dict) -> dict[str, str]:
    """Outcome per field: right, wrong (also a value the ad doesn't print) or missing. A field rightly left empty is left out."""
    out = {}
    for field, want in expected(printed).items():
        values = got.get(field, [])
        if want is None:
            if values:
                out[field] = "wrong"
        elif not values:
            out[field] = "missing"
        else:
            out[field] = "right" if all(set(v) == set(want) if isinstance(want, list) else v == want for v in values) else "wrong"
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args(argv)
    if args.download:
        FOLDER.mkdir(parents=True, exist_ok=True)
        for ad in ads():
            path = FOLDER / f"{ad['slug']}.pdf"
            if not path.exists():
                request = urllib.request.Request(ad["url"], headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310  (https links of the manifest)
                    path.write_bytes(response.read())
            same = hashlib.sha256(path.read_bytes()).hexdigest() == ad["sha256"]
            print(f"{ad['slug']:24} {'ok' if same else 'NOT THE FILE THE KEY WAS MADE FROM'}")
        return 0
    totals: dict[str, Counter] = {}
    for ad in ads():
        path = FOLDER / f"{ad['slug']}.pdf"
        if not path.exists():
            print(f"{ad['slug']:24} not on disk (--download)")
            continue
        outcomes = score(read(path), ad["printed"])
        totals.setdefault(ad["split"], Counter()).update(outcomes.values())
        rest = ", ".join(f"{f} {o}" for f, o in outcomes.items() if o != "right")
        print(f"{ad['slug']:24} {sum(o == 'right' for o in outcomes.values())} of {len(outcomes)}  {rest}")
    for split, n in totals.items():
        print(f"{split:6} {n['right']} of {n.total()} right, {n['wrong']} wrong, {n['missing']} missing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
