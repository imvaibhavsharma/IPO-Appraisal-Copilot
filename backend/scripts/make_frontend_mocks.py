"""
Builds frontend/src/mocks/*.json: illustrative, Tonbo-shaped API responses that follow docs/api-contract.md.

Facts come only from data/gold/tonbo_gold.yaml (confirmed against the RHP, with page and bbox) and bank figures only
from data/simulated/ (labelled Simulated data). Every metric and rule status is produced by the real calculation
and policy engines, so the mocks show what the backend computes. Illustrative parts: IDs, users, timestamps, the
review history, and citations into documents not yet uploaded (price band ads, anchor filing, snapshots).

Inputs:   data/gold/tonbo_gold.yaml, data/simulated/*.csv, data/raw/tonbo/rhp.pdf (optional: page sizes, checksum)
Outputs:  frontend/src/mocks/*.json
Tests:    run it, then `npm run build` in frontend/ (the mock server reads these files)
Design:   docs/api-contract.md, docs/design.md §5
Status:   done (see docs/file-ownership.md)

Usage:    cd backend && python scripts/make_frontend_mocks.py
"""

import csv
import hashlib
import json
import sys
import uuid
from datetime import date, datetime, timedelta, timezone, UTC
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from app.core.audit_chain import GENESIS, event_hash  # noqa: E402
from app.models.enums import MetricExceptionStatus, ReportingBasis  # noqa: E402
from app.pipeline.s5_validate.normalise import fiscal_year, parse_period  # noqa: E402
from app.pipeline.s6_calculate.bank_metrics import params_from_policy, pending_commitments_total  # noqa: E402
from app.pipeline.s6_calculate import issuer_reported  # noqa: E402
from app.pipeline.s6_calculate.engine import Value, compute  # noqa: E402
from app.pipeline.s7_policy.conclusion import conclude  # noqa: E402
from app.pipeline.s7_policy.evaluator import evaluate_rules  # noqa: E402
from app.pipeline.s7_policy.limits import LimitInput, evaluate_limits  # noqa: E402
from app.pipeline.s7_policy.loader import load_rules  # noqa: E402

OUT = REPO / "frontend" / "src" / "mocks"
GOLD = yaml.safe_load((REPO / "data" / "gold" / "tonbo_gold.yaml").read_text(encoding="utf-8"))
RULES = load_rules()
NS = uuid.UUID("6f1c2b7e-0000-4000-8000-1c1633b84e1a")
IST = timezone(timedelta(hours=5, minutes=30))
CONS, STAND, NA = ReportingBasis.CONSOLIDATED, ReportingBasis.STANDALONE, ReportingBasis.NOT_APPLICABLE
SIM = "Simulated data"
MOCK_META = {"illustrative": True,
             "note": "Illustrative mock. Facts from data/gold (confirmed against the Tonbo RHP); bank figures are "
                     "Simulated data; IDs, users, timestamps and non-RHP citations are made up. "
                     "Regenerate with backend/scripts/make_frontend_mocks.py."}


def uid(*parts: str) -> str:
    return str(uuid.uuid5(NS, ":".join(parts)))


def ts(day: int, hh: int, mm: int = 0) -> str:
    """October 2026, IST wall clock -> UTC ISO string."""
    return datetime(2026, 10, day, hh, mm, tzinfo=IST).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


CASE_ID = uid("case", "tonbo")
AS_OF = datetime(2026, 10, 14, 9, 0, tzinfo=IST)
ANALYST = {"user_id": uid("user", "analyst"), "name": "Demo Analyst", "role": "Analyst"}
REVIEWER = {"user_id": uid("user", "reviewer"), "name": "Demo Reviewer", "role": "Reviewer"}
AMOUNT_TESTED = Decimal("150000000")      # analyst's assumption for testing headroom (Simulated data demo)


# --- display (server-side formatting so every screen, the Working and the Note agree) -----------------------
def q(v: Decimal, places: str) -> Decimal:
    return v.quantize(Decimal(places), rounding=ROUND_HALF_UP)


def indian(n: Decimal) -> str:
    s = str(abs(int(n)))
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ("-" if n < 0 else "") + ",".join(groups + [tail]) if groups else ("-" if n < 0 else "") + tail


def display(value: Any, unit: str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, list):
        return ", ".join(value)
    if isinstance(value, str) and len(value) == 10 and value[4] == "-" and value[7] == "-":
        return date.fromisoformat(value).strftime("%d %b %Y")
    if not isinstance(value, Decimal):
        return str(value)
    if unit == "INR":
        if abs(value) >= Decimal("10000000"):
            v = q(value / Decimal("10000000"), "0.01")
            return f"₹{v:,} crore" if v >= 0 else f"(₹{-v:,} crore)"
        return f"₹{indian(value)}"
    if unit == "INR_per_share":
        v = q(abs(value), "1") if value == value.to_integral_value() else q(abs(value), "0.01")
        return f"₹{v:,}" if value >= 0 else f"(₹{v:,})"
    if unit == "shares":
        return indian(q(value, "1"))
    if unit == "ratio":
        return f"{q(value * 100, '0.01')}%"
    if unit == "x":
        return f"{q(value, '0.01')}x"
    if unit == "days":
        return f"{q(value, '0.1')} days"
    return str(value)


# --- documents and pages ----------------------------------------------------------------------------------------
RAW = REPO / "data" / "raw" / "tonbo"
PAGE_SIZES: dict[tuple[str, int], tuple[float, float]] = {}      # (doc key, page index) -> (width, height)
REAL: dict[str, dict[str, Any]] = {}                               # doc key -> real checksum and page count


def read_real(doc_key: str, file_name: str, pages: tuple[int, ...]) -> None:
    """Checksum, page count and page sizes from the real file when it is present locally (data/raw is gitignored)."""
    path = RAW / file_name
    if not path.exists():
        return
    import pymupdf
    with pymupdf.open(path) as pdf:
        for i in pages:
            PAGE_SIZES[(doc_key, i)] = (round(pdf[i].rect.width, 2), round(pdf[i].rect.height, 2))
        REAL[doc_key] = {"checksum": hashlib.sha256(path.read_bytes()).hexdigest(), "page_count": pdf.page_count}


read_real("rhp", "rhp.pdf", (0, 1, 93, 110, 119))
read_real("drhp", "drhp.pdf", (0,))
read_real("ad_en", "price_band_ad_en.pdf", (0,))
read_real("anchor", "anchor_letter.pdf", (3,))
read_real("nse", "nse_issue_info.pdf", (1,))
RHP_CHECKSUM = REAL.get("rhp", {}).get("checksum", "sha256-unavailable-run-with-data/raw/tonbo/rhp.pdf")

