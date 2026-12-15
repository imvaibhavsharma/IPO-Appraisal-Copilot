"""
Maps the issuer's industry, as the RHP words it, to the bank's industry category through an explicit table
(catalogue/industry_map.yaml; simulated until the bank's classification arrives). Never a guess.

- A row's phrase matches the wording as whole words, case-insensitive, singular or plural. Only categories that
  are industry rows of the bank's exposure summary count.
- One category: mapped. Several: ambiguous. None: unmapped. Only a mapped industry gives bank.industry_category
  (stored by exposure.bank_fields, cited to the category's row, with the wording and the table row that matched).
  Ambiguous or unmapped: nothing is picked; one Policy uncertainty exception (High, blocking, clear before final)
  lists the candidates, so R6 stays Manual review until a reviewer sets bank.industry_category. It is raised once
  while open and resolved once the category is known (mapped later, or the reviewer's pick).
- Equivalent (decision 14 Dec 2026): an ambiguous industry whose candidate categories all have no existing
  holding and no counting pending commitment gives R6 the same inputs whichever is meant, so it is resolved
  automatically (exposure.bank_fields gives the zero inputs cited to every candidate row, with the note); no
  exception is raised, an open one is resolved with that note, and the outcome is audited. Otherwise Manual review.

Inputs:   the resolved issuer.industry wording, the table, the exposure summary's industry row names
Outputs:  Mapping (status, category, matches, reason); record_outcome raises or resolves the exception
Tests:    tests/test_industry_map.py
Design:   docs/design.md §14.1 (industry mapping), §16.3
Status:   done (see docs/file-ownership.md)
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.models.base import utcnow
from app.models.enums import ExceptionStatus, ExceptionType, Severity
from app.models.exception import ExceptionRecord

ACTOR = "system:s4_extract"
TABLE = Path(__file__).resolve().parents[2] / "catalogue" / "industry_map.yaml"
MAPPED, AMBIGUOUS, UNMAPPED = "mapped", "ambiguous", "unmapped"
EQUIVALENT = "equivalent"                       # ambiguous, but every candidate gives R6 the same inputs
PREFIX = "Industry mapping"


@dataclass(frozen=True)
class MapRow:
    phrase: str
    category: str
    row: int                                    # 1-based position in the table


@dataclass(frozen=True)
class IndustryMap:
    version: str
    simulated: bool
    rows: tuple[MapRow, ...]


@dataclass
class Mapping:
    wording: str
    status: str
    category: str | None = None
    matches: list[MapRow] = field(default_factory=list)
    reason: str = ""
    version: str = ""


def load_map(path: Path = TABLE) -> IndustryMap:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    rows = tuple(MapRow(str(r["phrase"]), str(r["category"]), i) for i, r in enumerate(data["rows"], start=1))
    if not rows or any(not r.phrase.strip() or not r.category.strip() for r in rows):
        raise ValueError(f"{path.name}: every row needs a phrase and a category")
    return IndustryMap(str(data["version"]), bool(data.get("simulated")), rows)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().casefold()


def map_industry(wording: str, table: IndustryMap, categories: Iterable[str]) -> Mapping:
    """The bank's category for the wording, or why there is none. categories: the exposure summary's industry rows."""
    known = {_norm(c): c for c in categories}
    text = _norm(wording)
    hits = [r for r in table.rows
            if re.search(rf"(?<![\w-]){re.escape(_norm(r.phrase))}s?(?![\w-])", text)]
    usable = [r for r in hits if _norm(r.category) in known]
    dropped = sorted({r.category for r in hits} - {r.category for r in usable})
    cats = list(dict.fromkeys(known[_norm(r.category)] for r in usable))
    shown = "; ".join(f"row {r.row} '{r.phrase}' -> {r.category}" for r in usable)
    out = Mapping(wording, UNMAPPED, matches=usable, version=table.version)
    if len(cats) == 1:
        out.status, out.category = MAPPED, cats[0]
        out.reason = f"'{wording}' maps to {cats[0]} ({shown}; industry map {table.version})"
    elif len(cats) > 1:
        out.status = AMBIGUOUS
        out.reason = (f"'{wording}' is ambiguous: it maps to {' and '.join(cats)} ({shown}; industry map "
                      f"{table.version}); nothing is picked and R6 stays Manual review until a reviewer sets the "
                      f"bank's industry category")
    else:
        extra = (f" ({', '.join(dropped)}: not an industry row of the bank's exposure summary)" if dropped else "")
        out.reason = (f"'{wording}' maps to no industry category of the bank{extra}; R6 stays Manual review until "
                      f"a reviewer sets the bank's industry category")
    return out


def _open(session: Session, case_id: Any) -> list[ExceptionRecord]:
    latest = (select(ExceptionRecord.record_id, func.max(ExceptionRecord.version).label("v"))
              .where(ExceptionRecord.case_id == case_id, ExceptionRecord.type == ExceptionType.POLICY_UNCERTAINTY)
              .group_by(ExceptionRecord.record_id).subquery())
    return [e for e in session.scalars(select(ExceptionRecord).join(
        latest, (ExceptionRecord.record_id == latest.c.record_id) & (ExceptionRecord.version == latest.c.v)))
        if e.status == ExceptionStatus.OPEN and e.description.startswith(PREFIX)]


def record_outcome(session: Session, case_id: Any, mapping: Mapping | None, *, industry_record: Any,
                   category: str | None = None) -> None:
    """Raise one Policy uncertainty exception for an ambiguous or unmapped industry; resolve open ones once the
    category is known (category: the reviewer's pick or the mapped category)."""
    known = category or (mapping.category if mapping is not None and mapping.status == MAPPED else None)
    equivalent = known is None and mapping is not None and mapping.status == EQUIVALENT
    desc = None if known or equivalent or mapping is None else f"{PREFIX} {mapping.status}: {mapping.reason}"[:4000]
    for e in _open(session, case_id):
        if desc is not None and e.description == desc:
            return                                       # raised once while open
        if known is None and desc is None and not equivalent:
            continue
        why = (f"the bank's industry category is {known}" if known else mapping.reason if equivalent
               else "superseded: the industry or the table changed")
        closed = ExceptionRecord(
            record_id=e.record_id, version=e.version + 1, case_id=case_id, type=e.type, severity=e.severity,
            blocking=e.blocking, clear_before_final=e.clear_before_final, linked_records=e.linked_records,
            description=e.description, status=ExceptionStatus.RESOLVED,
            resolution={"action": "category known" if known else "equivalent" if equivalent else "superseded",
                        "category": known},
            rationale=why, resolved_by=ACTOR, resolved_at=utcnow(), created_by=ACTOR)
        session.add(closed)
        session.flush()
        append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=e.record_id,
                     action="exception.resolved", before_value={"status": e.status.value},
                     after_value={"status": closed.status.value, "rationale": closed.rationale})
    if equivalent:
        append_event(session, actor=ACTOR, case_id=case_id, record_type="field",
                     record_id=str(industry_record.record_id) if industry_record is not None else None,
                     action="industry.equivalent", after_value={"reason": mapping.reason,
                                                                "candidates": [r.category for r in mapping.matches]})
    if desc is None:
        return
    links = ([{"record_type": "field", "record_id": str(industry_record.record_id),
               "version": industry_record.version}] if industry_record is not None else [])
    exc = ExceptionRecord(case_id=case_id, type=ExceptionType.POLICY_UNCERTAINTY, severity=Severity.HIGH,
                          blocking=True, clear_before_final=True, description=desc, linked_records=links,
                          created_by=ACTOR)
    session.add(exc)
    session.flush()
    append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=exc.record_id,
                 action="exception.raised", after_value={"type": exc.type.value, "status": mapping.status,
                                                         "candidates": [r.category for r in mapping.matches]})
