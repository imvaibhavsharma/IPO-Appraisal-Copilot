"""
Builds the IC Note (Word, then PDF through LibreOffice) from one frozen Case Version; tags paragraphs Extracted /
Calculated / AI narrative (design §4.9).

- Sections and their order come from catalogue/ic_note_template.yaml. Each section shows its facts as cited lines:
  Extracted (an Extracted Field Record, with "RHP p. 89" style citations from the printed page label) or
  Calculated (a Calculated Metric Record, at both price-band ends where it is band dependent). Numbers are filled
  by code from the records; no number is ever typed into text.
- Financial performance is on the case's primary basis; the other basis is an appendix table. Missing values say
  "Not available" (or Not applicable with the rule's note), never a guess.
- AI narrative (Strengths, Key risks): only the sentences narrative_guard.py let through (narrative.py:
  placeholders filled by code, post-checked), each tagged AI narrative with its RHP page citations; when there is
  none, the section says why and is left to the reviewer. No unguarded LLM text is ever printed. The section
  record keeps the placeholder draft (narrative_template) beside the filled text.
- Recommendation: always empty, with the reviewer sign-off box. The policy section states the rules' overall
  eligibility statement (conclusion.py), which is never a recommendation.
- Stamp in the first table and the footer; DRAFT in the header while open exceptions keep the version in Draft;
  "Simulated data" when any source is simulated.
- One IC Note Section record per section and case version, citing the record versions it used.

Inputs:   Frozen case version, documents, Stamp, the conclusion text
Outputs:  .docx bytes (+ .pdf bytes when LibreOffice is installed); IC Note Section records
Tests:    tests/test_generate.py: recommendation empty with the sign-off box; DRAFT while critical exceptions open
Design:   docs/design.md §4.9
Status:   done (see docs/file-ownership.md); the bank's docxtpl template replaces the built-in layout when it arrives
"""

import io
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from docx import Document as Docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import Availability, PriceBasis, ReportingBasis
from app.models.ic_note_section import IcNoteSection
from app.pipeline.s5_validate.availability import primary_basis
from app.pipeline.s8_generate.excel_working import label
from app.pipeline.s8_generate.freeze import Frozen
from app.pipeline.s8_generate.stamping import NOT_A_RECOMMENDATION, Stamp

_CATALOGUE = Path(__file__).resolve().parents[2] / "catalogue"
TEMPLATE_VERSION = "builtin.1"
GREY, RED = RGBColor(0x80, 0x80, 0x80), RGBColor(0xC0, 0x00, 0x00)
DOC_SHORT = {"rhp": "RHP", "drhp": "DRHP", "rhp_addendum": "RHP addendum", "price_band_ad_en": "Price band ad",
             "price_band_ad_hi": "Price band ad (Jansatta)", "anchor_filing": "Anchor letter",
             "rating_rationale": "Rating rationale", "exposure_summary": "Exposure summary",
             "investment_policy": "Investment policy"}
NARRATIVE_PENDING = ("AI narrative not generated: the narrative guard (placeholders filled by code, every number "
                     "post-checked) is not built yet. To be written by the reviewer.")
SECTION_FIELDS = {
    "Executive summary": ["issuer.legal_name", "issue.type", "issue.price_band_lower", "issue.price_band_upper",
                          "issue.ofs_shares", "issue.fresh_issue_amount", "issue.anchor_date", "issue.bid_open",
                          "issue.bid_close"],
    "Company profile": ["issuer.legal_name", "issuer.cin", "issuer.industry", "issuer.credit_rating"],
    "Issue details": ["issue.*", "shareholding.*", "intermediaries.*"],
    "Valuation and peers": ["valuation.*"],
    "Anchor analysis": ["anchor.total_shares", "anchor.total_amount"],
}
SECTION_METRICS = {
    "Executive summary": ["issue_size", "market_cap_post_issue"],
    "Issue details": ["issue_size", "post_issue_shares", "free_float_post_issue", "promoter_pre_pct_computed"],
    "Financial performance": ["revenue_growth_yoy", "revenue_cagr", "ebitda_margin", "pat_margin", "roe", "roce",
                              "debt_to_equity", "interest_coverage"],
    "Valuation and peers": ["market_cap_post_issue", "pe", "ev_ebitda", "pb", "peer_median_pe",
                            "pe_premium_to_peer_median"],
    "Anchor analysis": ["anchor_share_of_issue", "anchor_top5_concentration", "anchor_mix_mf", "anchor_mix_insurer",
                        "anchor_mix_fpi", "anchor_mix_other"],
}
NARRATIVE_SECTIONS = {"Strengths", "Key risks"}


