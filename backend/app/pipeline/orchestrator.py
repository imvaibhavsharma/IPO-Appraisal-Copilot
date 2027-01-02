"""
Runs stages in order and re-runs only downstream stages after a correction.

Done so far, inline:
- run_extraction, stages 2–5: parse (text layer), classify (rules), extract (text fields on every page of every
  document; the anchor letter's rows and totals; method A tables on the offer document's restated and other
  financial information pages, with the basis statements read from the whole document; method B, the vision
  model, on the RHP pages method A read, through the LLM adapter), resolve; then the bank's
  exposure summary and commitment ledger (CSV/XLSX, read for the resolved issuer and industry), resolve again;
  the accounting checks and the confidence bands they lower (s5_validate/confidence.py); availability.
- run_generate, stages 6–8: calculate and store metrics, evaluate and store the policy tests, freeze a Case
  Version, then build the IPO Working (.xlsx) and the IC Note (.docx, and .pdf when LibreOffice is installed) from
  that version only, stamped, DRAFT while open exceptions keep it in Draft; the workbook is recalculated in
  headless LibreOffice and every formula cell reconciled with Python (excel_recalc.py): any mismatch raises an
  Excel mismatch exception and blocks export (no file of the run is stored); otherwise stored under
  outputs/<case>/v<n>/ with the content hash in the name (storage is write-once).
Each stage is idempotent (stored once, dedupe keys, unchanged records not rewritten, the same records freeze to
the same version), so re-running is safe. A correction re-runs stages 6–7 through api/writes.rerun_downstream. Jobs
run inline (api/jobs.py); an SQS worker is in docs/roadmap.md.
Both summaries carry `timings`: wall-clock seconds per stage (EXTRACTION_STAGES, GENERATE_STAGES), for the job
result and the Evaluation Report's latency per stage. Timings are never part of a record or the audit chain.

Inputs:   case ID, trigger (new doc / correction / rule change)
Outputs:  jobs enqueued, state updates
Tests:    tests/test_generate.py (run_generate on a small case: both files, stamp, DRAFT, recommendation empty;
          every generate stage timed); tests/test_api_jobs.py (timings in the job result);
          scripts/eval_gold.py runs run_extraction on the Tonbo documents
Design:   docs/design.md §3
Status:   done for the prototype (see docs/file-ownership.md)
"""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial
from typing import Any

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.storage import Storage
from app.models.document import CaseDocument, Document
from app.models.enums import DocumentType, ExtractionMethod
from app.pipeline.s2_parse.tables import extract_tables
from app.pipeline.s2_parse.text_layer import parse_document
from app.pipeline.s3_classify.rules import classify_document
from app.pipeline.s4_extract import (
    anchor,
    board,
    exposure,
    headings,
    industry_map,
    eps_note,
    kpi_table,
    peers,
    table_reader,
    text_fields,
    vision_reader,
)
from app.pipeline.s4_extract.period_basis import basis_disagreements, find_basis_statements
from app.pipeline.s4_extract.statement_pages import statement_pages
from app.pipeline.s5_validate.availability import mark_availability
from app.pipeline.s5_validate import confidence, snapshots
from app.pipeline.s5_validate.resolver import resolve_case

OFFER = {DocumentType.RHP, DocumentType.DRHP, DocumentType.RHP_ADDENDUM}
TABLE_SECTIONS = {                                   # section -> the statements its tables are read for
    "Restated financial information": ("balance_sheet", "profit_and_loss", "cash_flow"),
    "Other financial information": ("other_financial_information",),
}


EXTRACTION_STAGES = ("s2_parse", "s3_classify", "s4_extract", "s4_vision", "s4_bank_files", "s5_validate")
GENERATE_STAGES = ("s6_calculate", "s7_policy", "s8_freeze", "s8_excel", "s8_narrative", "s8_ic_note", "s8_store")


@contextmanager
def timed(timings: dict[str, float], stage: str) -> Iterator[None]:
    """Adds the block's wall-clock seconds to timings[stage]; a stage run once per document adds up; a block that
    raises still counts."""
    started = time.perf_counter()
    try:
        yield
    finally:
        timings[stage] = timings.get(stage, 0.0) + time.perf_counter() - started