A4 = (595.0, 842.0)
DOCS = {
    "rhp": dict(file_name="rhp.pdf", doc_type="rhp", version_or_date="2026-10-10", scope="Case",
                source_owner="Issuer (SEBI filing)", confidentiality="Public", checksum=RHP_CHECKSUM,
                ingested_at=ts(12, 10, 5), page_count=554, ocr_page_indexes=[3, 318, 447], simulated=False,
                snapshot=None),
    "drhp": dict(file_name="drhp.pdf", doc_type="drhp", version_or_date="2026-08-04", scope="Case",
                 source_owner="Issuer (SEBI filing)", confidentiality="Public",
                 checksum=REAL.get("drhp", {}).get("checksum", hashlib.sha256(b"illustrative:drhp").hexdigest()),
                 ingested_at=ts(12, 10, 4), page_count=REAL.get("drhp", {}).get("page_count", 537),
                 ocr_page_indexes=[], simulated=False, snapshot=None),
    "ad_en": dict(file_name="price_band_ad_en.pdf", doc_type="price_band_ad_en", version_or_date="2026-10-09",
                  scope="Case", source_owner="Issuer (newspaper advertisement)", confidentiality="Public",
                  checksum=REAL.get("ad_en", {}).get("checksum", hashlib.sha256(b"illustrative:ad_en").hexdigest()),
                  ingested_at=ts(12, 10, 7), page_count=REAL.get("ad_en", {}).get("page_count", 6),
                  ocr_page_indexes=[], simulated=False, snapshot=None),
    "ad_hi": dict(file_name="price_band_ad_hi.pdf", doc_type="price_band_ad_hi", version_or_date="2026-10-09",
                  scope="Case", source_owner="Issuer (newspaper advertisement)", confidentiality="Public",
                  checksum=hashlib.sha256(b"illustrative:ad_hi").hexdigest(), ingested_at=ts(12, 10, 8),
                  page_count=1, ocr_page_indexes=[0], simulated=False, snapshot=None),
    "anchor": dict(file_name="anchor_letter.pdf", doc_type="anchor_filing", version_or_date="2026-10-14",
                   scope="Case", source_owner="Stock exchange filing", confidentiality="Public",
                   checksum=REAL.get("anchor", {}).get("checksum", hashlib.sha256(b"illustrative:anchor").hexdigest()),
                   ingested_at=ts(14, 19, 30), page_count=REAL.get("anchor", {}).get("page_count", 7),
                   ocr_page_indexes=[], simulated=False, snapshot=None),
    "nse": dict(file_name="nse_issue_info.pdf", doc_type="approved_snapshot",
                version_or_date="2026-10-12", scope="Case", source_owner="NSE issue information page",
                confidentiality="Public",
                checksum=REAL.get("nse", {}).get("checksum", hashlib.sha256(b"illustrative:nse").hexdigest()),
                ingested_at=ts(12, 18, 20), page_count=REAL.get("nse", {}).get("page_count", 3),
                ocr_page_indexes=[], simulated=False,
                snapshot=dict(source_name="NSE issue information", url="https://www.nseindia.com/",
                              data_as_of=ts(12, 18, 0), retrieved_at=ts(12, 18, 5), captured_by=ANALYST["name"],
                              stale=True, post_decision=False)),
    "chittorgarh": dict(file_name="chittorgarh_2026-10-13T1100.pdf", doc_type="approved_snapshot",
                        version_or_date="2026-10-13", scope="Case", source_owner="Chittorgarh (aggregator)",
                        confidentiality="Public", checksum=hashlib.sha256(b"illustrative:chittorgarh").hexdigest(),
                        ingested_at=ts(13, 11, 10), page_count=1, ocr_page_indexes=[], simulated=False,
                        snapshot=dict(source_name="Chittorgarh IPO page", url="https://www.chittorgarh.com/",
                                      data_as_of=ts(13, 10, 45), retrieved_at=ts(13, 11, 0),
                                      captured_by=ANALYST["name"], stale=False, post_decision=False)),
    "exposure": dict(file_name="exposure_summary.csv", doc_type="exposure_summary", version_or_date="2026-09-30",
                     scope="Bank", source_owner="Treasury mid-office", confidentiality="Confidential",
                     checksum=hashlib.sha256((REPO / "data/simulated/exposure_summary.csv").read_bytes()).hexdigest(),
                     ingested_at=ts(12, 10, 15), page_count=None, ocr_page_indexes=[], simulated=True, snapshot=None),
    "policy": dict(file_name="investment_policy_extract.md", doc_type="investment_policy", version_or_date="SIM-0.1",
                   scope="Bank", source_owner="Treasury policy (extract)", confidentiality="Confidential",
                   checksum=hashlib.sha256(
                       (REPO / "data/simulated/investment_policy_extract.md").read_bytes()).hexdigest(),
                   ingested_at=ts(12, 10, 16), page_count=None, ocr_page_indexes=[], simulated=True, snapshot=None),
}
for key, d in DOCS.items():
    d["document_id"] = uid("doc", key)
    d["replaces"] = None


def cite(doc: str, page_index: int, page_label: str | None, section: str | None, bbox: list[float] | None) -> dict:
    d = DOCS[doc]
    w, h = PAGE_SIZES.get((doc, page_index), A4)
    return {"document_id": d["document_id"], "file_name": d["file_name"], "doc_type": d["doc_type"],
            "page_index": page_index, "page_label": page_label, "section": section, "bbox": bbox,
            "page_width": w, "page_height": h}


def gold_cite(entry: dict) -> dict:
    s = entry["source"]
    doc = GOLD_DOC_KEYS.get(s["doc"], s["doc"])        # gold names documents by type
    return cite(doc, s["pdf_page_index"], s["page_label"], s["section"], s["bbox"])


GOLD_DOC_KEYS = {"price_band_ad_en": "ad_en", "price_band_ad_hi": "ad_hi", "anchor_filing": "anchor"}


# --- fields --------------------------------------------------------------------------------------------------
LABELS = {
    "issuer.legal_name": "Legal name", "issuer.cin": "CIN", "issuer.industry": "Industry (bank classification)",
    "issuer.credit_rating": "Credit rating", "issue.type": "Issue type", "issue.fresh_issue_amount": "Fresh issue amount",
    "issue.ofs_shares": "Offer for sale shares", "issue.face_value": "Face value", "issue.price_band_lower":
    "Price band (lower)", "issue.price_band_upper": "Price band (upper)", "issue.lot_size": "Lot size",
    "issue.anchor_date": "Anchor bidding date", "issue.bid_open": "Bid/offer opens", "issue.bid_close":
    "Bid/offer closes", "issue.brlms": "Book running lead managers", "issue.registrar": "Registrar",
    "issue.listing_exchanges": "Listing exchanges", "shareholding.pre_issue_shares": "Pre-issue shares",
    "shareholding.promoter_post_shares": "Promoter and promoter group shares (post-issue)",
    "financial.revenue_from_operations": "Revenue from operations", "financial.pat": "Restated profit after tax",
    "financial.diluted_eps": "Diluted EPS", "anchor.total_amount": "Anchor amount",
    "financial.revenue_growth_issuer_reported": "Revenue growth (issuer-reported)",
}
GROUPS = {"issuer": "Issuer", "issue": "Issue", "shareholding": "Shareholding", "financial": "Financial",
          "anchor": "Anchor"}
CRITICAL = {"issue.brlms": False, "issue.registrar": False, "issue.listing_exchanges": False,
            "financial.revenue_growth_issuer_reported": False}
UNITS = {"issue.ofs_shares": "shares", "issue.face_value": "INR_per_share", "issue.price_band_lower": "INR_per_share",
         "issue.price_band_upper": "INR_per_share", "issue.lot_size": "shares", "shareholding.pre_issue_shares":
         "shares", "financial.revenue_from_operations": "INR", "financial.pat": "INR",
         "financial.diluted_eps": "INR_per_share", "anchor.total_amount": "INR", "issue.fresh_issue_amount": "INR",
         "shareholding.promoter_post_shares": "shares", "financial.revenue_growth_issuer_reported": "ratio"}
PERIODS = {"FY24": fiscal_year(2024), "FY25": fiscal_year(2025), "FY26": fiscal_year(2026),
           "3M Jun-2026": parse_period("three months period ended June 30, 2026")}

FIELDS: list[dict] = []
CANDIDATES: dict[str, list[dict]] = {}


def period_json(p: Any) -> dict | None:
    if p is None:
        return None
    return {"type": p.type.value, "start": p.start.isoformat() if p.start else None, "end": p.end.isoformat(),
            "months": p.months, "label": p.label}


def candidate(field_id: str, key: str, n: int, value: Any, raw: str, src: dict, method: str, rank: int,
              chosen: bool, basis: ReportingBasis = NA, period: Any = None, unit_as_printed: str | None = None,
              model: str | None = None, left_out: tuple[str, str] | None = None) -> dict:
    return {"candidate_id": uid("cand", field_id, str(n)), "field_name": key, "reporting_basis": basis.value,
            "value": value, "display_value": display(value if not isinstance(value, str) or key.startswith(
                ("issuer", "issue.type", "issue.brlms", "issue.registrar", "issue.listing", "issue.anchor_date",
                 "issue.bid")) else Decimal(value), UNITS.get(key)),
            "raw_text": raw, "unit_as_printed": unit_as_printed, "period": period_json(period), "source": src,
            "method": method, "model_id": model, "prompt_version": "financial_table.v1" if model else None,
            "source_rank": rank, "chosen": chosen, "suggested": False,
            "left_out_reason": left_out[1] if left_out else None, "_left_out_kind": left_out[0] if left_out else None,
            "created_at": ts(12, 11, 0)}


