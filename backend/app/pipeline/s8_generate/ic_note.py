"""
Builds the IC Note (Word, then PDF through LibreOffice) from one frozen Case Version; tags paragraphs Extracted /
Calculated / AI narrative (design §4.9).

- Layout: the DCM desk's own IC Note (catalogue/ic_note_template.yaml): its headings, order and tables, filled by
  ic_note_bank.py from the IPO Working's own values, then Annexure 2 with the contents the bank's investment policy
  requires (decision 14 Dec 2026). Each Annexure 2 section shows, under visible sub-headings,
  its verified facts (Extracted: an Extracted Field Record, with "RHP p. 89" style citations from the printed page
  label), its system calculations (Calculated: a Calculated Metric Record, at both price-band ends where it is band
  dependent) and the reviewer's judgement (an empty box the system never fills, with the offer document pages to
  read listed). A fact or calculation the version does not have says "Not available"; a field the documents do
  not print but the catalogue derives says so and points to its calculation. A section that prints any gap (a
  Not available line, pending bank inputs, no narrative) carries the "Not available" tag on its IC Note Section
  record, which completeness counts. Numbers are filled by code from the records; no number is ever typed in.
- Financial performance is on the case's primary basis; the other basis is an appendix table. Missing values say
  "Not available" (or Not applicable with the rule's note), never a guess.
- AI narrative (Strengths, Key risks): only the sentences narrative_guard.py let through (narrative.py:
  placeholders filled by code, post-checked), each tagged AI narrative with its RHP page citations; when there is
  none, the section says why and is left to the reviewer. No unguarded LLM text is ever printed. The section
  record keeps the placeholder draft (narrative_template) beside the filled text.
- Recommendation: the decision is always empty, with the reviewer sign-off box; only computed proposal parameters
  (the maximum application in whole lots at the upper price) are prefilled, labelled as not a recommendation. The
  policy section states the rules' overall eligibility statement (conclusion.py), never a recommendation.
- Bank-level figures (paid-up capital and reserves, net worth, capital funds, current exposure) are inputs from the
  bank's files, cited; until filed, the limit sections say so.
- Stamp in the first table and the footer; DRAFT in the header while open exceptions keep the version in Draft;
  "Simulated data" when any source is simulated.
- One IC Note Section record per section and case version, citing the record versions it used.

Inputs:   Frozen case version, documents, Stamp, the conclusion text
Outputs:  .docx bytes (+ .pdf bytes when LibreOffice is installed); IC Note Section records
Tests:    tests/test_generate.py: recommendation empty with the sign-off box; DRAFT while critical exceptions open
Design:   docs/design.md §4.9
Status:   done (see docs/file-ownership.md); the layout is the desk's own note (ic_note_bank.py)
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
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import Availability, PriceBasis, ReportingBasis
from app.models.ic_note_section import IcNoteSection
from app.pipeline.s5_validate.availability import DERIVED_NOTE, primary_basis
from app.pipeline.s8_generate.excel_working import clean_text, label
from app.pipeline.s8_generate.freeze import Frozen
from app.pipeline.s8_generate.stamping import NOT_A_RECOMMENDATION, SIMULATED, Stamp

_CATALOGUE = Path(__file__).resolve().parents[2] / "catalogue"
_TEMPLATE = yaml.safe_load((_CATALOGUE / "ic_note_template.yaml").read_text(encoding="utf-8"))
TEMPLATE_VERSION = str(_TEMPLATE["template_version"])
GREY, RED = RGBColor(0x80, 0x80, 0x80), RGBColor(0xC0, 0x00, 0x00)
DOC_SHORT = {"rhp": "RHP", "drhp": "DRHP", "rhp_addendum": "RHP addendum", "price_band_ad_en": "Price band ad",
             "price_band_ad_hi": "Price band ad (Jansatta)", "anchor_filing": "Anchor letter",
             "rating_rationale": "Rating rationale", "exposure_summary": "Exposure summary",
             "official_filing": "Exchange filing",
             "investment_policy": "Investment policy"}
NARRATIVE_PENDING = ("AI narrative not generated: the narrative guard (placeholders filled by code, every number "
                     "post-checked) is not built yet. To be written by the reviewer.")


def load_sections(path: Path | None = None) -> list[dict[str, Any]]:
    """The template's sections, each a mapping with at least a name (see ic_note_template.yaml)."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path else _TEMPLATE
    return [s if isinstance(s, dict) else {"name": s} for s in data["sections"]]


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
    if unit == "days":
        return f"{_indian(value, 0)} days"
    return str(value)


