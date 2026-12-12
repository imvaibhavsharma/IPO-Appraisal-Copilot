"""
Runs stages in order and re-runs only downstream stages after a correction.

Done so far: stages 2–5 for a case's documents, inline (run_extraction): parse (text layer), classify (rules),
extract (text fields on every page of every document; method A tables on the offer document's restated
financial information pages, with the basis statements read from the whole document), resolve, availability.
Each stage is idempotent (stored once per document, dedupe keys), so re-running is safe. Stages 6–8, the queue,
and re-running only downstream stages after a correction come with the generate stage.

Inputs:   case ID, trigger (new doc / correction / rule change)
Outputs:  jobs enqueued, state updates
Tests:    tests/test_orchestrator.py (to come with the generate stage): correction re-runs validate→generate only;
          scripts/eval_gold.py runs run_extraction on the Tonbo documents
Design:   docs/design.md §3
Status:   in progress (see docs/file-ownership.md)
"""

from dataclasses import dataclass, field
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


def run_case(case_id: str, start_stage: int = 1) -> None:
    """Enqueue stages from start_stage onward."""
    raise NotImplementedError


def downstream_of(change_kind: str) -> int:
    """Map a change kind to the first stage to re-run."""
    raise NotImplementedError