AUTO = object()                                     # confidence and status from the validation basis (§9.3)
BANDS = {"two_methods": ("High", "Auto-validated"), "two_documents": ("Medium-High", "Auto-validated"),
         "two_pages": ("Medium", "Extracted"), None: ("Medium", "Extracted")}


def validation_basis(rows: list[dict]) -> str | None:
    """As s5_validate/resolver.py: two methods, else two documents, else two pages of one document."""
    if len({r["method"] for r in rows}) > 1:
        return "two_methods"
    if len({r["source"]["document_id"] for r in rows}) > 1:
        return "two_documents"
    if len({r["source"]["page_index"] for r in rows}) > 1:
        return "two_pages"
    return None


def add_field(key: str, value: Any, *, src: dict | None, cands: list[tuple], basis: ReportingBasis = NA,
              period: Any = None, availability: str = "Available", status: Any = AUTO,
              confidence: Any = AUTO, version: int = 1, note: str | None = None, simulated: bool = False,
              exceptions: list[str] | None = None, value_kind: str = "decimal",
              unit_as_printed: str | None = None, left_out: list[tuple] | None = None) -> dict:
    field_id = uid("field", key, basis.value, period.label if period else "-")
    cand_rows = [candidate(field_id, key, i, *c) for i, c in enumerate(cands)]
    out_rows = [candidate(field_id, key, len(cand_rows) + i, *c) for i, c in enumerate(left_out or [])]
    CANDIDATES[field_id] = cand_rows + out_rows
    chosen = next((c["candidate_id"] for c in cand_rows if c["chosen"]), None)
    suggested = None
    if status == "Conflict" and cand_rows:                # the top-ranked reading, for one-click confirmation
        top = min(cand_rows, key=lambda c: c["source_rank"])
        top["suggested"], suggested = True, top["candidate_id"]
    basis_of = validation_basis(cand_rows) if value is not None and status in (AUTO, "Auto-validated", "Extracted") \
        else None
    auto_conf, auto_status = BANDS[basis_of] if value is not None else (None, "Auto-validated")
    status = auto_status if status is AUTO else status
    confidence = auto_conf if confidence is AUTO else confidence
    unit = UNITS.get(key)
    shown = Decimal(value) if value_kind == "decimal" and value is not None else value
    row = {"record_id": field_id, "version": version, "field_name": key, "label": LABELS[key],
           "group": GROUPS[key.split(".")[0]], "critical": CRITICAL.get(key, True), "value": value,
           "value_kind": value_kind, "display_value": display(shown, unit), "unit": unit,
           "unit_as_printed": unit_as_printed, "period": period_json(period), "reporting_basis": basis.value,
           "availability": availability, "validation_status": status, "confidence": confidence, "source": src,
           "chosen_candidate_id": chosen, "validation_basis": basis_of, "suggested_candidate_id": suggested,
           "left_out": [{"candidate_id": c["candidate_id"], "kind": c.pop("_left_out_kind"),
                         "reason": c["left_out_reason"]} for c in out_rows] or None,
           "candidate_count": len(cand_rows) + len(out_rows), "open_exception_ids": exceptions or [],
           "note": note, "simulated": simulated, "created_at": ts(12, 11, 0) if version == 1 else ts(13, 16, 40),
           "created_by": "system:s5_validate" if status in ("Auto-validated", "Conflict", "Extracted")
           else REVIEWER["name"]}
    FIELDS.append(row)
    return row


g = GOLD["fields"]
EXC = {k: uid("exception", k) for k in ("listing_conflict", "nse_stale", "promoter_pending",
                                         "free_float_unsupported", "policy_unconfirmed", "price_low_conf",
                                         "growth_cross_basis")}

for key in ("issuer.legal_name", "issuer.cin"):
    c = gold_cite(g[key])
    add_field(key, g[key]["expected"], src=c, value_kind="text",
              cands=[(g[key]["expected"], g[key]["expected"], c, "Text", 1, True)])
add_field("issuer.industry", "Defence and Aerospace", src=None, value_kind="text", status="Reviewer-entered",
          confidence="Medium", simulated=True, cands=[],
          note=f"Mapping to the bank's industry classification ({SIM}); proposed by the system, entered by a reviewer")
RATING = g["issuer.credit_rating"]
RATING_CITE = gold_cite(RATING)


def rating_text(e: dict) -> str:
    return f"{e['agency']} {e['text']}, {e['instrument']} (as on {date.fromisoformat(e['as_on']):%d %b %Y})"


RATING_ROW = add_field(
    "issuer.credit_rating", [rating_text(e) for e in RATING["expected"]], src=RATING_CITE, value_kind="list",
    cands=[([rating_text(e) for e in RATING["expected"]], RATING["quote"], RATING_CITE, "Text", 1, True)],
    note="Credit rating of the company's bank facilities (RHP risk factor 49). No rating action date is printed; the "
         "rating is stated as current as on the RHP date. R1 tests the long-term rating; the short-term A2 is listed "
         "only. Not IPO grading: \"Grade of issue: NA\" elsewhere refers to the optional IPO grade.")
c = gold_cite(g["issue.type"])
add_field("issue.type", "ofs", src=c, value_kind="text", note=g["issue.type"]["note"],
          cands=[("ofs", "Offer for Sale ... Fresh Issue: Not applicable", c, "Text", 1, True)])
add_field("issue.fresh_issue_amount", None, src=None, cands=[], availability="Not applicable", status="Auto-validated",
          confidence=None, note="Not applicable by rule: issue.type == ofs")
c = gold_cite(g["issue.ofs_shares"])
drhp_ofs = cite("drhp", 0, None, "Cover page", [170.2, 325.5, 215.2, 336.5])
add_field("issue.ofs_shares", "12174046", src=c,
          cands=[("12174046", "Up to 12,174,046 Equity Shares", c, "Text", 1, True)],
          left_out=[("18085246", "18,085,246", drhp_ofs, "Text", 1, False, NA, None, None, None,
                     ("superseded_by_rhp", "superseded: the RHP replaces the DRHP"))],
          note="left out: '18,085,246' (drhp.pdf, PDF page index 0): superseded: the RHP replaces the DRHP")
c = gold_cite(g["issue.face_value"])
add_field("issue.face_value", "2", src=c, cands=[("2", "face value of ₹2 each", c, "Text", 1, True)])

ad_en_lower = gold_cite(g["issue.price_band_lower"])
ad_en_upper = gold_cite(g["issue.price_band_upper"])
ad_hi_band = cite("ad_hi", 0, None, "Price band advertisement (Hindi)", [70.0, 230.0, 510.0, 256.0])
add_field("issue.price_band_lower", "665", src=ad_en_lower,
          cands=[("665", "`665.00", ad_en_lower, "Text", 2, True), ("665", "₹६६५", ad_hi_band, "OCR", 2, False)])
add_field("issue.price_band_upper", "700", src=ad_en_upper, version=2, status="Reviewer-confirmed", confidence="High",
          note="Hindi advertisement OCR had low confidence; confirmed against the English advertisement",
          cands=[("700", "`700.00", ad_en_upper, "Text", 2, True), ("700", "₹७००", ad_hi_band, "OCR", 2, False)])
nse_lot = cite("nse", 1, None, "Web page snapshot", [45.8, 253.0, 314.9, 267.7])
ad_en_lot = gold_cite(g["issue.lot_size"])
add_field("issue.lot_size", "21", src=ad_en_lot, confidence="Medium",
          note="Exchange snapshot agrees but is stale at the appraisal as-of time",
          cands=[("21", "Bids can be made for a minimum of 21 Equity Shares", ad_en_lot, "Text", 2, True),
                 ("21", "Bid Lot 21 Equity Shares and in multiples thereof", nse_lot, "Text", 5, False)])
AD_DATES = {"issue.anchor_date": ("WEDNESDAY, OCTOBER 14, 2026", [690.5, 865.2, 836.8, 879.2]),   # text_fields.py
            "issue.bid_open": ("THURSDAY, OCTOBER 15, 2026", [635.1, 891.6, 784.9, 905.6]),       # on the real ad
            "issue.bid_close": ("MONDAY, OCTOBER 19, 2026", [625.2, 918.8, 771.4, 932.8])}