def _cite(rec: Any, docs: dict[Any, Any]) -> str:
    d = docs.get(rec.source_document_id)
    if d is None:
        return ""
    if d.doc_type.value == "exposure_summary" and rec.page_label:               # a spreadsheet: cited by cell
        return f"{DOC_SHORT['exposure_summary']} cell {rec.page_label}"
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
        par.add_run(clean_text(f"Not applicable ({rec.note})") if rec.note else "Not applicable")
    elif rec.validation_status.value == "Conflict":
        par.add_run("Conflict: sources disagree; for the reviewer to resolve")
    elif rec.value is None and (rec.note or "").startswith(DERIVED_NOTE) and " derived by " in rec.note:
        metric = rec.note.split(" derived by ", 1)[1].split()[0]          # catalogue-declared (fields.yaml derived)
        par.add_run(f"Not printed; derived in System calculations ({label(metric)})")
        _tag(par, "Calculated")
        return
    elif rec.value is None:
        par.add_run("Not available")
        _tag(par, "Not available")
        return
    else:
        par.add_run(clean_text(display(rec.value, rec.unit)))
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
            r = par.add_run(clean_text(f" ({ms[0].note})"))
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
                row[i].text = clean_text(display(f.value, f.unit))
    src = sorted({_cite(f, docs) for f in used if f.value is not None} - {""})
    par = doc.add_paragraph(f"Sources: {', '.join(src)}" if src else "")
    _tag(par, "Extracted")
    return used


def _part(doc: Any, title: str) -> None:
    run = doc.add_paragraph().add_run(title)
    run.bold, run.font.size, run.font.color.rgb = True, Pt(9), GREY


def _pages(refs: list[dict[str, Any]]) -> str:
    """Printed page labels as ranges ("189-215"), PDF page numbers where none is printed."""
    labels = [str(r.get("page_label") or f"PDF {r['page_index'] + 1}") for r in refs]
    out: list[str] = []
    run: list[str] = []
    for lab in labels:
        if run and lab.isdigit() and run[-1].isdigit() and int(lab) == int(run[-1]) + 1:
            run.append(lab)
            continue
        if run:
            out.append(run[0] if len(run) == 1 else f"{run[0]}-{run[-1]}")
        run = [lab]
    if run:
        out.append(run[0] if len(run) == 1 else f"{run[0]}-{run[-1]}")
    return ", ".join(out)


def _evidence(doc: Any, sections: list[str], evidence: dict[str, list[dict[str, Any]]], docs: dict[Any, Any]) -> None:
    _part(doc, "Pages for the reviewer")
    for name in sections:
        refs = evidence.get(name, [])
        if refs:
            d = docs.get(next(iter(refs))["document_id"]) or docs.get(_uuid(next(iter(refs))["document_id"]))
            short = DOC_SHORT.get(d.doc_type.value, d.doc_type.value) if d is not None else "Offer document"
            doc.add_paragraph(f"{name}: {short} p. {_pages(refs)}", style="List Bullet")
        else:
            doc.add_paragraph(f"{name}: no pages classified in the offer document", style="List Bullet")


def _uuid(v: Any) -> Any:
    import uuid

    try:
        return uuid.UUID(str(v))
    except ValueError:
        return v


def _judgement(doc: Any, prompt: str) -> None:
    _part(doc, "Reviewer judgement")
    box = doc.add_table(rows=1, cols=1)
    box.style = "Table Grid"
    cell = box.rows[0].cells[0]
    cell.text = ""
    r = cell.paragraphs[0].add_run(f"{prompt} To be written by the reviewer.")
    r.italic, r.font.color.rgb = True, GREY
    _tag(cell.paragraphs[0], "Reviewer judgement")


def _facts(doc: Any, keys: list[str], fields: list[Any], docs: dict[Any, Any]) -> list[Any]:
    used = []
    _part(doc, "Verified facts")
    for key in keys:
        hits = sorted((f for f in fields if _match(f.field_name, [key]) and not f.period_label),
                      key=lambda f: f.field_name)
        if not hits and not key.endswith(".*"):
            par = doc.add_paragraph(style="List Bullet")
            par.add_run(f"{label(key)}: ").bold = True
            par.add_run("Not available")
            _tag(par, "Not available")
        for f in hits:
            if f not in used:
                _field_line(doc, f, docs)
                used.append(f)
    return used


