"""
Database rows -> the JSON shapes of docs/api-contract.md. Routers stay thin: they query, call the pipeline, and
hand rows to these functions. Nothing here computes a business value; numbers are passed through as exact
decimal strings, and `display_value` comes from the same formatter the IC Note uses, so screens, the IPO
Working and the IC Note agree.

Conventions (contract §1): snake_case keys; decimals as strings, never floats; dates YYYY-MM-DD; datetimes ISO
8601 UTC with a Z; enums in the design's wording; lists as {items, next_cursor}.

`CaseContext` loads what many rows of one case share (documents, page sizes, catalogue entries, candidate
groups, open exceptions) once per request, so serialising a list costs a few queries, not one per row.

Inputs:   SQLAlchemy rows
Outputs:  dicts matching the contract (Citation, Period, Document, Page, User, ExtractedField, FieldCandidate,
          AuditEvent) and `paginate`
Tests:    tests/test_api_foundations.py (shapes match frontend/src/mocks key for key)
Design:   docs/api-contract.md §1–3, docs/design.md §5
Status:   in progress (see docs/file-ownership.md)
"""

import base64
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import cached_property
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit_event import AuditEvent
from app.models.document import CaseDocument, Document
from app.models.enums import ExceptionStatus
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.field_candidate import FieldCandidate
from app.models.page import Page
from app.models.snapshot import Snapshot
from app.models.user import User
from app.pipeline.s5_validate.resolver import Hierarchy, HierarchyError, is_critical, load_hierarchy
from app.pipeline.s8_generate.ic_note import display

CATALOGUE = Path(__file__).resolve().parents[1] / "catalogue"

# Labels shown to users. Same wording as backend/scripts/make_frontend_mocks.py, so the screens do not change when
# they switch from mocks to the API. A field not listed gets its key turned into words.
# TODO: move into catalogue/fields.yaml (`label:`) so the mocks script and the API read one list (ask Vaibhav).
LABELS = {
    "issuer.legal_name": "Legal name", "issuer.cin": "CIN", "issuer.industry": "Industry (bank classification)",
    "issuer.credit_rating": "Credit rating", "issue.type": "Issue type", "issue.fresh_issue_amount": "Fresh issue amount",
    "issue.ofs_shares": "Offer for sale shares", "issue.face_value": "Face value",
    "issue.price_band_lower": "Price band (lower)", "issue.price_band_upper": "Price band (upper)",
    "issue.lot_size": "Lot size", "issue.anchor_date": "Anchor bidding date", "issue.bid_open": "Bid/offer opens",
    "issue.bid_close": "Bid/offer closes", "issue.brlms": "Book running lead managers", "issue.registrar": "Registrar",
    "issue.listing_exchanges": "Listing exchanges", "shareholding.pre_issue_shares": "Pre-issue shares",
    "shareholding.promoter_post_shares": "Promoter and promoter group shares (post-issue)",
    "financial.revenue_from_operations": "Revenue from operations", "financial.pat": "Restated profit after tax",
    "financial.diluted_eps": "Diluted EPS", "anchor.total_amount": "Anchor amount",
    "financial.revenue_growth_issuer_reported": "Revenue growth (issuer-reported)",
}
# Catalogue group -> the group names of design §6.
GROUPS = {"issuer": "Issuer", "issue": "Issue", "shareholding": "Shareholding", "financial": "Financial",
          "valuation": "Valuation", "market": "Market", "risk": "Risk", "objects": "Objects", "anchor": "Anchor",
          "bank": "Bank internal"}
# Catalogue type -> contract value_kind (used when a field has no value, so the UI still knows what it would be).
VALUE_KINDS = {"text": "text", "date": "date", "rating": "list", "list": "list"}
# Model ValueKind -> contract value_kind.
_MODEL_KINDS = {"decimal": "decimal", "text": "text", "date": "date", "json": "list"}


# --- scalars ---------------------------------------------------------------------------------------------------
def iso(dt: datetime | None) -> str | None:
    """UTC, ISO 8601, with a Z (2026-10-14T03:30:00Z)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def idstr(v: Any) -> str | None:
    return None if v is None else str(v)


def dec(v: Decimal | None) -> str | None:
    """An exact decimal as a plain string; never exponent notation, never a float."""
    return None if v is None else format(v, "f")


def jsonable(v: Any) -> Any:
    """Any stored value as JSON: Decimals become strings, dates ISO, UUIDs strings, recursively."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, Decimal):
        return dec(v)
    if isinstance(v, datetime):
        return iso(v)
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    return str(v)