for key in ("issue.anchor_date", "issue.bid_open", "issue.bid_close"):
    c = gold_cite(g[key])
    printed, box = AD_DATES[key]
    add_field(key, g[key]["expected"], src=c, value_kind="date",
              note="2 readings agree (two documents); top-ranked source used (rank 1)",
              cands=[(g[key]["expected"], g[key]["expected"], c, "Text", 1, True),
                     (g[key]["expected"], printed, cite("ad_en", 0, None, "Price band advertisement", box), "Text", 2,
                      False)])
c = gold_cite(g["issue.brlms"])
add_field("issue.brlms", g["issue.brlms"]["expected"], src=c, value_kind="list",
          cands=[(g["issue.brlms"]["expected"], "JM Financial Limited; IIFL Capital Services Limited", c, "Text", 1, True)])
c = gold_cite(g["issue.registrar"])
add_field("issue.registrar", g["issue.registrar"]["expected"], src=c, value_kind="text",
          cands=[(g["issue.registrar"]["expected"], "KFin Technologies Limited", c, "Text", 1, True)])
c = gold_cite(g["issue.listing_exchanges"])
chit = cite("chittorgarh", 0, None, "Web page snapshot", [40.0, 318.0, 300.0, 334.0])
add_field("issue.listing_exchanges", None, src=None, value_kind="list", version=2, status="Conflict",
          confidence="Low", exceptions=[EXC["listing_conflict"]],
          note="Sources disagree beyond tolerance; a reviewer must pick a value; suggested: the top-ranked "
               "reading (RHP, rank 1), to confirm",
          cands=[(["BSE", "NSE"], "proposed to be listed on ... BSE Limited ... and National Stock Exchange of India "
                  "Limited", c, "Text", 1, False),
                 (["BSE"], "Listing At: BSE", chit, "Text", 5, False)])
c = gold_cite(g["shareholding.pre_issue_shares"])
add_field("shareholding.pre_issue_shares", "57282100", src=c,
          cands=[("57282100", "57,282,100 Equity Shares of face value of ₹2 each", c, "Parser", 1, True)])
add_field("shareholding.promoter_post_shares", None, src=None, cands=[], availability="Pending", status="Extracted",
          confidence=None, exceptions=[EXC["promoter_pending"]],
          note="Shareholding table (RHP printed page 115) not yet extracted")
anchor_c = gold_cite(g["anchor.total_amount"])
add_field("anchor.total_amount", g["anchor.total_amount"]["expected"], src=anchor_c, unit_as_printed="₹",
          cands=[(g["anchor.total_amount"]["expected"], "TOTAL 36,48,013 100.00% 2,55,36,09,100.00", anchor_c,
                  "Parser", 3, True, NA, None, "₹")])

fin = GOLD["financials"]
BASIS_OF = {label: ReportingBasis(b.capitalize()) for label, b in fin["basis_by_period"].items()}
bs = fin["basis_source"]
BASIS_CITE = cite("rhp", bs["pdf_page_index"], bs["page_label"], bs["section"], bs["bbox"])
FIN_VALUES: list[Value] = []
STANDALONE_FIELDS: list[dict] = []
for key in ("financial.revenue_from_operations", "financial.pat", "financial.diluted_eps"):
    printed_unit = "₹ million" if fin[key]["unit"] == "INR" else "₹"
    for label, v in fin[key]["values"].items():
        period, basis = PERIODS[label], BASIS_OF[label]
        src = cite("rhp", 93, "89", fin["source"]["section"], v["bbox"])
        row = add_field(key, v["expected"], src=src, basis=basis, period=period, unit_as_printed=printed_unit,
                        cands=[(v["expected"], v["printed"], src, "Parser", 1, True, basis, period, printed_unit),
                               (v["expected"], v["printed"], src, "Vision", 1, False, basis, period, printed_unit,
                                "qwen/qwen3.8-27b")],
                        note=None if basis == CONS else f"Restated on a standalone basis: \"{bs['quote']}\" "
                                                        f"(RHP printed page {bs['page_label']})")
        FIN_VALUES.append(Value(key, Decimal(v["expected"]), basis=basis, period=period,
                                ref=(row["record_id"], row["version"]), printed=f"₹{v['printed']} million"
                                if printed_unit == "₹ million" else f"₹{v['printed']}",
                                cite=f"RHP printed page 89 (PDF page index 93), {fin['source']['section']}"))
        if basis == STAND:
            FIELDS.remove(row)
            STANDALONE_FIELDS.append(row)
            # the consolidated view has no FY24: Not applicable by rule, with the RHP's own words as the source
            add_field(key, None, src=BASIS_CITE, basis=CONS, period=period, cands=[], availability="Not applicable",
                      status="Auto-validated", confidence=None,
                      note=f"Not applicable by rule: the RHP presents {label} on a standalone basis only "
                           f"(printed page {bs['page_label']}); see the Standalone view")
        else:
            STANDALONE_FIELDS.append({
                **row, "record_id": uid("field", key, STAND.value, label), "version": 1, "value": None,
                "display_value": None, "unit_as_printed": None, "reporting_basis": STAND.value,
                "availability": "Not available non-critical", "validation_status": "Extracted", "confidence": None,
                "validation_basis": None,
                "source": None, "chosen_candidate_id": None, "candidate_count": 0, "open_exception_ids": [],
                "note": "Standalone statements for this period are not in the RHP (printed page 404: company "
                        "website only, not part of the offer document); the appraisal uses the consolidated basis",
                "created_by": "system:s5_validate"})

IR = GOLD["issuer_reported"]["financial.revenue_growth_issuer_reported"]
IR_FY25 = IR["values"]["FY25"]
IR_CITE = cite("rhp", IR["source"]["pdf_page_index"], IR["source"]["page_label"], IR["source"]["section"],
               IR_FY25["bbox"])
IR_ROW = add_field("financial.revenue_growth_issuer_reported", IR_FY25["expected"], src=IR_CITE, period=PERIODS["FY25"],
                   unit_as_printed="%", cands=[(IR_FY25["expected"], IR_FY25["printed"], IR_CITE, "Parser", 1, True,
                                                NA, PERIODS["FY25"], "%")],
                   note=f"{issuer_reported.LABEL}, {issuer_reported.CAVEAT}: risk factor 1 compares standalone FY24 "
                        "with consolidated FY25. Shown beside the calculated growth; never a calculation input.")
ISSUER_VALUES = [Value("financial.revenue_growth_issuer_reported", Decimal(IR_FY25["expected"]),
                       period=PERIODS["FY25"], ref=(IR_ROW["record_id"], IR_ROW["version"]),
                       printed=f"{IR_FY25['printed']}%")]

# --- engine runs: metrics, rules, limits ----------------------------------------------------------------------
commitments = [SimpleNamespace(issuer=r["issuer"], group_name=r["group"] or None, industry=r["industry"],
                               amount=Decimal(r["amount_inr"]), status=r["status"],
                               as_of=datetime.fromisoformat(r["as_of"]))
               for r in csv.DictReader((REPO / "data/simulated/pending_commitments.csv").open(encoding="utf-8"))]
SNAPSHOT = date(2026, 9, 30)
pending_industry = pending_commitments_total(commitments, industry="Defence and Aerospace", snapshot_as_on=SNAPSHOT,
                                             as_of=AS_OF)
pending_all = pending_commitments_total(commitments, snapshot_as_on=SNAPSHOT, as_of=AS_OF)
pending_issuer = pending_commitments_total(commitments, issuer="Tonbo Imaging India Limited",
                                           snapshot_as_on=SNAPSHOT, as_of=AS_OF)


def fid(key: str) -> tuple[str, int]:
    row = next(f for f in FIELDS if f["field_name"] == key)
    return row["record_id"], row["version"]