def _calculations(doc: Any, names: list[str], metrics: list[Any], basis: ReportingBasis) -> list[Any]:
    _part(doc, "System calculations")
    pool = [m for m in metrics if m.reporting_basis in (basis, ReportingBasis.NOT_APPLICABLE)]
    used = []
    for name in names:
        got = _metric_lines(doc, pool, name)
        if not got:
            par = doc.add_paragraph(style="List Bullet")
            par.add_run(f"{label(name)}: ").bold = True
            par.add_run("Not available")
            _tag(par, "Not available")
        used += got
    return used


def _tests_table(doc: Any, tests: list[Any], ids: set[str] | None = None) -> None:
    t = doc.add_table(rows=1, cols=4)
    t.style = "Light Grid Accent 1"
    for i, h in enumerate(("Rule", "Clause", "Status", "Reason")):
        t.rows[0].cells[i].text = h
    for test in sorted(tests, key=lambda t: t.rule_id):
        if ids is not None and test.rule_id not in ids:
            continue
        row = t.add_row().cells
        row[0].text, row[1].text = f"{test.rule_id} {test.rule_description}", test.policy_clause
        row[2].text, row[3].text = test.status.value, clean_text(test.status_reason or "")


def _narrative(doc: Any, n: Any) -> None:
    printed = n.printed if n is not None else []
    if n is not None and n.locked is not None:              # the reviewer's text, never refreshed
        for line in [x for x in n.locked.narrative.splitlines() if x.strip()]:
            _tag(doc.add_paragraph(clean_text(line), style="List Bullet"), "AI narrative")
        doc.add_paragraph("Edited by a reviewer; kept as written.").runs[0].italic = True
        if n.stale:
            doc.add_paragraph(f"Stale: {len(n.stale)} value(s) this text was written on have changed "
                              f"since; see the Stale narrative exception.").runs[0].bold = True
        return
    for s in printed:
        par = doc.add_paragraph(clean_text(s.text), style="List Bullet")
        cite = ", ".join(f"p. {n.page_labels.get(p, p)}" for p in s.pages)
        if cite:
            par.add_run(f" (RHP {cite})").italic = True
        _tag(par, "AI narrative")
    if not printed:
        text = NARRATIVE_PENDING if n is None else f"AI narrative not available: {n.note}. To be written " \
                                                   f"by the reviewer."
        _tag(doc.add_paragraph(clean_text(text)), "AI narrative")
    elif n.blocked:
        doc.add_paragraph(f"{len(n.blocked)} generated sentence(s) were blocked by the narrative guard and "
                          f"are listed in the exceptions.").runs[0].italic = True


def _limit_table(doc: Any, rows: list[dict[str, Any]], metrics: list[Any], fields: list[Any],
                 docs: dict[Any, Any], clauses: dict[str, str]) -> tuple[list[Any], list[Any]]:
    """The bank's limits (decision 15 Dec 2026): limit (its % from the bank's overlay x the bank figure), the
    current exposure the bank states for it with its caveat and citation, and the amount available. A limit the
    version cannot compute says why below the table (Not available), never a guess."""
    by_metric = {m.metric: m for m in metrics if m.price_basis == PriceBasis.NONE}
    by_field = {f.field_name: f for f in fields if f.availability == Availability.AVAILABLE}
    t = doc.add_table(rows=1, cols=5)
    t.style = "Light Grid Accent 1"
    for i, h in enumerate(("Limit", "Clause", "Limit amount", "Current exposure", "Available")):
        t.rows[0].cells[i].text = h
    used_m: list[Any] = []
    used_f: list[Any] = []
    missing: list[str] = []

    def shown(m: Any) -> str:
        return display(m.result, m.unit) if m is not None and m.result is not None else "Not available"

    for r in rows:
        lim = by_metric.get(r["limit"])
        avail = by_metric.get(r["available"]) if r.get("available") else None
        cur = by_field.get(r["current"]) if r.get("current") else None
        used_m += [m for m in (lim, avail) if m is not None and m not in used_m]
        if cur is not None and cur not in used_f:
            used_f.append(cur)
        cells = t.add_row().cells
        cells[0].text, cells[1].text, cells[2].text = r["label"], clauses.get(r.get("param", ""), ""), shown(lim)
        if r.get("current"):
            note = "; ".join(x for x in (r.get("caveat"), _cite(cur, docs) if cur is not None else None) if x)
            cells[3].text = (clean_text(display(cur.value, cur.unit)) if cur is not None else "Not available") + \
                (f" ({note})" if note else "")
        cells[4].text = shown(avail) if r.get("available") else ""
        if lim is None or lim.result is None:
            why = lim.note if lim is not None and lim.note else "not computed in this version"
            missing.append(f"{r['label']}: Not available ({why})")
    for line in missing:
        _tag(doc.add_paragraph(line), "Not available")
    return used_m, used_f