@dataclass
class ExtractionSummary:
    documents: int = 0
    text_candidates: int = 0
    table_candidates: int = 0
    vision_candidates: int = 0
    vision_notes: list[str] = field(default_factory=list)
    checks: dict[str, int] = field(default_factory=dict)       # accounting checks by status
    issues: list[str] = field(default_factory=list)
    fields_written: int = 0
    conflicts: int = 0
    exceptions: int = 0
    timings: dict[str, float] = field(default_factory=dict)    # stage -> seconds (EXTRACTION_STAGES)


def _read_vision(session: Session, storage: Storage, case_id: Any, doc: Document, data: bytes, text_pages: list,
                 statements: list, read_pages: dict[int, tuple[str, ...]], out: "ExtractionSummary", *,
                 llm_provider: str | None, record_llm: bool) -> None:
    """Method B on the RHP pages method A read: the vision model's transcription, mapped by method A's rules."""
    from app.config import settings
    from app.llm.cache import StorageCache
    from app.llm.router import get_provider

    if (llm_provider or settings.llm_provider) == "none":
        out.vision_notes.append(f"{doc.file_name}: vision cross-check skipped: no model (LLM_PROVIDER=none)")
        return
    provider = get_provider(llm_provider) if llm_provider else None
    words = {p.page_index: p.words for p in text_pages}
    read = vision_reader.read_document(data, read_pages, words, statements, confidentiality=doc.confidentiality.value,
                                       only_by_page=read_pages, provider=provider, cache=StorageCache(storage))
    result = table_reader.ReadResult()
    for page in read:
        result.extend(page.result)
        if page.note:
            out.vision_notes.append(f"{doc.file_name} p{page.page_index}: {page.note}")
    table_reader.only_the_closing_cash(result)
    if record_llm:
        from app.llm.providers.mock import record_fixture
        for page in read:
            if page.log and not page.log.get("cached") and page.raw is not None:
                record_fixture(page.request, page.raw)
    pages_log = [{"page_index": p.page_index, "candidates": len(p.result.candidates), "note": p.note,
                  **{k: p.log.get(k) for k in ("provider", "model", "cached", "tokens_in", "tokens_out")}}
                 for p in read]
    stored = table_reader.store_candidates(session, case_id, doc, result, method=ExtractionMethod.VISION,
                                           code_version=vision_reader.CODE_VERSION, action="document.vision_read",
                                           extra={"pages": pages_log})
    out.vision_candidates += len(stored)