values = [
    Value("issue.type", "ofs", ref=fid("issue.type")),
    Value("issue.fresh_issue_amount", None, not_applicable=True, ref=fid("issue.fresh_issue_amount")),
    Value("issue.fresh_issue_expenses", None, not_applicable=True),
    Value("issue.ofs_shares", Decimal("12174046"), ref=fid("issue.ofs_shares")),
    Value("issue.price_band_lower", Decimal("665"), ref=fid("issue.price_band_lower")),
    Value("issue.price_band_upper", Decimal("700"), ref=fid("issue.price_band_upper")),
    Value("shareholding.pre_issue_shares", Decimal("57282100"), ref=fid("shareholding.pre_issue_shares")),
    Value("anchor.total_amount", Decimal(g["anchor.total_amount"]["expected"]), ref=fid("anchor.total_amount")),
    Value("bank.existing_holding_shares", Decimal("0")),
    Value("case.amount_tested", AMOUNT_TESTED),
    Value("bank.industry_utilisation", Decimal("180000000")),
    Value("bank.industry_pending_commitments", pending_industry),
    Value("issuer.credit_rating", [{**e, "date": e["rating_date"], "as_on": date.fromisoformat(e["as_on"])}
                                   for e in RATING["expected"]], ref=(RATING_ROW["record_id"], RATING_ROW["version"])),
    *FIN_VALUES,
]
METRIC_LABELS = {"revenue_growth_yoy": "Revenue growth (YoY)", "revenue_cagr": "Revenue CAGR",
                 "pat_margin": "PAT margin", "fresh_issue_shares": "Fresh issue shares",
                 "post_issue_shares": "Post-issue shares", "issue_size": "Issue size",
                 "market_cap_post_issue": "Market cap (post-issue)", "pe": "P/E",
                 "free_float_post_issue": "Free float (post-issue)", "anchor_share_of_issue": "Anchor share of issue",
                 "bank_holding_post_allotment": "Bank holding after allotment",
                 "stop_loss_trigger_price": "Stop-loss trigger price",
                 "industry_group_exposure_after": "Industry or group exposure after allotment"}
SIM_METRICS = {"bank_holding_post_allotment", "industry_group_exposure_after"}
results = compute(values, params=params_from_policy(yaml.safe_load(
    (BACKEND / "app/catalogue/policy_rules.yaml").read_text(encoding="utf-8"))))
METRICS: list[dict] = []
METRIC_IDS: dict[tuple[str, str, str], str] = {}
BESIDE = issuer_reported.beside(results, [*values, *ISSUER_VALUES])   # shown only; never a calculation input


def issuer_reported_json(r: Any) -> dict | None:
    item = BESIDE.get((r.metric, r.period.label)) if r.period else None
    if item is None:
        return None
    return {"label": item.label, "caveat": item.caveat, "field_key": item.field_key, "value": str(item.value),
            "display_value": display(item.value, "ratio"), "printed": item.printed, "record_id": item.ref[0],
            "version": item.ref[1], "source": IR_CITE}


for r in results:
    if r.metric not in METRIC_LABELS or (r.value is None and r.metric != "free_float_post_issue"
                                         and r.status != MetricExceptionStatus.NON_COMPARABLE_PERIOD):
        continue
    mid = uid("metric", r.metric, r.reporting_basis.value, r.price_basis.value, r.period.label if r.period else "-")
    METRIC_IDS[(r.metric, r.price_basis.value, r.period.label if r.period else "-")] = mid
    inputs = []
    for v in r.inputs:
        if v.key.startswith("metric."):
            dep = v.key.removeprefix("metric.")
            dep_id = METRIC_IDS.get((dep, v.price_basis.value, v.period.label if v.period else "-")) or \
                METRIC_IDS.get((dep, "None", v.period.label if v.period else "-"))
            inputs.append({"kind": "metric", "key": dep, "record_id": dep_id, "version": 1})
        else:
            inputs.append({"kind": "field", "key": v.key, "record_id": v.ref[0] if v.ref else None,
                           "version": v.ref[1] if v.ref else None})
    METRICS.append({"record_id": mid, "version": 1, "metric": r.metric, "label": METRIC_LABELS[r.metric],
                    "result": None if r.value is None else str(r.value), "display_value": display(r.value, r.unit),
                    "is_nm": r.is_nm, "exception_status": r.status.value, "unit": r.unit, "formula": r.formula,
                    "excel_formula": r.excel_formula, "inputs": inputs, "period": period_json(r.period),
                    "reporting_basis": r.reporting_basis.value, "price_basis": r.price_basis.value,
                    "calc_code_version": r.calc_code_version, "note": r.note,
                    "issuer_reported": issuer_reported_json(r),
                    "simulated": r.metric in SIM_METRICS, "created_at": ts(13, 9, 15)})

rule_results = evaluate_rules(RULES, metrics=results, fields=values, as_of=AS_OF.date())
limits = evaluate_limits([
    LimitInput("Issuer limit", "SIM-4.4", Decimal("250000000"), Decimal("0"), pending_issuer),
    LimitInput("Annual limit", "SIM-4.3", Decimal("5000000000"), Decimal("1800000000"), pending_all),
    LimitInput("Industry limit", "SIM-3.6", RULES["R6"].value, Decimal("180000000"), pending_industry),
    LimitInput("Capital market exposure limit", "SIM-4.2", Decimal("74000000000"), Decimal("29500000000"),
               pending_all),
], AMOUNT_TESTED, snapshot_as_on=SNAPSHOT, as_of=AS_OF)
conclusion = conclude(rule_results + limits, policy_confirmed=RULES.confirmed)

RULE_METRIC_UNIT = {"R2": "INR", "R4": "ratio", "R5": "ratio", "R6": "INR", "R7": "INR_per_share"}
SIM_RULES = {"R5", "R6"}


def actual_json(rr: Any) -> dict:
    out = {}
    rule = RULES[rr.rule_id]
    if rr.rule_id == "R3":
        for label, v in rr.actual_value.items():
            year, _, basis = label.partition(" (")       # "FY24 (Standalone)": shown for the reviewer, not counted
            basis = basis.rstrip(")") or CONS.value
            out[label] = {"value": v, "display_value": display(Decimal(v), "INR") if v else None,
                          "record_id": next(f["record_id"] for f in FIELDS + STANDALONE_FIELDS
                                            if f["field_name"] == "financial.pat" and f["value"] is not None
                                            and f["reporting_basis"] == basis
                                            and f["period"] and f["period"]["label"] == year)}
        return out
    if rr.rule_id == "R1":
        return {k: rr.actual_value[k] for k in ("ratings", "not_tested") if k in rr.actual_value}
    metric = rule.input.removeprefix("metric.")
    for band, v in rr.actual_value.items():
        band_key = "None" if band == "value" else band
        is_num = v not in {s.value for s in MetricExceptionStatus}
        out[band] = {"value": v if is_num else None, "status": None if is_num else v,
                     "display_value": display(Decimal(v), RULE_METRIC_UNIT[rr.rule_id]) if is_num else None,
                     "record_id": METRIC_IDS.get((metric, band_key, "-"))}
    return out


def threshold_json(rr: Any) -> dict:
    t = dict(rr.threshold)
    if "value" in t:
        unit = t.get("unit") or RULE_METRIC_UNIT.get(rr.rule_id)
        t["display_value"] = display(Decimal(t["value"]), "ratio" if unit == "ratio" or rr.rule_id in ("R4", "R5")
                                     else unit if rr.rule_id != "R7" else None) if rr.rule_id != "R7" else \
            "95% of the acquisition price"
        if rr.rule_id == "R3":
            t["display_value"] = "Profit above ₹0 in each of the last 3 full years"
    return t