SECTION_MARK = "[section: "


def _mark(doc: Any, name: str) -> None:
    """A hidden line opening each section ("[section: Limits]"): the desk's headings are not the section names and some
    sections print none, so approval.read_note finds each section's text by it. Not shown or printed."""
    run = doc.add_paragraph().add_run(f"{SECTION_MARK}{name}]")
    run.font.hidden, run.font.size = True, Pt(1)


def _heading(doc: Any, text: str, level: int = 1) -> None:
    """The desk's headings: bold, underlined, 12 point, black."""
    h = doc.add_heading("", level)
    run = h.add_run(text)
    run.bold, run.underline, run.font.size, run.font.color.rgb = True, True, Pt(12 if level == 1 else 11), \
        RGBColor(0, 0, 0)


FONT = "Calibri"   # named in every style, so Word and the PDF (LibreOffice: Carlito, metric-compatible) agree


def _fonts(doc: Any) -> None:
    """Name the font in each style the note uses, instead of the template's theme fonts, which LibreOffice cannot
    resolve and replaces with a serif font in the PDF."""
    for style in doc.styles:
        if getattr(style, "font", None) is None:
            continue
        style.font.name = FONT
        rpr = style.element.get_or_add_rPr()
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            rpr.insert(0, fonts)
        for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
            fonts.set(qn(attr), FONT)
        for theme in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            fonts.attrib.pop(qn(theme), None)


def _keep_rows_whole(doc: Any) -> None:
    """A table row never splits across a page, so a label and its value stay together in the PDF."""
    for t in doc.tables:
        for row in t.rows:
            tr_pr = row._tr.get_or_add_trPr()
            if tr_pr.find(qn("w:cantSplit")) is None:
                tr_pr.append(OxmlElement("w:cantSplit"))