def run_extraction(session: Session, storage: Storage, case_id: Any, *, llm_provider: str | None = None,
                   record_llm: bool = False) -> ExtractionSummary:
    """Stages 2–5 for every document of the case, inline. The caller commits. llm_provider: the vision reader's
    provider (default: settings, mock unless configured); record_llm records real answers as mock fixtures."""
    out = ExtractionSummary()
    docs = list(session.scalars(select(Document).join(CaseDocument, CaseDocument.document_id == Document.id)
                                .where(CaseDocument.case_id == case_id).order_by(Document.ingested_at)))
    statements, basis_doc = [], None
    bank_docs = []
    for doc in docs:
        if doc.doc_type in (DocumentType.PREVIOUS_NOTE, DocumentType.TEMPLATE):
            continue                                   # format references only: never passed to extractors
        if doc.doc_type == DocumentType.EXPOSURE_SUMMARY:
            bank_docs.append(doc)                      # read once the issuer and its industry are resolved
            continue
        with timed(out.timings, "s2_parse"):
            pages = parse_document(session, storage, doc)
        if not pages:
            continue
        out.documents += 1
        with timed(out.timings, "s3_classify"):
            classify_document(session, storage, doc)
        with timed(out.timings, "s4_extract"):          # a `continue` inside still records the time
            text_pages = text_fields.load_pages(session, storage, doc)
            res = cover = text_fields.extract_document(doc.doc_type, text_pages, declared_date=doc.document_date)
            out.text_candidates += len(text_fields.store_candidates(session, case_id, doc, res))
            out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in res.issues]
            if doc.doc_type == DocumentType.ANCHOR_FILING:
                res = anchor.extract_anchor(text_pages)
                out.text_candidates += len(text_fields.store_candidates(
                    session, case_id, doc, res, code_version=anchor.CODE_VERSION, action="document.anchor_read"))
                out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in res.issues]
            if doc.doc_type not in OFFER:
                continue
            issuer = next((c.value for c in cover.candidates if c.field_name == "issuer.legal_name"), None)
            res = text_fields.or_text_issue(partial(peers.extract_peers, text_pages, issuer=issuer), peers.FIELD)
            out.text_candidates += len(text_fields.store_candidates(
                session, case_id, doc, res, code_version=peers.CODE_VERSION, action="document.peers_read"))
            out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in res.issues]
            res = text_fields.or_text_issue(partial(board.extract_board, text_pages), board.FIELD)
            out.text_candidates += len(text_fields.store_candidates(
                session, case_id, doc, res, code_version=board.CODE_VERSION, action="document.board_read"))
            out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in res.issues]
            data = storage.get(doc.storage_path)
            with pymupdf.open(stream=data, filetype="pdf") as pdf:
                found = find_basis_statements((i, p.get_text()) for i, p in enumerate(pdf))
                res = text_fields.or_text_issue(partial(
                    headings.extract_headings, pdf, [p.page_index for p in text_pages if p.section == headings.SECTION]),
                    "issuer.strengths")
            out.text_candidates += len(text_fields.store_candidates(
                session, case_id, doc, res, code_version=headings.CODE_VERSION, action="document.headings_read"))
            out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in res.issues]
            out.issues += [f"{doc.file_name} p{page}: {reason}" for page, reason in basis_disagreements(found)]
            if doc.doc_type == DocumentType.RHP or basis_doc is None:
                statements, basis_doc = found, doc
            read_pages: dict[int, tuple[str, ...]] = {}
            units: table_reader.Units = {}
            own: list[table_reader.TableCandidate] = []
            for section, only in TABLE_SECTIONS.items():
                wanted = statement_pages(((p.page_index, p.words) for p in text_pages if p.section == section), only)
                read = table_reader.read_tables(extract_tables(data, wanted.pages), found, only=only,
                                                notes_before=wanted.notes_before, issuer=issuer, units=units)
                units = read.units
                own += read.candidates
                out.table_candidates += len(table_reader.store_candidates(session, case_id, doc, read))
                out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in read.issues]
                read_pages.update({c.page_index: only for c in read.candidates})
            kpi_pages = kpi_table.kpi_pages((p.page_index, p.words) for p in text_pages
                                            if kpi_table.may_print_kpis(p.section, p.words))
            if kpi_pages:                                  # printed KPIs (ROE, ROCE): not re-read by the vision reader
                read = kpi_table.read_kpi_tables(extract_tables(data, kpi_pages), found, issuer=issuer, units=units, own=own)
                out.table_candidates += len(table_reader.store_candidates(
                    session, case_id, doc, read, code_version=kpi_table.CODE_VERSION, action="document.kpis_read"))
                out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in read.issues]
            eps_pages = eps_note.share_count_pages((p.page_index, p.words) for p in text_pages if p.section == eps_note.SECTION)
            if eps_pages:                                  # the shares behind the basic EPS, for accounting check 4
                units = eps_note.page_units((p.page_index, p.words) for p in text_pages if p.page_index in eps_pages)
                read = eps_note.read_eps_notes(extract_tables(data, eps_pages), found, issuer=issuer, units=units)
                out.table_candidates += len(table_reader.store_candidates(
                    session, case_id, doc, read, code_version=eps_note.CODE_VERSION, action="document.eps_note_read"))
                out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in read.issues]
        if doc.doc_type == DocumentType.RHP and read_pages:
            with timed(out.timings, "s4_vision"):
                _read_vision(session, storage, case_id, doc, data, text_pages, found, read_pages, out,
                             llm_provider=llm_provider, record_llm=record_llm)
    with timed(out.timings, "s5_validate"):
        out.exceptions += len(snapshots.flag_snapshots(session, case_id))   # post-decision ones are left out
        resolved = resolve_case(session, case_id)
    with timed(out.timings, "s4_extract"):
        again = _read_promoter_rows(session, storage, case_id, docs, out) > 0
        again = _read_promoter_offered(session, storage, case_id, docs, out) > 0 or again
    if bank_docs:
        out.documents += len(bank_docs)
        with timed(out.timings, "s4_bank_files"):
            out.table_candidates += _read_bank_files(session, storage, case_id, bank_docs, out.issues)
        again = True
    with timed(out.timings, "s5_validate"):
        if again:
            resolved = resolve_case(session, case_id)
        checked = confidence.apply_checks(session, case_id)   # High needs every covering accounting check to pass
        marked = mark_availability(session, case_id, basis_statements=statements,
                                   basis_document_id=basis_doc.id if basis_doc else None)
    out.checks = {s: sum(1 for r in checked.results if r.status.value == s) for s in ("Pass", "Fail", "Not checked")}
    out.fields_written = len(resolved.written) + len(marked.written)
    out.conflicts = resolved.conflicts
    out.exceptions += len(resolved.exceptions) + len(marked.exceptions) + len(checked.raised)
    return out