RULE_IDS = {rr.rule_id: uid("rule", rr.rule_id) for rr in rule_results}
POLICY = {
    "rules_version": RULES.rules_version, "policy_version": RULES.policy_version,
    "policy_confirmed": RULES.confirmed, "simulated": True, "simulated_label": SIM,
    "amount_tested": {"value": str(AMOUNT_TESTED), "display_value": display(AMOUNT_TESTED, "INR"),
                      "note": "Assumption for testing headroom; not a recommendation", "set_by": ANALYST["name"],
                      "set_at": ts(13, 9, 40)},
    "rules": [{"record_id": RULE_IDS[rr.rule_id], "version": 1, "rule_id": rr.rule_id,
               "rule_description": rr.rule_description, "policy_clause": rr.policy_clause,
               "policy_version": rr.policy_version, "rules_version": rr.rules_version,
               "threshold": threshold_json(rr), "actual_value": actual_json(rr), "status": rr.status.value,
               "status_reason": rr.status_reason, "reviewer_note": None, "inputs_used": rr.inputs_used,
               "reporting_basis": rr.reporting_basis.value, "price_band_handling": RULES[rr.rule_id].price_band,
               "deviation_reference": None, "deviation_approved_by": None,
               "simulated": rr.rule_id in SIM_RULES, "evaluated_at": ts(13, 9, 41)} for rr in rule_results],
    "limits": [{"name": lr.name, "clause": lr.clause, "limit": str(lr.limit), "utilisation": str(lr.utilisation),
                "pending": str(lr.pending), "amount_tested": str(lr.amount_tested), "headroom": str(lr.headroom),
                "display": {k: display(getattr(lr, k), "INR") for k in
                            ("limit", "utilisation", "pending", "amount_tested", "headroom")},
                "status": lr.status.value, "status_reason": lr.status_reason, "binding": lr.binding,
                "snapshot_as_on": lr.snapshot_as_on.isoformat(), "simulated": True} for lr in limits],
    "conclusion": {"text": conclusion.text, "failing": list(conclusion.failing),
                   "failing_clauses": list(conclusion.failing_clauses), "deviations": list(conclusion.deviations),
                   "manual_review": list(conclusion.manual_review), "conditions": list(conclusion.conditions),
                   "reasons": list(conclusion.reasons)},
}


def metric_fact(metric: str, band: str = "None", period: str = "-") -> dict:
    m = next(x for x in METRICS if x["metric"] == metric and x["price_basis"] == band
             and (x["period"]["label"] if x["period"] else "-") == period)
    return {"kind": "calculated", "record_id": m["record_id"], "version": 1, "key": metric,
            "display_value": m["display_value"], "price_basis": band if band != "None" else None, "source": None}


def field_fact(key: str, period: str | None = None) -> dict:
    period = PERIODS[period].label if period in PERIODS else period
    f = next(x for x in FIELDS + STANDALONE_FIELDS if x["field_name"] == key and x["value"] is not None and (
        period is None or (x["period"] and x["period"]["label"] == period)))
    return {"kind": "extracted", "record_id": f["record_id"], "version": f["version"], "key": key,
            "display_value": f["display_value"], "price_basis": None, "source": f["source"]}


# --- exceptions ----------------------------------------------------------------------------------------------
listing = next(f for f in FIELDS if f["field_name"] == "issue.listing_exchanges")
rhp_listing = gold_cite(g["issue.listing_exchanges"])
ff = next(m for m in METRICS if m["metric"] == "free_float_post_issue")
EXCEPTIONS = [
    dict(key="listing_conflict", type="Conflicting value", severity="High", blocking=True, status="Open",
         description="Listing exchanges: the RHP says BSE and NSE; the Chittorgarh snapshot says BSE only. "
                     "Suggested: the RHP (rank 1), to confirm with a reason. High and blocking: a list has no "
                     "measurable gap, so the difference counts as material.",
         linked=[("field", listing["record_id"], 2, "Listing exchanges")], source=rhp_listing, created=ts(13, 11, 12)),
    dict(key="nse_stale", type="Stale market data", severity="Medium", blocking=False, status="Open",
         description="NSE issue information snapshot (data as of 12 Oct 2026, 18:00 IST) is more than 24 hours "
                     "older than the appraisal as-of time (14 Oct 2026, 09:00 IST).",
         linked=[("document", DOCS["nse"]["document_id"], 1, DOCS["nse"]["file_name"])],
         source=cite("nse", 1, None, "Web page snapshot", None), created=ts(12, 18, 21)),
    dict(key="promoter_pending", type="Missing field", severity="Critical", blocking=True, status="Open",
         description="Promoter and promoter group post-issue shareholding is pending extraction (RHP printed page "
                     "115).", linked=[("field", fid("shareholding.promoter_post_shares")[0], 1,
                                        "Promoter and promoter group shares (post-issue)")],
         source=cite("rhp", 119, "115", "Capital structure", None), created=ts(12, 11, 2)),
    dict(key="free_float_unsupported", type="Unsupported calculation", severity="High", blocking=True,
         status="Open", description="Free float (post-issue) cannot be computed: promoter shareholding is missing. "
                                    "R4 is Manual review.",
         linked=[("metric", ff["record_id"], 1, "Free float (post-issue)"), ("rule", RULE_IDS["R4"], 1, "R4")],
         source=None, created=ts(13, 9, 15)),
    dict(key="policy_unconfirmed", type="Policy uncertainty", severity="High", blocking=True, status="Open",
         description="Policy version is UNCONFIRMED: rule clauses cite the problem statement until the bank's policy "
                     "extract is confirmed. The conclusion is capped at Manual review required.",
         linked=[("rule", RULE_IDS[r], 1, r) for r in RULE_IDS], source=None, created=ts(13, 9, 41)),
    dict(key="growth_cross_basis", type="Calculation guard", severity="Medium", blocking=False, status="Open",
         description="Revenue growth for FY25 is not computed: FY24 is restated on a standalone basis only "
                     f"(RHP printed page {bs['page_label']}) and FY25 on a consolidated basis. FY24 figures are in "
                     "the Standalone view; R3 needs a reviewer to decide whether the track record may combine bases. "
                     f"The issuer's own figure ({IR_FY25['printed']}%, RHP printed page {IR['source']['page_label']}) "
                     f"is shown beside it as {issuer_reported.LABEL}, {issuer_reported.CAVEAT}.",
         linked=[("metric", METRIC_IDS[("revenue_growth_yoy", "None", "FY25")], 1, "Revenue growth (FY25)"),
                 ("rule", RULE_IDS["R3"], 1, "R3")], source=BASIS_CITE, created=ts(13, 9, 15)),
    dict(key="price_low_conf", type="Low confidence", severity="Medium", blocking=True, status="Resolved",
         description="Upper price band read from the Hindi advertisement by OCR with low confidence.",
         linked=[("field", fid("issue.price_band_upper")[0], 1, "Price band (upper)")], source=ad_hi_band,
         created=ts(12, 11, 3), resolution={"action": "confirm", "value": "700",
                                            "source_document_id": DOCS["ad_en"]["document_id"]},
         rationale="Matches the English advertisement; Devanagari digits read as 700.",
         resolved_by=REVIEWER["name"], resolved_at=ts(13, 16, 40)),
]
EXCEPTION_ROWS = [{
    "exception_id": EXC[e["key"]], "version": 2 if e["status"] != "Open" else 1, "type": e["type"],
    "severity": e["severity"], "blocking": e["blocking"], "clear_before_final": e["type"] == "Conflicting value",
    "status": e["status"], "description": e["description"],
    "linked_records": [{"record_type": t, "record_id": i, "version": v, "label": lbl} for t, i, v, lbl in e["linked"]],
    "source": e["source"], "resolution": e.get("resolution"), "rationale": e.get("rationale"),
    "resolved_by": e.get("resolved_by"), "resolved_at": e.get("resolved_at"), "created_at": e["created"],
} for e in EXCEPTIONS]


def counts(rows: list[dict]) -> dict:
    open_rows = [r for r in rows if r["status"] == "Open"]
    by_sev = {s: sum(r["severity"] == s for r in open_rows) for s in ("Critical", "High", "Medium", "Low")}
    by_type: dict[str, int] = {}
    for r in open_rows:
        by_type[r["type"]] = by_type.get(r["type"], 0) + 1
    return {"open": len(open_rows), "open_blocking": sum(r["blocking"] for r in open_rows),
            "by_severity": by_sev, "by_type": by_type}


# --- IC Note ---------------------------------------------------------------------------------------------------
def para(pid: str, tag: str, *segments: Any) -> dict:
    segs, facts = [], []
    for s in segments:
        if isinstance(s, dict):
            segs.append({"text": s["display_value"], "fact_id": s["record_id"]})
            facts.append(s)
        else:
            segs.append({"text": s, "fact_id": None})
    return {"paragraph_id": uid("para", pid), "tag": tag, "segments": segs, "facts": facts}