def load_sections(path: Path | None = None) -> list[str]:
    return list(yaml.safe_load((path or _CATALOGUE / "ic_note_template.yaml").read_text(encoding="utf-8"))["sections"])


def _indian(n: Decimal, places: int = 2) -> str:
    q = f"{abs(n):.{places}f}"
    whole, _, frac = q.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join([head, *groups, tail]) if head else ",".join([*groups, tail])
    return ("-" if n < 0 else "") + whole + (f".{frac}" if frac else "")


def display(value: Any, unit: str | None) -> str:
    """Display only: rounding happens here, never in a stored value."""
    if value is None:
        return "Not available"
    if isinstance(value, list):
        if value and all(isinstance(x, dict) for x in value):
            if all("grade" in x for x in value):
                return "; ".join(f"{x.get('agency')} {x.get('text')} ({x.get('instrument')})" for x in value)
            return f"{len(value)} rows"
        return "; ".join(str(x) for x in value)
    if not isinstance(value, Decimal):
        return str(value)
    if unit == "INR":
        return f"₹{_indian(value / Decimal(10_000_000))} crore"
    if unit == "INR_per_share":
        return f"₹{_indian(value)}"
    if unit == "ratio":
        return f"{value * 100:.2f}%"
    if unit == "x":
        return f"{value:.2f}x"
    if unit in ("shares", "count"):
        return _indian(value, 0)
    return str(value)


def _cite(rec: Any, docs: dict[Any, Any]) -> str:
    d = docs.get(rec.source_document_id)
    if d is None:
        return ""
    page = f"p. {rec.page_label}" if rec.page_label else f"PDF page {rec.page_index + 1}" if rec.page_index is not None \
        else ""
    return f"{DOC_SHORT.get(d.doc_type.value, d.doc_type.value)} {page}".strip()


def _match(key: str, patterns: list[str]) -> bool:
    return any(key == p or (p.endswith(".*") and key.startswith(p[:-1])) for p in patterns)


def _tag(par: Any, tag: str) -> None:
    run = par.add_run(f"  [{tag}]")
    run.font.size, run.font.color.rgb = Pt(7), GREY


def _field_line(doc: Any, rec: Any, docs: dict[Any, Any]) -> None:
    par = doc.add_paragraph(style="List Bullet")
    par.add_run(f"{label(rec.field_name)}: ").bold = True
    if rec.availability == Availability.NOT_APPLICABLE:
        par.add_run(f"Not applicable ({rec.note})" if rec.note else "Not applicable")
    elif rec.validation_status.value == "Conflict":
        par.add_run("Conflict: sources disagree; for the reviewer to resolve")
    elif rec.value is None:
        par.add_run("Not available")
        _tag(par, "Not available")
        return
    else:
        par.add_run(display(rec.value, rec.unit))
        if cite := _cite(rec, docs):
            r = par.add_run(f" ({cite})")
            r.font.color.rgb = GREY
    _tag(par, "Extracted")