def _read_promoter_rows(session: Session, storage: Storage, case_id: Any, docs: list[Document],
                        out: ExtractionSummary) -> int:
    """Promoter and promoter group post-offer shares from the latest English price band ad, checked against the
    RHP's resolved pre-offer total (text_fields.promoter_post_offer); 0 candidates when there is no ad."""
    from app.models.enums import Availability
    from app.pipeline.s5_validate.resolver import latest_fields

    ads = [d for d in docs if d.doc_type == DocumentType.PRICE_BAND_AD_EN]
    if not ads:
        return 0
    pre = next((f.value for f in latest_fields(session, case_id)
                if f.field_name == "shareholding.promoter_pre_shares" and f.availability == Availability.AVAILABLE),
               None)
    doc = ads[-1]                                      # in ingestion order: the later ad wins
    res = text_fields.promoter_post_offer(text_fields.load_pages(session, storage, doc),
                                          rhp_pre_shares=pre if isinstance(pre, Decimal) else None)
    out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in res.issues]
    added = text_fields.store_candidates(session, case_id, doc, res, action="document.promoter_rows_read")
    out.text_candidates += len(added)
    return len(added)


def _read_promoter_offered(session: Session, storage: Storage, case_id: Any, docs: list[Document],
                           out: ExtractionSummary) -> int:
    """What the promoters and the promoter group offer for sale, from the latest RHP's cover, checked against the
    resolved offer for sale, a share count or an amount (text_fields.promoter_offered); 0 when no RHP."""
    from app.models.enums import Availability
    from app.pipeline.s5_validate.resolver import latest_fields

    rhps = [d for d in docs if d.doc_type == DocumentType.RHP]
    if not rhps:
        return 0
    sold = {f.field_name: f.value for f in latest_fields(session, case_id)
            if f.field_name in ("issue.ofs_shares", "issue.ofs_amount") and f.availability == Availability.AVAILABLE
            and isinstance(f.value, Decimal)}
    doc = rhps[-1]                                     # in ingestion order: the later RHP wins
    res = text_fields.promoter_offered(text_fields.load_pages(session, storage, doc),
                                       ofs_shares=sold.get("issue.ofs_shares"), ofs_amount=sold.get("issue.ofs_amount"))
    out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in res.issues]
    added = text_fields.store_candidates(session, case_id, doc, res, action="document.promoter_offered_read")
    out.text_candidates += len(added)
    return len(added)