issue_size_u = metric_fact("issue_size", "Upper band")
SECTIONS_SPEC = [
    ("Executive summary", "In review", [
        para("exec-1", "Extracted", field_fact("issuer.legal_name"), " proposes an initial public offering made "
             "entirely as an offer for sale of up to ", field_fact("issue.ofs_shares"), " equity shares of face value ",
             field_fact("issue.face_value"), " each, at a price band of ", field_fact("issue.price_band_lower"), " to ",
             field_fact("issue.price_band_upper"), " per share."),
        para("exec-2", "Calculated", "At the upper band the offer size is ", issue_size_u,
             " and the post-issue market capitalisation is ", metric_fact("market_cap_post_issue", "Upper band"),
             " (", metric_fact("market_cap_post_issue", "Lower band"), " at the lower band)."),
        para("exec-3", "AI narrative", "As an offer for sale, the proceeds go to the selling shareholders and the "
             "company receives none of them."),
    ]),
    ("Company profile", "Draft", [
        para("profile-1", "Extracted", field_fact("issuer.legal_name"), " (CIN ", field_fact("issuer.cin"), ")."),
    ]),
    ("Issue details", "Changes since approval", [
        para("issue-1", "Extracted", "The bid/offer opens on ", field_fact("issue.bid_open"), " and closes on ",
             field_fact("issue.bid_close"), "; the anchor investor bidding date is ", field_fact("issue.anchor_date"),
             ". The minimum bid is ", field_fact("issue.lot_size"), " equity shares."),
        para("issue-2", "Extracted", "The book running lead managers are ", field_fact("issue.brlms"),
             "; the registrar is ", field_fact("issue.registrar"), "."),
    ]),
    ("Financial performance", "Draft", [
        para("fin-1", "Extracted", "Restated consolidated revenue from operations was ",
             field_fact("financial.revenue_from_operations", "FY25"), " in FY25 and ",
             field_fact("financial.revenue_from_operations", "FY26"), " in FY26. FY24 is restated on a standalone "
             "basis only: revenue from operations was ", field_fact("financial.revenue_from_operations", "FY24"),
             "."),
        para("fin-2", "Calculated", "Revenue changed by ", metric_fact("revenue_growth_yoy", "None", "FY26"),
             " in FY26; growth for FY25 is not computed because FY24 is on a different reporting basis. PAT margin "
             "was ", metric_fact("pat_margin", "None", "FY26"), " in FY26."),
        para("fin-3", "Extracted", "Restated consolidated profit after tax was ", field_fact("financial.pat", "FY25"),
             " and ", field_fact("financial.pat", "FY26"), " for FY25 and FY26 (standalone FY24: ",
             field_fact("financial.pat", "FY24"), "); the three months ended June 30, 2026 show ",
             field_fact("financial.pat", "3M Jun-2026"), "."),
    ]),
    ("Strengths", "Draft", []),
    ("Key risks", "Draft", []),
    ("Valuation and peers", "Draft", [
        para("val-1", "Calculated", "On FY26 diluted EPS of ", field_fact("financial.diluted_eps", "FY26"),
             ", the issue is priced at ", metric_fact("pe", "Lower band", "FY26"), " to ",
             metric_fact("pe", "Upper band", "FY26"), " earnings."),
    ]),
    ("Anchor analysis", "Draft", [
        para("anchor-1", "Calculated", "Anchor investors were allocated ", field_fact("anchor.total_amount"), ", ",
             metric_fact("anchor_share_of_issue", "Upper band"), " of the offer at the upper band."),
    ]),
    ("Policy compliance and limits", "Draft", [
        para("policy-1", "Calculated", "The policy checks give: " + "; ".join(
            f"{r['rule_id']} {r['status']}" for r in POLICY["rules"]) + f". Overall: {conclusion.text}. "
            f"Limits and headroom use {SIM}."),
    ]),
    ("Recommendation", "Draft", []),
]
SECTIONS = []
for order, (name, status, paragraphs) in enumerate(SECTIONS_SPEC, start=1):
    facts = [f for p in paragraphs for f in p["facts"]]
    sources = []
    for f in facts:
        if f["source"] and (f["source"]["document_id"], f["source"]["page_index"]) not in {
                (s["document_id"], s["page_index"]) for s in sources}:
            sources.append(f["source"])
    approval = None
    changes: list[dict] = []
    if status == "Changes since approval":
        approval = {"approved_by": REVIEWER["name"], "approved_at": ts(13, 10, 30),
                    "bound_versions": [{"record_id": listing["record_id"], "version": 1}]}
        changes = [{"record_type": "field", "record_id": listing["record_id"], "label": "Listing exchanges",
                    "from_version": 1, "to_version": 2, "reason": "New Chittorgarh candidate raised a Conflict"}]
    SECTIONS.append({
        "section_id": uid("section", name), "version": 2 if approval else 1, "order": order, "section_name": name,
        "reviewer_status": status, "paragraphs": [{k: v for k, v in p.items() if k != "facts"} for p in paragraphs],
        "verified_facts": [{"record_id": f["record_id"], "version": f["version"], "key": f["key"],
                            "display_value": f["display_value"], "source": f["source"]}
                           for f in facts if f["kind"] == "extracted"],
        "calculated_facts": [{"record_id": f["record_id"], "version": f["version"], "key": f["key"],
                              "display_value": f["display_value"], "price_basis": f["price_basis"]}
                             for f in facts if f["kind"] == "calculated"],
        "sources": sources, "locked": False, "approval": approval, "changes_since_approval": changes,
        "requires_human": name == "Recommendation",
        "empty_reason": ("Written and signed by a human; the system never recommends" if name == "Recommendation"
                         else "No verified facts yet for this section" if not paragraphs else None),
    })

# --- audit trail (real hash chain) ---------------------------------------------------------------------------------
def ev(t: str, actor: dict | str, action: str, record_type: str, record_id: str | None, version: int | None,
       before: Any = None, after: Any = None, reason: str | None = None, source: dict | None = None,
       model_id: str | None = None, prompt_version: str | None = None) -> dict:
    user = isinstance(actor, dict)
    return {"timestamp": t, "actor": actor["name"] if user else actor, "actor_type": "user" if user else "system",
            "action": action, "record_type": record_type, "record_id": record_id, "version": version,
            "before": before, "after": after, "reason": reason,
            "source": None if source is None else {k: source[k] for k in ("document_id", "file_name", "page_index",
                                                                         "page_label", "section")},
            "model_id": model_id, "prompt_version": prompt_version, "code_version": "0.1.0"}


pat_fy26 = next(f for f in FIELDS if f["field_name"] == "financial.pat" and f["period"]["label"] == "FY26")
upper = next(f for f in FIELDS if f["field_name"] == "issue.price_band_upper")
issue_section = next(s for s in SECTIONS if s["section_name"] == "Issue details")
raw_events = [
    ev(ts(12, 10, 0), ANALYST, "case.created", "case", CASE_ID, 1, None,
       {"issuer_name": "Tonbo Imaging India Limited", "appraisal_as_of": AS_OF.isoformat()}),
    *[ev(d["ingested_at"], "system:s1_ingest", "document.ingested", "document", d["document_id"], 1, None,
         {"file_name": d["file_name"], "checksum": d["checksum"], "simulated": d["simulated"]})
      for d in sorted(DOCS.values(), key=lambda d: d["ingested_at"]) if d["ingested_at"] <= ts(13, 12, 0)],
    ev(ts(12, 18, 21), "system:s1_ingest", "snapshot.marked_stale", "document", DOCS["nse"]["document_id"], 1,
       {"stale": False}, {"stale": True}, "Data as-of more than 24 hours before the appraisal as-of time"),
    ev(ts(12, 11, 0), "system:s5_validate", "field.resolved", "field", pat_fy26["record_id"], 1, None,
       {"value": pat_fy26["value"], "validation_status": "Auto-validated"}, "Parser and vision agree",
       pat_fy26["source"], "qwen/qwen3.8-27b", "financial_table.v1"),
    ev(ts(12, 11, 0), "system:s5_validate", "field.resolved", "field", listing["record_id"], 1, None,
       {"value": ["BSE", "NSE"], "validation_status": "Auto-validated"}, None, rhp_listing),
    ev(ts(13, 9, 15), "system:s6_calculate", "metrics.computed", "case", CASE_ID, 1, None,
       {"metrics": len(METRICS), "calc_code_version": "0.1.0"}),
    ev(ts(13, 9, 40), ANALYST, "case.amount_tested_set", "case", CASE_ID, 1, None,
       {"amount_tested": str(AMOUNT_TESTED)}, "Testing headroom at ₹15 crore (Simulated data)"),
    ev(ts(13, 9, 41), "system:s7_policy", "policy.evaluated", "case", CASE_ID, 1, None,
       {"rules_version": RULES.rules_version, "conclusion": conclusion.text}),
    ev(ts(13, 10, 30), REVIEWER, "section.approved", "ic_note_section", issue_section["section_id"], 1,
       {"reviewer_status": "In review"}, {"reviewer_status": "Approved"}, "Issue facts match the RHP cover page"),
    ev(ts(13, 11, 12), "system:s5_validate", "field.conflict_raised", "field", listing["record_id"], 2,
       {"value": ["BSE", "NSE"], "validation_status": "Auto-validated"},
       {"value": None, "validation_status": "Conflict"}, "Chittorgarh snapshot disagrees beyond tolerance", chit),
    ev(ts(13, 11, 12), "system:s9_review", "section.approval_withdrawn", "ic_note_section",
       issue_section["section_id"], 2, {"reviewer_status": "Approved"},
       {"reviewer_status": "Changes since approval"}, "A bound record changed: Listing exchanges v1 -> v2"),
    ev(ts(13, 16, 40), REVIEWER, "field.confirmed", "field", upper["record_id"], 2,
       {"value": "700", "validation_status": "Extracted", "confidence": "Low"},
       {"value": "700", "validation_status": "Reviewer-confirmed"},
       "Matches the English advertisement; Devanagari digits read as 700.", upper["source"]),
    ev(ts(13, 16, 40), REVIEWER, "exception.resolved", "exception", EXC["price_low_conf"], 2,
       {"status": "Open"}, {"status": "Resolved"}, "Confirmed against the English advertisement"),
]
raw_events.sort(key=lambda e: e["timestamp"])
AUDIT, prev = [], GENESIS
for seq, e in enumerate(raw_events, start=1):
    payload = {"event_id": uid("event", str(seq)), **e}
    h = event_hash(payload, prev)
    AUDIT.append({"seq": seq, **payload, "prev_hash": prev, "hash": h})
    prev = h