def display_value(value: Any, unit: str | None) -> str | None:
    """Formatted for people (bank rounding, Indian grouping); null when there is no value."""
    return None if value is None else display(value, unit)


def label(field_name: str) -> str:
    return LABELS.get(field_name) or field_name.split(".", 1)[-1].replace("_", " ").capitalize()


def period(rec: Any) -> dict | None:
    """Period from a row with PeriodMixin columns; null when the value has no period."""
    if rec.period_end is None and rec.period_label is None:
        return None
    return {"type": rec.period_type.value if rec.period_type else None,
            "start": rec.period_start.isoformat() if rec.period_start else None,
            "end": rec.period_end.isoformat() if rec.period_end else None,
            "months": rec.period_months, "label": rec.period_label}


# --- pagination ------------------------------------------------------------------------------------------------
def encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(str(offset).encode()).decode()


def decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        return max(0, int(base64.urlsafe_b64decode(cursor.encode()).decode()))
    except (ValueError, UnicodeDecodeError):
        from app.api.errors import bad_request
        raise bad_request("Malformed cursor") from None


def paginate(items: Sequence[Any], cursor: str | None, limit: int) -> tuple[list[Any], str | None]:
    """Offset pagination over an already ordered list: (page, next_cursor)."""
    start = decode_cursor(cursor)
    page = list(items[start:start + limit])
    nxt = start + limit
    return page, (encode_cursor(nxt) if nxt < len(items) else None)