def _read_bank_files(session: Session, storage: Storage, case_id: Any, docs: list[Document],
                     issues: list[str]) -> int:
    """The latest exposure summary and commitment ledger of the case, for its resolved issuer and industry."""
    from app.models.case import Case
    from app.models.enums import Availability, ReportingBasis
    from app.pipeline.s5_validate.resolver import latest_fields

    case = session.get(Case, case_id)
    read = {}
    for doc in docs:                                   # in ingestion order: the later file of a kind wins
        exp = exposure.read_exposure(storage.get(doc.storage_path), doc.file_name)
        issues += [f"{doc.file_name}: {i}" for i in exp.issues]
        if exp.kind != "unknown":
            read[exp.kind] = (doc, exp)
    if "summary" not in read:
        issues.append("no exposure summary: bank fields not read")
        return 0
    if case is None or case.appraisal_as_of is None:
        issues.append("the case has no appraisal as-of time: bank fields not read (point-in-time)")
        return 0
    resolved = {f.field_name: f.value for f in latest_fields(session, case_id)
                if f.reporting_basis == ReportingBasis.NOT_APPLICABLE and f.availability == Availability.AVAILABLE}
    doc, summary = read["summary"]
    ledger_doc, ledger = read.get("ledger", (None, None))
    _date_summary(session, doc, summary.as_on, issues)
    if case.exposure_document_id != doc.id and not (summary.as_on and summary.as_on > case.appraisal_as_of.date()):
        _pin_exposure(session, case, doc)                        # the summary the bank fields come from
    picked = resolved.get("bank.industry_category")          # a reviewer's pick or an earlier mapping
    found = exposure.bank_fields(summary, ledger, issuer=resolved.get("issuer.legal_name"),
                                 industry=resolved.get("issuer.industry"), group=resolved.get("issuer.group"),
                                 as_of=case.appraisal_as_of, industry_map=industry_map.load_map(),
                                 industry_category=picked if isinstance(picked, str) else None)
    issues += [f"{doc.file_name}: {i}" for i in found.issues]
    industry_rec = next((f for f in latest_fields(session, case_id) if f.field_name == "issuer.industry"), None)
    industry_map.record_outcome(session, case_id, found.industry_mapping, industry_record=industry_rec,
                                category=picked if isinstance(picked, str) and found.industry_mapping is None
                                else None)                     # mapped again: the pick was not a bank row
    return len(exposure.store_candidates(session, case_id, doc, found, ledger_document=ledger_doc))


def _date_summary(session: Session, doc: Document, printed: Any, issues: list[str]) -> None:
    """The limits check needs the exposure figure's date. An undated summary takes the one as_on_date printed in it
    (audited, once); a declared date is kept, and a different printed date is reported, never picked silently."""
    from app.core.audit_chain import append_event

    if printed is None:
        return
    if doc.document_date is None:
        doc.document_date = printed
        append_event(session, actor="system:s4_bank_files", action="document.date_read", record_type="document",
                     record_id=doc.id, source_document_id=doc.id, before_value={"document_date": None},
                     after_value={"document_date": printed.isoformat(), "from": "as_on_date column"})
    elif doc.document_date != printed:
        issues.append(f"{doc.file_name}: declared date {doc.document_date} differs from the as_on_date printed in "
                      f"the file ({printed}); the declared date is kept for the limits check")


def _pin_exposure(session: Session, case: Any, doc: Document) -> None:
    """The case records which exposure summary it uses (pinned.exposure_document_id); a change is audited."""
    from app.core.audit_chain import append_event

    before = str(case.exposure_document_id) if case.exposure_document_id else None
    case.exposure_document_id = doc.id
    append_event(session, actor="system:s4_bank_files", action="case.exposure_pinned", record_type="case",
                 record_id=case.id, version=1, case_id=case.id, before_value={"exposure_document_id": before},
                 after_value={"exposure_document_id": str(doc.id), "file_name": doc.file_name})


@dataclass
class GenerateSummary:
    version_number: int
    manifest_hash: str
    draft: bool
    draft_reasons: tuple[str, ...]
    metrics_written: int
    tests: dict[str, str]                       # rule ID -> status
    conclusion: str
    outputs: dict[str, str]                     # kind (xlsx, docx, pdf) -> storage key
    notes: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)    # stage -> seconds (GENERATE_STAGES)