def build_note(frozen: Frozen, *, documents: Iterable[Any], stamp: Stamp, conclusion: str,
               sections: list[dict[str, Any]] | None = None, narratives: dict[str, Any] | None = None,
               evidence: dict[str, list[dict[str, Any]]] | None = None,
               memo_date: Any = None, limit_clauses: dict[str, str] | None = None,
               assumptions: dict[str, Decimal] | None = None) -> tuple[bytes, list[dict[str, Any]]]:
    """The IC Note .docx in the desk's layout and, per section, the records it cited (for the IC Note Section
    records). narratives: by narrative name (Strengths, Key risks); evidence: offer document pages by section
    (records.evidence_pages); assumptions: as for the IPO Working (the application amount, the policy parameters)."""
    from app.pipeline.s8_generate import ic_note_bank as bank

    docs = {d.id: d for d in documents}
    sections = sections or load_sections()
    evidence = evidence or {}
    basis = primary_basis(frozen.fields)
    doc = Docx()
    doc.styles["Normal"].font.size = Pt(10)
    _fonts(doc)
    head = doc.sections[0].header.paragraphs[0]
    if stamp.draft:
        r = head.add_run("DRAFT")
        r.bold, r.font.size, r.font.color.rgb = True, Pt(28), RED
        head.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if stamp.simulated:
        line = doc.sections[0].header.add_paragraph()
        line.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = line.add_run(SIMULATED)
        r.font.size, r.font.color.rgb = Pt(8), RED
    doc.sections[0].footer.paragraphs[0].text = stamp.footer()
    top = doc.add_paragraph().add_run(NOT_A_RECOMMENDATION)
    top.italic, top.font.size, top.font.color.rgb = True, Pt(7), GREY

    ctx = bank.Ctx(frozen, docs, bank.sheet_values(frozen, assumptions), stamp.issuer, evidence,
                   _TEMPLATE.get("memo", {}), memo_date, conclusion)
    used_by_section: list[dict[str, Any]] = []
    annexure2 = False
    for order, spec in enumerate(sections, start=1):
        name = spec["name"]
        builder = spec.get("builder")
        if spec.get("part") == "annexure2" and not annexure2:
            annexure2 = True
            doc.add_page_break()
            _heading(doc, "Annexure 2: additional analysis (the investment policy's required contents)")
        _mark(doc, name)
        if spec.get("heading"):
            _heading(doc, spec["heading"], 2 if annexure2 else 1)
        first = len(doc.paragraphs)
        out = bank.Out()
        n = (narratives or {}).get(spec["narrative"]) if spec.get("narrative") else None
        if builder in bank.BUILDERS:
            bank.BUILDERS[builder](doc, ctx, spec, out)
        elif builder == "strengths":
            bank.strengths(doc, ctx, spec, out, n)
        elif builder == "recommendation":
            doc.add_paragraph("Left empty by design: the recommendation and the decision are the reviewer's and the "
                              "committee's. The system's best automated conclusion is a policy eligibility statement, "
                              "never a recommendation.")
            _part(doc, "Computed proposal parameters (not a recommendation)")
            pool = [m for m in frozen.metrics if m.reporting_basis in (basis, ReportingBasis.NOT_APPLICABLE)]
            for metric in spec.get("calculations", []):
                out.metrics += _metric_lines(doc, pool, metric)
            box = doc.add_table(rows=4, cols=2)
            box.style = "Table Grid"
            for i, k in enumerate(("Reviewer", "Recommendation", "Signature", "Date")):
                box.rows[i].cells[0].text = k
            out.tags |= {"Calculated", "Reviewer sign-off"}
        else:                                           # Annexure 2: facts, calculations, narrative, pages, judgement
            if spec.get("facts"):
                out.fields += _facts(doc, spec["facts"], frozen.fields, docs)
                out.tags.add("Extracted")
            if spec.get("calculations"):
                out.metrics += _calculations(doc, spec["calculations"], frozen.metrics, basis)
                out.tags.add("Calculated")
            if spec.get("narrative"):
                _narrative(doc, n)
                out.tags.add("AI narrative")
            if spec.get("evidence"):
                _evidence(doc, spec["evidence"], evidence, docs)
            if spec.get("judgement"):
                _judgement(doc, spec["judgement"])
                out.tags.add("Reviewer judgement")
        gap = any(p.text.endswith("[Not available]") for p in doc.paragraphs[first:]) or (
            builder is None and spec.get("narrative") and (n is None or (n.locked is None and not n.printed)))
        if gap:
            out.tags.add("Not available")                   # the section prints a gap: completeness counts it
        used_by_section.append({"name": name, "order": order, "fields": out.fields, "metrics": out.metrics,
                                "tags": sorted(out.tags), "narrative": n})

    doc.add_page_break()
    _mark(doc, "Document control")
    _heading(doc, "Document control")
    legend = doc.add_paragraph("Tags: [Extracted] a fact read from a cited document page; [Calculated] a figure "
                               "computed by the system from those facts (the IPO Working shows each formula); "
                               "[AI narrative] text the narrative guard checked, cited; [Reviewer judgement] an "
                               "empty box for the reviewer; [Not available] a value the documents do not give.")
    legend.runs[0].font.size = Pt(8)
    table = doc.add_table(rows=0, cols=2)
    table.style = "Table Grid"
    for k, v in stamp.lines():
        row = table.add_row().cells
        row[0].text, row[1].text = k, clean_text(v)
    if stamp.draft_reasons:
        doc.add_paragraph("Open exceptions keeping this note in Draft:").runs[0].bold = True
        for reason in stamp.draft_reasons:
            doc.add_paragraph(clean_text(reason), style="List Bullet")
    other = ReportingBasis.STANDALONE if basis == ReportingBasis.CONSOLIDATED else ReportingBasis.CONSOLIDATED
    _heading(doc, f"Appendix: {other.value.lower()} summary")
    _financial_table(doc, frozen.fields, other, docs)
    _keep_rows_whole(doc)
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