def _metric_lines(doc: Any, metrics: list[Any], name: str) -> list[Any]:
    used = []
    groups: dict[tuple, list[Any]] = {}
    for m in metrics:
        if m.metric == name:
            groups.setdefault((m.reporting_basis.value, m.period_label), []).append(m)
    for (basis, period), ms in sorted(groups.items(), key=lambda kv: (kv[0][1] or "")):
        par = doc.add_paragraph(style="List Bullet")
        head = label(name) + (f", {period}" if period else "") + (f" ({basis})" if basis != "Not applicable" else "")
        par.add_run(f"{head}: ").bold = True
        parts = []
        for m in sorted(ms, key=lambda m: m.price_basis.value):
            v = display(m.result, m.unit) if m.result is not None else ("NM" if m.is_nm else m.exception_status.value)
            parts.append(f"{m.price_basis.value} {v}" if m.price_basis != PriceBasis.NONE else v)
            used.append(m)
        par.add_run("; ".join(parts))
        if ms[0].note:
            r = par.add_run(f" ({ms[0].note})")
            r.font.color.rgb = GREY
        _tag(par, "Calculated")
    return used


def _financial_table(doc: Any, fields: list[Any], basis: ReportingBasis, docs: dict[Any, Any]) -> list[Any]:
    recs = [f for f in fields if f.field_name.startswith("financial.") and f.reporting_basis == basis
            and f.period_label]
    periods = sorted({(f.period_end, f.period_label) for f in recs if f.period_type and f.period_type.value != "As-on date"})
    stocks = sorted({(f.period_end, f.period_label) for f in recs if f.period_type and f.period_type.value == "As-on date"})
    keys = sorted({f.field_name for f in recs})
    if not keys:
        doc.add_paragraph(f"No {basis.value.lower()} figures in this version.")
        return []
    cols = [p for _, p in periods]
    table = doc.add_table(rows=1, cols=1 + len(cols))
    table.style = "Light Grid Accent 1"
    table.rows[0].cells[0].text = f"{basis.value} (₹ crore unless stated)"
    for i, p in enumerate(cols, start=1):
        table.rows[0].cells[i].text = p
    by = {(f.field_name, f.period_label): f for f in recs}
    end_of = {p: e for e, p in periods}
    stock_label = {e: p for e, p in stocks}
    used = []
    for key in keys:
        row = table.add_row().cells
        row[0].text = label(key)
        for i, p in enumerate(cols, start=1):
            f = by.get((key, p)) or by.get((key, stock_label.get(end_of[p])))
            if f is None:
                continue
            used.append(f)
            if f.availability == Availability.NOT_APPLICABLE:
                row[i].text = "NA"
            elif f.value is None:
                row[i].text = "Not available"
            elif f.unit == "INR":
                row[i].text = _indian(f.value / Decimal(10_000_000))
            else:
                row[i].text = display(f.value, f.unit)
    src = sorted({_cite(f, docs) for f in used if f.value is not None} - {""})
    par = doc.add_paragraph(f"Sources: {', '.join(src)}" if src else "")
    _tag(par, "Extracted")
    return used


