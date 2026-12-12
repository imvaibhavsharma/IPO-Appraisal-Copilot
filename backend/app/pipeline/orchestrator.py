"""
Runs stages in order and re-runs only downstream stages after a correction.

Done so far, inline:
- run_extraction, stages 2–5: parse (text layer), classify (rules), extract (text fields on every page of every
  document; the anchor letter's rows and totals; method A tables on the offer document's restated and other
  financial information pages, with the basis statements read from the whole document), resolve, availability.
- run_generate, stages 6–8: calculate and store metrics, evaluate and store the policy tests, freeze a Case
  Version, then build the IPO Working (.xlsx) and the IC Note (.docx, and .pdf when LibreOffice is installed) from
  that version only, stamped, DRAFT while open exceptions keep it in Draft; stored under outputs/<case>/v<n>/
  with the content hash in the name (storage is write-once).
Each stage is idempotent (stored once, dedupe keys, unchanged records not rewritten, the same records freeze to
the same version), so re-running is safe. The queue and re-running only downstream stages after a correction
are still to come.

Inputs:   case ID, trigger (new doc / correction / rule change)
Outputs:  jobs enqueued, state updates
Tests:    tests/test_generate.py (run_generate on a small case: both files, stamp, DRAFT, recommendation empty);
          scripts/eval_gold.py runs run_extraction on the Tonbo documents
Design:   docs/design.md §3
Status:   in progress (see docs/file-ownership.md)
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.storage import Storage
from app.models.document import CaseDocument, Document
from app.models.enums import DocumentType
from app.pipeline.s2_parse.tables import extract_tables
from app.pipeline.s2_parse.text_layer import parse_document
from app.pipeline.s3_classify.rules import classify_document
from app.pipeline.s4_extract import anchor, table_reader, text_fields
from app.pipeline.s4_extract.period_basis import find_basis_statements
from app.pipeline.s5_validate.availability import mark_availability
from app.pipeline.s5_validate.resolver import resolve_case

OFFER = {DocumentType.RHP, DocumentType.DRHP, DocumentType.RHP_ADDENDUM}
TABLE_SECTIONS = {                                   # section -> the statements its tables are read for
    "Restated financial information": ("balance_sheet", "profit_and_loss", "cash_flow"),
    "Other financial information": ("other_financial_information",),
}


@dataclass
class ExtractionSummary:
    documents: int = 0
    text_candidates: int = 0
    table_candidates: int = 0
    issues: list[str] = field(default_factory=list)
    fields_written: int = 0
    conflicts: int = 0
    exceptions: int = 0


def run_extraction(session: Session, storage: Storage, case_id: Any) -> ExtractionSummary:
    """Stages 2–5 for every document of the case, inline. The caller commits."""
    out = ExtractionSummary()
    docs = list(session.scalars(select(Document).join(CaseDocument, CaseDocument.document_id == Document.id)
                                .where(CaseDocument.case_id == case_id).order_by(Document.ingested_at)))
    statements, basis_doc = [], None
    for doc in docs:
        if doc.doc_type in (DocumentType.PREVIOUS_NOTE, DocumentType.TEMPLATE):
            continue                                   # format references only: never passed to extractors
        pages = parse_document(session, storage, doc)
        if not pages:
            continue
        out.documents += 1
        classify_document(session, storage, doc)
        text_pages = text_fields.load_pages(session, storage, doc)
        res = text_fields.extract_document(doc.doc_type, text_pages, declared_date=doc.document_date)
        out.text_candidates += len(text_fields.store_candidates(session, case_id, doc, res))
        out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in res.issues]
        if doc.doc_type == DocumentType.ANCHOR_FILING:
            res = anchor.extract_anchor(text_pages)
            out.text_candidates += len(text_fields.store_candidates(
                session, case_id, doc, res, code_version=anchor.CODE_VERSION, action="document.anchor_read"))
            out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in res.issues]
        if doc.doc_type not in OFFER:
            continue
        data = storage.get(doc.storage_path)
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            found = find_basis_statements((i, p.get_text()) for i, p in enumerate(pdf))
        if doc.doc_type == DocumentType.RHP or basis_doc is None:
            statements, basis_doc = found, doc
        for section, only in TABLE_SECTIONS.items():
            table_pages = [p.page_index for p in pages if p.section == section]
            read = table_reader.read_tables(extract_tables(data, table_pages), found, only=only)
            out.table_candidates += len(table_reader.store_candidates(session, case_id, doc, read))
            out.issues += [f"{doc.file_name} p{i.page_index}: {i.field_name}: {i.reason}" for i in read.issues]
    resolved = resolve_case(session, case_id)
    marked = mark_availability(session, case_id, basis_statements=statements,
                               basis_document_id=basis_doc.id if basis_doc else None)
    out.fields_written = len(resolved.written) + len(marked.written)
    out.conflicts = resolved.conflicts
    out.exceptions = len(resolved.exceptions) + len(marked.exceptions)
    return out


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


def run_generate(session: Session, storage: Storage, case_id: Any, *, amount_tested: Decimal | None = None,
                 generated_at: datetime | None = None) -> GenerateSummary:
    """Stages 6–8 inline. The caller commits. amount_tested is the analyst's assumption for headroom tests."""
    import yaml

    from app.core.audit_chain import append_event
    from app.core.hashing import sha256_bytes
    from app.models.case import Case
    from app.pipeline.s6_calculate.bank_metrics import params_from_policy
    from app.pipeline.s6_calculate.engine import Value
    from app.pipeline.s6_calculate.records import calculate_case
    from app.pipeline.s7_policy.conclusion import conclude
    from app.pipeline.s7_policy.loader import load_rules
    from app.pipeline.s7_policy.records import evaluate_case
    from app.pipeline.s8_generate import excel_working, ic_note
    from app.pipeline.s8_generate.freeze import draft_reasons, freeze, load_frozen
    from app.pipeline.s8_generate.stamping import make_stamp

    case = session.get(Case, case_id)
    extra = [Value("case.amount_tested", amount_tested)] if amount_tested is not None else []
    calc = calculate_case(session, case_id, extra=extra)
    rules = load_rules()
    evaluate_case(session, case_id, calc.results, rules=rules)
    cv = freeze(session, case_id)
    frozen = load_frozen(session, cv)
    docs = list(session.scalars(select(Document).join(CaseDocument, CaseDocument.document_id == Document.id)
                                .where(CaseDocument.case_id == case_id)))
    legal = next((f.value for f in frozen.fields if f.field_name == "issuer.legal_name"
                  and isinstance(f.value, str)), None)
    stamp = make_stamp(case=case, version=cv, draft=draft_reasons(frozen), documents=docs,
                       template_version=case.template_version or ic_note.TEMPLATE_VERSION,
                       generated_at=generated_at or datetime.now(UTC), issuer=legal)
    conclusion = conclude(frozen.tests, policy_confirmed=rules.confirmed).text
    params = params_from_policy(yaml.safe_load((Path(__file__).resolve().parents[1] / "catalogue" /
                                                "policy_rules.yaml").read_text(encoding="utf-8")))
    assumptions = {f"param.{k}": v for k, v in params.items()}
    if amount_tested is not None:
        assumptions["case.amount_tested"] = amount_tested
    files = {"xlsx": excel_working.build_workbook(frozen, documents=docs, stamp=stamp, assumptions=assumptions)}
    files["docx"], used = ic_note.build_note(frozen, documents=docs, stamp=stamp, conclusion=conclusion)
    ic_note.store_sections(session, frozen, used, docs)
    notes: list[str] = []
    try:
        pdf = ic_note.to_pdf(files["docx"])
        if pdf is None:
            notes.append("LibreOffice not installed: no PDF")
        else:
            files["pdf"] = pdf
    except Exception as e:                          # LibreOffice failing never loses the Word file
        notes.append(f"PDF conversion failed: {type(e).__name__}: {e}")
    names = {"xlsx": "ipo_working.xlsx", "docx": "ic_note.docx", "pdf": "ic_note.pdf"}
    keys = {}
    for kind, data in files.items():                # write-once storage: one key per content
        keys[kind] = f"outputs/{case_id}/v{cv.version_number}/{sha256_bytes(data)[:16]}-{names[kind]}"
        storage.put(keys[kind], data)
    append_event(session, actor="system:s8_generate", action="outputs.generated", record_type="case_version",
                 record_id=cv.id, after_value={"version_number": cv.version_number, "manifest_hash": cv.manifest_hash,
                                               "draft": stamp.draft, "files": {k: sha256_bytes(v)
                                                                               for k, v in files.items()},
                                               "notes": notes})
    return GenerateSummary(cv.version_number, cv.manifest_hash, stamp.draft, stamp.draft_reasons, calc.written,
                           {t.rule_id: t.status.value for t in frozen.tests}, conclusion, keys, notes)


def run_case(case_id: str, start_stage: int = 1) -> None:
    """Enqueue stages from start_stage onward."""
    raise NotImplementedError


def downstream_of(change_kind: str) -> int:
    """Map a change kind to the first stage to re-run."""
    raise NotImplementedError