# --- catalogue -------------------------------------------------------------------------------------------------
class Catalogue:
    """catalogue/fields.yaml, read once per process."""

    _instance: "Catalogue | None" = None

    def __init__(self, path: Path = CATALOGUE / "fields.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.fields: dict[str, dict] = {f["key"]: f for f in data["fields"]}
        self.critical = {k: bool(f.get("critical", True)) for k, f in self.fields.items()}

    @classmethod
    def get(cls) -> "Catalogue":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def entry(self, field_name: str) -> dict:
        """The field's entry, or its parent's for per-segment keys (financial.segment_revenue.x)."""
        if field_name in self.fields:
            return self.fields[field_name]
        parent = next((k for k in self.fields if field_name.startswith(k + ".")), None)
        return self.fields[parent] if parent else {}

    def group(self, field_name: str) -> str:
        g = self.entry(field_name).get("group") or field_name.split(".", 1)[0]
        return GROUPS.get(g, g.replace("_", " ").capitalize())

    def is_critical(self, field_name: str) -> bool:
        return is_critical(field_name, self.critical)

    def value_kind(self, field_name: str) -> str:
        t = str(self.entry(field_name).get("type", ""))
        return "text" if t.startswith("enum") else VALUE_KINDS.get(t, "decimal")


# --- per-case context ------------------------------------------------------------------------------------------
def _cand_key(fc: Any) -> tuple:
    """How the resolver groups candidates into one field record (resolver._group_key)."""
    return fc.field_name, fc.reporting_basis, fc.period_label, fc.period_end


class CaseContext:
    """What many rows of one case share, loaded lazily and at most once per request."""

    def __init__(self, db: Session, case_id: Any):
        self.db, self.case_id = db, case_id
        self.catalogue = Catalogue.get()

    @cached_property
    def documents(self) -> dict[Any, Document]:
        docs = self.db.scalars(select(Document).join(CaseDocument, CaseDocument.document_id == Document.id)
                               .where(CaseDocument.case_id == self.case_id))
        return {d.id: d for d in docs}

    def document(self, document_id: Any) -> Document | None:
        if document_id is None:
            return None
        if document_id not in self.documents:          # cited but not linked to this case: still cite it
            d = self.db.get(Document, document_id)
            if d is not None:
                self.documents[d.id] = d
        return self.documents.get(document_id)

    @cached_property
    def _page_sizes(self) -> dict[tuple[Any, int], tuple[Any, Any]]:
        if not self.documents:
            return {}
        rows = self.db.execute(select(Page.document_id, Page.page_index, Page.width, Page.height)
                               .where(Page.document_id.in_(list(self.documents))))
        return {(d, i): (w, h) for d, i, w, h in rows}

    def page_size(self, document_id: Any, page_index: int | None) -> tuple[Any, Any]:
        if page_index is None:
            return None, None
        return self._page_sizes.get((document_id, page_index), (None, None))

    @cached_property
    def candidates(self) -> dict[tuple, list[FieldCandidate]]:
        groups: dict[tuple, list[FieldCandidate]] = defaultdict(list)
        for fc in self.db.scalars(select(FieldCandidate).where(FieldCandidate.case_id == self.case_id)
                                  .order_by(FieldCandidate.created_at)):
            groups[_cand_key(fc)].append(fc)
        return groups

    def candidates_of(self, rec: ExtractedField) -> list[FieldCandidate]:
        return self.candidates.get(_cand_key(rec), [])

    @cached_property
    def open_exceptions_by_record(self) -> dict[str, list[str]]:
        """record_id of a linked record -> IDs of the open exceptions linked to it (latest exception versions)."""
        out: dict[str, list[str]] = defaultdict(list)
        for exc in latest_versions(self.db, ExceptionRecord, self.case_id):
            if exc.status != ExceptionStatus.OPEN:
                continue
            for link in exc.linked_records or ():
                rid = link.get("record_id") if isinstance(link, dict) else None
                if rid:
                    out[str(rid)].append(str(exc.record_id))
        return out

    @cached_property
    def hierarchy(self) -> Hierarchy:
        return load_hierarchy()

    def source_rank(self, field_name: str, document_id: Any) -> int | None:
        d = self.document(document_id)
        if d is None:
            return None
        try:
            return self.hierarchy.rank(field_name, d.doc_type.value)
        except HierarchyError:
            return None


def latest_versions(db: Session, model: Any, case_id: Any) -> list[Any]:
    """The latest version of every versioned record of `model` in the case."""
    latest = (select(model.record_id, func.max(model.version).label("v"))
              .where(model.case_id == case_id).group_by(model.record_id).subquery())
    return list(db.scalars(select(model).join(
        latest, (model.record_id == latest.c.record_id) & (model.version == latest.c.v))))


# --- shared objects --------------------------------------------------------------------------------------------
def citation(rec: Any, ctx: CaseContext) -> dict | None:
    """Citation from a row with SourceRefMixin columns; null when the value has no source."""
    doc = ctx.document(rec.source_document_id)
    if doc is None:
        return None
    w, h = ctx.page_size(doc.id, rec.page_index)
    return {"document_id": str(doc.id), "file_name": doc.file_name, "doc_type": doc.doc_type.value,
            "page_index": rec.page_index, "page_label": rec.page_label, "section": rec.section,
            "bbox": _bbox(rec.bbox), "page_width": w, "page_height": h}


def _bbox(b: Any) -> list[float] | None:
    """Page coordinates in PDF points: JSON numbers (the one place numbers are not strings; they are not money)."""
    return None if not b else [float(x) for x in b]


def user(u: User) -> dict:
    return {"user_id": str(u.id), "name": u.name, "role": u.role.value, "clearance": u.clearance.value}


def document(doc: Document, *, snapshot: Snapshot | None = None, ocr_page_indexes: list[int] | None = None) -> dict:
    return {"document_id": str(doc.id), "file_name": doc.file_name, "doc_type": doc.doc_type.value,
            "version_or_date": doc.version_label or (doc.document_date.isoformat() if doc.document_date else None),
            "replaces": idstr(doc.replaces_id), "scope": doc.scope.value.capitalize(),
            "source_owner": doc.source_owner, "confidentiality": doc.confidentiality.value,
            "checksum": doc.checksum, "ingested_at": iso(doc.ingested_at), "page_count": doc.page_count,
            "ocr_page_indexes": ocr_page_indexes or [], "simulated": doc.simulated,
            "snapshot": None if snapshot is None else {
                "source_name": snapshot.source_name, "url": snapshot.url, "data_as_of": iso(snapshot.data_as_of),
                "retrieved_at": iso(snapshot.retrieved_at), "captured_by": snapshot.captured_by,
                "stale": snapshot.stale, "post_decision": snapshot.post_decision}}


def page(p: Page) -> dict:
    return {"document_id": str(p.document_id), "page_index": p.page_index, "page_label": p.printed_label,
            "width": p.width, "height": p.height, "section": p.section, "has_text_layer": p.has_text_layer,
            "ocr_engine": p.ocr_engine, "language": p.language, "rotation": p.rotation}


# --- fields and candidates -------------------------------------------------------------------------------------
def _value(v: Any) -> Any:
    """A field value as the contract wants it: string for decimals, text and dates; a list for lists."""
    return jsonable(v)


def extracted_field(rec: ExtractedField, ctx: CaseContext) -> dict:
    cat = ctx.catalogue
    value = rec.value
    return {
        "record_id": str(rec.record_id), "version": rec.version, "field_name": rec.field_name,
        "label": label(rec.field_name), "group": cat.group(rec.field_name),
        "critical": cat.is_critical(rec.field_name),
        "value": _value(value),
        "value_kind": _MODEL_KINDS[rec.value_kind.value] if rec.value_kind else cat.value_kind(rec.field_name),
        "display_value": display_value(value, rec.unit),
        "unit": rec.unit, "unit_as_printed": rec.unit_as_printed, "period": period(rec),
        "reporting_basis": rec.reporting_basis.value, "availability": rec.availability.value,
        "validation_status": rec.validation_status.value,
        "confidence": rec.confidence.value if rec.confidence else None,
        "source": citation(rec, ctx), "chosen_candidate_id": idstr(rec.chosen_candidate_id),
        "validation_basis": rec.validation_basis.value if rec.validation_basis else None,
        "suggested_candidate_id": idstr(rec.suggested_candidate_id),
        "left_out": jsonable(rec.left_out) if rec.left_out else None,
        "candidate_count": len(ctx.candidates_of(rec)),
        "open_exception_ids": ctx.open_exceptions_by_record.get(str(rec.record_id), []),
        "note": rec.note, "simulated": _simulated(rec, ctx),
        "created_at": iso(rec.created_at), "created_by": rec.created_by,
    }


def _simulated(rec: Any, ctx: CaseContext) -> bool:
    doc = ctx.document(getattr(rec, "source_document_id", None))
    return bool(doc and doc.simulated)


def field_candidate(fc: FieldCandidate, rec: ExtractedField | None, ctx: CaseContext) -> dict:
    left_out = {str(x.get("candidate_id")): x.get("reason") for x in (rec.left_out or ())} if rec else {}
    unit = rec.unit if rec else fc.base_unit
    return {
        "candidate_id": str(fc.id), "field_name": fc.field_name, "reporting_basis": fc.reporting_basis.value,
        "value": _value(fc.value), "display_value": display_value(fc.value, unit or fc.base_unit),
        "raw_text": fc.raw_text, "unit_as_printed": fc.unit_as_printed, "period": period(fc),
        "source": citation(fc, ctx), "method": fc.method.value, "model_id": fc.model_id,
        "prompt_version": fc.prompt_version, "source_rank": ctx.source_rank(fc.field_name, fc.source_document_id),
        "chosen": bool(rec and rec.chosen_candidate_id == fc.id),
        "suggested": bool(rec and rec.suggested_candidate_id == fc.id),
        "left_out_reason": left_out.get(str(fc.id)), "created_at": iso(fc.created_at),
    }


# --- audit -----------------------------------------------------------------------------------------------------
def actor_display(actor: str, users: dict[str, User]) -> tuple[str, str]:
    """("Demo Analyst", "user") for "user:<uuid>", ("system:s5_validate", "system") for a component."""
    if actor.startswith("user:"):
        u = users.get(actor.removeprefix("user:"))
        return (u.name if u else actor), "user"
    return actor, "system"


def audit_event(e: AuditEvent, ctx: CaseContext, users: dict[str, User]) -> dict:
    name, kind = actor_display(e.actor, users)
    doc = ctx.document(e.source_document_id)
    ref = e.page_ref or {}
    source = None if doc is None else {"document_id": str(doc.id), "file_name": doc.file_name,
                                       "page_index": ref.get("page_index"), "page_label": ref.get("page_label"),
                                       "section": ref.get("section")}
    return {"seq": e.seq, "event_id": str(e.event_id), "timestamp": iso(e.timestamp), "actor": name,
            "actor_type": kind, "action": e.action, "record_type": e.record_type, "record_id": idstr(e.record_id),
            "version": e.version, "before": e.before_value, "after": e.after_value, "reason": e.reason,
            "source": source, "model_id": e.model_id, "prompt_version": e.prompt_version,
            "code_version": e.code_version, "prev_hash": e.prev_hash, "hash": e.hash}


def users_by_id(db: Session) -> dict[str, User]:
    return {str(u.id): u for u in db.scalars(select(User))}