def build_note(frozen: Frozen, *, documents: Iterable[Any], stamp: Stamp, conclusion: str,
               sections: list[str] | None = None,
               narratives: dict[str, Any] | None = None) -> tuple[bytes, list[dict[str, Any]]]:
    """The IC Note .docx and, per section, the records it cited (for the IC Note Section records)."""
    docs = {d.id: d for d in documents}
    sections = sections or load_sections()
    basis = primary_basis(frozen.fields)
    doc = Docx()
    head = doc.sections[0].header.paragraphs[0]
    if stamp.draft:
        r = head.add_run("DRAFT")
        r.bold, r.font.size, r.font.color.rgb = True, Pt(28), RED
        head.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if stamp.simulated:
        r = head.add_run("   Simulated data")
        r.bold, r.font.color.rgb = True, RED
    doc.sections[0].footer.paragraphs[0].text = stamp.footer()

    doc.add_heading(f"IC Note: {stamp.issuer}", 0)
    doc.add_paragraph(NOT_A_RECOMMENDATION).runs[0].italic = True
    table = doc.add_table(rows=0, cols=2)
    table.style = "Light List Accent 1"
    for k, v in stamp.lines():
        row = table.add_row().cells
        row[0].text, row[1].text = k, v
    if stamp.draft_reasons:
        doc.add_paragraph("Open exceptions keeping this note in Draft:").runs[0].bold = True
        for reason in stamp.draft_reasons:
            doc.add_paragraph(reason, style="List Bullet")

    used_by_section: list[dict[str, Any]] = []
    for order, name in enumerate(sections, start=1):
        doc.add_heading(f"{order}. {name}", 1)
        fields_used: list[Any] = []
        metrics_used: list[Any] = []
        tags: list[str] = []
        if name == "Recommendation":
            doc.add_paragraph("Left empty by design: the recommendation and the decision are the reviewer's and the "
                              "committee's. The system's best automated conclusion is a policy eligibility statement, "
                              "never a recommendation.")
            box = doc.add_table(rows=4, cols=2)
            box.style = "Table Grid"
            for i, k in enumerate(("Reviewer", "Recommendation", "Signature", "Date")):
                box.rows[i].cells[0].text = k
            tags.append("Reviewer sign-off")
        elif name in NARRATIVE_SECTIONS:
            n = (narratives or {}).get(name)
            printed = n.printed if n is not None else []
            if n is not None and n.locked is not None:              # the reviewer's text, never refreshed
                for line in [x for x in n.locked.narrative.splitlines() if x.strip()]:
                    _tag(doc.add_paragraph(line, style="List Bullet"), "AI narrative")
                doc.add_paragraph("Edited by a reviewer; kept as written.").runs[0].italic = True
                if n.stale:
                    doc.add_paragraph(f"Stale: {len(n.stale)} value(s) this text was written on have changed "
                                      f"since; see the Stale narrative exception.").runs[0].bold = True
                tags.append("AI narrative")
                continue
            for s in printed:
                par = doc.add_paragraph(s.text, style="List Bullet")
                cite = ", ".join(f"p. {n.page_labels.get(p, p)}" for p in s.pages)
                if cite:
                    par.add_run(f" (RHP {cite})").italic = True
                _tag(par, "AI narrative")
            if not printed:
                text = NARRATIVE_PENDING if n is None else f"AI narrative not available: {n.note}. To be written " \
                                                           f"by the reviewer."
                _tag(doc.add_paragraph(text), "AI narrative")
            elif n.blocked:
                doc.add_paragraph(f"{len(n.blocked)} generated sentence(s) were blocked by the narrative guard and "
                                  f"are listed in the exceptions.").runs[0].italic = True
            tags.append("AI narrative")
        elif name == "Financial performance":
            fields_used += _financial_table(doc, frozen.fields, basis, docs)
            for metric in SECTION_METRICS[name]:
                metrics_used += _metric_lines(doc, [m for m in frozen.metrics if m.reporting_basis == basis], metric)
            tags += ["Extracted", "Calculated"]
        elif name == "Policy compliance and limits":
            par = doc.add_paragraph()
            par.add_run("Policy eligibility statement (rules, not a recommendation): ").bold = True
            par.add_run(conclusion)
            _tag(par, "Calculated")
            t = doc.add_table(rows=1, cols=4)
            t.style = "Light Grid Accent 1"
            for i, h in enumerate(("Rule", "Clause", "Status", "Reason")):
                t.rows[0].cells[i].text = h
            for test in sorted(frozen.tests, key=lambda t: t.rule_id):
                row = t.add_row().cells
                row[0].text, row[1].text = f"{test.rule_id} {test.rule_description}", test.policy_clause
                row[2].text, row[3].text = test.status.value, test.status_reason or ""
            tags.append("Calculated")
        if name in SECTION_FIELDS:
            for f in sorted((f for f in frozen.fields if _match(f.field_name, SECTION_FIELDS[name])
                             and not f.period_label),
                            key=lambda f: (SECTION_FIELDS[name].index(f.field_name)
                                           if f.field_name in SECTION_FIELDS[name] else 99, f.field_name)):
                _field_line(doc, f, docs)
                fields_used.append(f)
            tags.append("Extracted")
        if name in SECTION_METRICS and name != "Financial performance":
            for metric in SECTION_METRICS[name]:
                metrics_used += _metric_lines(doc, [m for m in frozen.metrics
                                                    if m.reporting_basis in (basis, ReportingBasis.NOT_APPLICABLE)],
                                              metric)
            tags.append("Calculated")
        n = (narratives or {}).get(name)
        used_by_section.append({"name": name, "order": order, "fields": fields_used, "metrics": metrics_used,
                                "tags": sorted(set(tags)), "narrative": n})

    other = ReportingBasis.STANDALONE if basis == ReportingBasis.CONSOLIDATED else ReportingBasis.CONSOLIDATED
    doc.add_heading(f"Appendix: {other.value.lower()} summary", 1)
    _financial_table(doc, frozen.fields, other, docs)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), used_by_section