def run_generate(session: Session, storage: Storage, case_id: Any, *, amount_tested: Decimal | None = None,
                 generated_at: datetime | None = None, llm_provider: str | None = None,
                 record_llm: bool = False) -> GenerateSummary:
    """Stages 6–8 inline. The caller commits. amount_tested is the analyst's assumption for headroom tests;
    when not given, the case's stored amount tested (Case.amount_tested) is used."""

    from app.core.audit_chain import append_event
    from app.core.hashing import sha256_bytes
    from app.models.case import Case
    from app.models.field_candidate import FieldCandidate
    from app.pipeline.s6_calculate.bank_metrics import params_from_ruleset
    from app.pipeline.s6_calculate.engine import Value
    from app.pipeline.s6_calculate.records import calculate_case
    from app.pipeline.s7_policy.conclusion import conclude
    from app.pipeline.s7_policy.loader import load_rules
    from app.pipeline.s7_policy.records import board_of, evaluate_case
    from app.pipeline.s8_generate import excel_recalc, excel_working, ic_note, narrative
    from app.pipeline.s8_generate.freeze import draft_reasons, freeze, load_frozen
    from app.pipeline.s8_generate.stamping import make_stamp

    case = session.get(Case, case_id)
    if amount_tested is None and case is not None:
        amount_tested = case.amount_tested
    extra = [Value("case.amount_tested", amount_tested)] if amount_tested is not None else []
    timings: dict[str, float] = {}
    with timed(timings, "s6_calculate"):
        calc = calculate_case(session, case_id, extra=extra)
    from app.pipeline.s7_policy import bank_figures

    with timed(timings, "s7_policy"):
        bank_figures.check(session, case_id, calc.results)      # the bank's own figures: non-blocking exceptions
        rules = load_rules(board=board_of(case))
        evaluate_case(session, case_id, calc.results, rules=rules)
    with timed(timings, "s8_freeze"):
        cv = freeze(session, case_id)
        frozen = load_frozen(session, cv)
    docs = list(session.scalars(select(Document).join(CaseDocument, CaseDocument.document_id == Document.id)
                                .where(CaseDocument.case_id == case_id)))
    legal = next((f.value for f in frozen.fields if f.field_name == "issuer.legal_name"
                  and isinstance(f.value, str)), None)
    stamp = make_stamp(case=case, version=cv, draft=draft_reasons(frozen), documents=docs,
                       template_version=case.template_version or ic_note.TEMPLATE_VERSION,
                       generated_at=generated_at or datetime.now(UTC), issuer=legal)
    from app.pipeline.s7_policy.confirmation import is_confirmed

    conclusion = conclude(frozen.tests, policy_confirmed=is_confirmed(session, case_id, rules)).text
    params = params_from_ruleset(rules)
    assumptions = {f"param.{k}": v for k, v in params.items()}
    if amount_tested is not None:
        assumptions["case.amount_tested"] = amount_tested
    expected: dict = {}
    metric_cells: dict = {}
    from app.pipeline.s1_ingest.version_diff import case_diff

    with timed(timings, "s8_excel"):
        changes = case_diff(session, case_id)                   # earlier document versions: read, never used
        reading_notes = dict(session.execute(select(FieldCandidate.id, FieldCandidate.note).where(
            FieldCandidate.case_id == case_id, FieldCandidate.note.is_not(None))).all())
        files = {"xlsx": excel_working.build_workbook(frozen, documents=docs, stamp=stamp, assumptions=assumptions,
                                                      expected=expected, metric_cells=metric_cells,
                                                      version_changes=changes, reading_notes=reading_notes)}
    from app.pipeline.s7_policy.records import evidence_pages

    template = ic_note.load_sections()
    with timed(timings, "s8_narrative"):
        narratives = narrative.write_sections(session, storage, frozen, docs, legal or case.issuer_name,
                                              llm_provider=llm_provider, record=record_llm, as_of=case.appraisal_as_of,
                                              section_names={s["narrative"]: s["name"] for s in template
                                                             if s.get("narrative")})
    with timed(timings, "s8_ic_note"):
        evidence = evidence_pages(session, case_id, {e for s in template for e in s.get("evidence", [])})
        files["docx"], used = ic_note.build_note(frozen, documents=docs, stamp=stamp, conclusion=conclusion,
                                                 sections=template, narratives=narratives, evidence=evidence,
                                                 memo_date=case.appraisal_as_of,
                                                 limit_clauses={n: c for n, _, c in rules.bank_limits},
                                                 assumptions=assumptions)
        ic_note.store_sections(session, frozen, used, docs)
    notes: list[str] = []
    with timed(timings, "s8_excel"):                            # LibreOffice recalculation and reconciliation
        recon = excel_recalc.check(files["xlsx"], expected)
    if recon is None:
        notes.append("LibreOffice not installed: Excel not recalculated or reconciled")
    else:
        mismatch = excel_recalc.record(session, case_id, recon, version_number=cv.version_number,
                                       metric_of_cell=metric_cells)
        if not recon.ok:
            notes.append(f"Export blocked: Excel mismatch in {len(recon.mismatches)} of {recon.checked} formula "
                         f"cells" + (f" (exception {mismatch.record_id})" if mismatch is not None else
                                     " (already open)"))
            append_event(session, actor="system:s8_generate", action="outputs.blocked", record_type="case_version",
                         record_id=cv.id, after_value={"version_number": cv.version_number,
                                                       "mismatches": [str(m) for m in recon.mismatches[:50]]})
            return GenerateSummary(cv.version_number, cv.manifest_hash, stamp.draft, stamp.draft_reasons,
                                   calc.written, {t.rule_id: t.status.value for t in frozen.tests}, conclusion, {},
                                   notes, timings)
        notes.append(f"Excel reconciled: {recon.checked} formula cells match Python")
    with timed(timings, "s8_ic_note"):
        try:
            pdf = ic_note.to_pdf(files["docx"])
            if pdf is None:
                notes.append("LibreOffice not installed: no PDF")
            else:
                files["pdf"] = pdf
        except Exception as e:                      # LibreOffice failing never loses the Word file
            notes.append(f"PDF conversion failed: {type(e).__name__}: {e}")
    for name, n in narratives.items():
        if n.locked is not None:
            notes.append(f"{name}: edited by a reviewer (locked); kept as written" +
                         (f"; stale: {len(n.stale)} value(s) it was written on changed (Stale narrative exception)"
                          if n.stale else ""))
            continue
        notes.append(f"{name}: {len(n.printed)} sentence(s) printed, {len(n.blocked)} blocked by the narrative guard"
                     if n.sentences else f"{name}: AI narrative not available ({n.note})")
    names = {"xlsx": "ipo_working.xlsx", "docx": "ic_note.docx", "pdf": "ic_note.pdf"}
    keys = {}
    with timed(timings, "s8_store"):
        for kind, data in files.items():            # write-once storage: one key per content
            keys[kind] = f"outputs/{case_id}/v{cv.version_number}/{sha256_bytes(data)[:16]}-{names[kind]}"
            storage.put(keys[kind], data)
    append_event(session, actor="system:s8_generate", action="outputs.generated", record_type="case_version",
                 record_id=cv.id, after_value={"version_number": cv.version_number, "manifest_hash": cv.manifest_hash,
                                               "draft": stamp.draft, "files": {k: sha256_bytes(v)
                                                                               for k, v in files.items()},
                                               "notes": notes})
    return GenerateSummary(cv.version_number, cv.manifest_hash, stamp.draft, stamp.draft_reasons, calc.written,
                           {t.rule_id: t.status.value for t in frozen.tests}, conclusion, keys, notes, timings)


def run_case(case_id: str, start_stage: int = 1) -> None:
    """Enqueue stages from start_stage onward."""
    raise NotImplementedError


def downstream_of(change_kind: str) -> int:
    """Map a change kind to the first stage to re-run."""
    raise NotImplementedError