# --- case, documents, pages, outputs -----------------------------------------------------------------------------
STAGES = [("Ingestion", "done", ts(12, 10, 16)), ("Public inputs", "done", ts(13, 11, 10)),
          ("Extraction", "done", ts(12, 11, 0)), ("Analytics", "done", ts(13, 9, 15)),
          ("Compliance", "done", ts(13, 9, 41)), ("Output", "pending", None), ("Review", "running", None)]
CASE = {
    "case_id": CASE_ID, "issuer_name": "Tonbo Imaging India Limited", "ipo_type": "Mainboard", "issue_type": "ofs",
    "appraisal_as_of": AS_OF.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "state": "In review",
    "pinned": {"policy_version": RULES.policy_version, "rules_version": RULES.rules_version,
               "template_version": "ic-note-template-0.1", "exposure_document_id": DOCS["exposure"]["document_id"],
               "exposure_as_on": SNAPSHOT.isoformat()},
    "key_dates": {"anchor_date": "2026-10-14", "bid_open": "2026-10-15", "bid_close": "2026-10-19"},
    "price_band": {"lower": "665", "upper": "700", "display": "₹665 – ₹700"},
    "amount_tested": POLICY["amount_tested"],
    "stages": [{"name": n, "status": s, "finished_at": t} for n, s, t in STAGES],
    "exception_counts": counts(EXCEPTION_ROWS),
    "conclusion": {"text": conclusion.text, "reasons": list(conclusion.reasons)},
    "current_version": {"version_number": 1, "manifest_hash": hashlib.sha256(b"illustrative-manifest-v1").hexdigest(),
                        "approval_status": "In review", "created_at": ts(13, 9, 42)},
    "simulated_inputs": ["exposure_summary.csv", "pending_commitments.csv", "investment_policy_extract.md"],
    "created_by": ANALYST["name"], "created_at": ts(12, 10, 0), "updated_at": ts(13, 16, 40),
}
PAGES = {}
for d_key, idx, label, section in [("rhp", 0, None, "Cover page"), ("rhp", 1, None, "Cover page"),
                                   ("rhp", 93, "89", "Restated financial information"),
                                   ("rhp", 110, "106", "Capital structure"), ("rhp", 119, "115", "Capital structure"),
                                   ("ad_en", 0, None, "Price band advertisement"),
                                   ("ad_hi", 0, None, "Price band advertisement (Hindi)"),
                                   ("anchor", 3, None, "Anchor allocation"), ("nse", 1, None, "Web page snapshot"),
                                   ("chittorgarh", 0, None, "Web page snapshot")]:
    w, h = PAGE_SIZES.get((d_key, idx), A4)
    ocr = d_key == "ad_hi"
    PAGES[f"{DOCS[d_key]['document_id']}:{idx}"] = {
        "document_id": DOCS[d_key]["document_id"], "page_index": idx, "page_label": label, "width": w, "height": h,
        "section": section, "has_text_layer": not ocr, "ocr_engine": "Textract" if ocr else None,
        "language": "hi" if d_key == "ad_hi" else "en", "rotation": 0}
OUTPUTS = [{"output_id": uid("output", k), "kind": k, "format": f, "case_version": 1,
            "manifest_hash": CASE["current_version"]["manifest_hash"], "status": "Draft", "generated_at": ts(13, 9, 50),
            "label": f"First draft · {SIM}", "download_url": f"/api/v1/cases/{CASE_ID}/outputs/{uid('output', k)}/file"}
           for k, f in (("IPO Working", "xlsx"), ("IC Note", "docx"), ("Exception Report", "xlsx"),
                        ("Audit Trail", "csv"))]


# --- write -----------------------------------------------------------------------------------------------------------
def write(name: str, body: Any) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    data = {"_mock": MOCK_META, **body} if isinstance(body, dict) else body
    (OUT / name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


documents = [{k: d[k] for k in ("document_id", "file_name", "doc_type", "version_or_date", "replaces", "scope",
                                "source_owner", "confidentiality", "checksum", "ingested_at", "page_count",
                                "ocr_page_indexes", "simulated", "snapshot")} for d in DOCS.values()]
write("me.json", {"user": {**REVIEWER, "clearance": "Confidential"}})
write("cases.json", {"items": [{k: CASE[k] for k in ("case_id", "issuer_name", "ipo_type", "issue_type",
                                                      "appraisal_as_of", "state", "updated_at")}
                               | {"conclusion": CASE["conclusion"]["text"],
                                  "open_blocking": CASE["exception_counts"]["open_blocking"]}],
                     "next_cursor": None})
write("case.json", CASE)
write("documents.json", {"items": documents, "next_cursor": None})
write("pages.json", {"pages": PAGES})
non_financial = [f for f in FIELDS if f["reporting_basis"] == "Not applicable"]
write("fields.consolidated.json", {"case_id": CASE_ID, "basis": "Consolidated", "items": FIELDS})
write("fields.standalone.json", {"case_id": CASE_ID, "basis": "Standalone", "items": non_financial + STANDALONE_FIELDS})
write("candidates.json", {"by_field": {k: {"items": v} for k, v in CANDIDATES.items()}})
write("metrics.json", {"case_id": CASE_ID, "items": METRICS})
write("policy-checks.json", {"case_id": CASE_ID, **POLICY})
write("exceptions.json", {"case_id": CASE_ID, "items": EXCEPTION_ROWS, "counts": counts(EXCEPTION_ROWS)})
write("ic-note.json", {"case_id": CASE_ID, "case_version": 1, "template_version": "ic-note-template-0.1",
                       "simulated": True, "simulated_label": SIM, "sections": SECTIONS})
write("audit-events.json", {"case_id": CASE_ID, "items": AUDIT, "next_cursor": None})
write("audit-verify.json", {"case_id": CASE_ID, "ok": True, "events_checked": len(AUDIT), "first_bad_seq": None})
write("outputs.json", {"case_id": CASE_ID, "items": OUTPUTS})
print(f"wrote {len(list(OUT.glob('*.json')))} mock files to {OUT.relative_to(REPO)}; "
      f"rules: {', '.join(f'{r.rule_id} {r.status.value}' for r in rule_results)}; conclusion: {conclusion.text}")