def store_sections(session: Session, frozen: Frozen, used: list[dict[str, Any]], documents: Iterable[Any],
                   created_by: str = "system:s8_generate") -> list[IcNoteSection]:
    """One IC Note Section record per section of this case version; stored once (the version is frozen)."""
    cv = frozen.version
    have = list(session.scalars(select(IcNoteSection).where(IcNoteSection.case_version_id == cv.id)))
    if have:
        return have
    docs = {d.id: d for d in documents}
    out = []
    for s in used:
        sources = sorted({(str(f.source_document_id), f.page_label or "") for f in s["fields"]
                          if f.source_document_id and f.source_document_id in docs})
        verified = [{"record_id": str(f.record_id), "version": f.version} for f in s["fields"]]
        calculated = [{"record_id": str(m.record_id), "version": m.version} for m in s["metrics"]]
        n = s.get("narrative")
        if n is not None and n.locked is None:          # the values each printed sentence was written on
            for pid in dict.fromkeys(p for x in n.printed for p in x.placeholders):
                ref = n.placeholders[pid].ref
                (verified if ref["record_type"] == "field" else calculated).append(
                    {"record_id": ref["record_id"], "version": ref["version"], "placeholder": pid})
        if n is not None and n.locked is not None:      # kept as the reviewer wrote it, on the same facts
            verified, calculated = list(n.locked.verified_facts or []), list(n.locked.calculated_facts or [])
        rec = IcNoteSection(
            case_id=cv.case_id, case_version_id=cv.id, section_name=s["name"], order=s["order"],
            verified_facts=verified, calculated_facts=calculated,
            narrative=_narrative_text(s) if "AI narrative" in s["tags"] else "",
            narrative_template=(n.locked.narrative_template if n.locked is not None else
                                "\n".join(x.draft for x in n.printed)) if n is not None else None,
            locked=n is not None and n.locked is not None,
            paragraph_tags=s["tags"],
            sources=[{"document_id": d, "page_label": p} for d, p in sources], created_by=created_by)
        session.add(rec)
        out.append(rec)
    session.flush()
    return out


def _narrative_text(s: dict[str, Any]) -> str:
    n = s.get("narrative")
    if n is None:
        return NARRATIVE_PENDING
    if n.locked is not None:
        return n.locked.narrative
    if not n.printed:
        return f"AI narrative not available: {n.note}"
    return "\n".join(x.text for x in n.printed)


def to_pdf(docx: bytes, timeout: int = 180) -> bytes | None:
    """PDF through headless LibreOffice in an isolated profile; None when LibreOffice is not installed."""
    soffice = shutil.which("soffice") or next((p for p in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                                                           "/usr/bin/soffice", "/usr/lib/libreoffice/program/soffice")
                                               if Path(p).exists()), None)
    if soffice is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "ic_note.docx"
        src.write_bytes(docx)
        profile = (Path(tmp) / "profile").as_uri()
        subprocess.run([soffice, f"-env:UserInstallation={profile}", "--headless", "--convert-to", "pdf",
                        "--outdir", tmp, str(src)], check=True, timeout=timeout, capture_output=True)
        pdf = Path(tmp) / "ic_note.pdf"
        return pdf.read_bytes() if pdf.exists() else None
