"""
Writes the AI narrative sections (Strengths, Key risks) of the IC Note from one frozen version, through the LLM
adapter and the narrative guard (design §4.9).

- Verified values: placeholders P1..Pn for the frozen version's values that come only from Public documents: a
  field record from a Public document (slice fields of the issue and the financials, primary basis), and a
  metric whose inputs all trace back to such records (no assumption such as the amount tested, nothing from the
  bank's Confidential exposure or policy files). Each shows its label, basis, period and the display value code
  formats. Only the documents the model may see are used (llm/router.allowed_levels: Public only for Groq; every
  level for a model inside the bank, decision 0004), never the bank's own files (exposure summary, investment
  policy), templates or previous notes; the request carries the most restricted level among them, so the router
  refuses it for a provider that may not see it.
- Passages (data, never instructions): Key risks get the first sentence of each numbered risk factor in the
  RHP's Risk factors section; Strengths get the text under "Our strengths" in Our business, up to "Our
  strategies", at most three pages. Only when no page prints "Our strengths": the heading "STRENGTHS" (or "KEY" /
  "COMPETITIVE STRENGTHS") in capitals, up to "BUSINESS STRATEGY" or "OUR STRATEGIES". Each passage carries its
  PDF page index and printed page.
- The LLM (llm/adapter.call_llm; mock by default, fixtures in tests/fixtures/llm/) answers sentences with
  placeholders and cited pages; narrative_guard checks each one. The request lists the case's own periods and
  dates (known_dates: full fiscal years and stubs of its period records, issue dates, appraisal as-of in IST):
  the only dates and period phrases the guard lets through. Blocked sentences are never printed: one
  Narrative guard exception per section lists them (High, blocking, clear before final), raised once per blocked
  text: a reviewer's resolution of that text holds on later runs.
- No answer (no fixture, provider refused, error, LLM_PROVIDER=none): the section says the narrative is not
  available and why; the reviewer writes it.
- A section a reviewer has edited (IcNoteSection.locked) is never regenerated or refreshed: it is printed as
  written. Its facts name the record versions it was written on (ic_note.store_sections stores the placeholders
  each printed sentence used). When any of those values has changed in the frozen version, or is no longer in
  it, one Stale narrative exception (High, blocking, clear before final) links the changed records and the
  section; it is raised once while open, and resolved when the reviewer re-confirms the text on the current
  values (a locked version whose facts match).
- Every call is audited (llm.called: provider, model, prompt, tokens, cost, cached).

Inputs:   Frozen version, its documents and pages, storage (cache)
Outputs:  SectionNarrative per AI narrative section; Narrative guard exceptions; audit events
Tests:    tests/test_narrative_guard.py (guard), tests/test_generate.py (fixture replay through run_generate)
Design:   docs/design.md §4.9, §10.3
Status:   done (see docs/file-ownership.md)
"""

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta, timezone, UTC
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit_chain import append_event
from app.core.storage import Storage
from app.models.base import utcnow
from app.llm.adapter import LLMError, LLMRequest, call_llm
from app.llm.cache import StorageCache
from app.models.enums import (Availability, DocumentType, ExceptionStatus, ExceptionType,
                              PeriodType, Severity)
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.calculated_metric import CalculatedMetric
from app.models.ic_note_section import IcNoteSection
from app.models.page import Page
from app.pipeline.s4_extract.text_fields import load_pages, reading_text
from app.pipeline.s5_validate.availability import primary_basis
from app.pipeline.s8_generate.freeze import Frozen
from app.pipeline.s8_generate.narrative_guard import GuardedSentence, KnownDates, Placeholder, guard
from app.schemas.llm_io import NARRATIVE_SECTION

ACTOR = "system:s8_generate"
PROMPT = ("narrative_section", "v2")
PUBLIC = frozenset({"Public"})
NOT_ISSUER = frozenset({DocumentType.EXPOSURE_SUMMARY, DocumentType.INVESTMENT_POLICY, DocumentType.TEMPLATE,
                        DocumentType.PREVIOUS_NOTE})    # the bank's own files and format references: never sent
LEVEL_ORDER = ("Public", "Internal", "Confidential")


def usable(documents: Iterable[Any], levels: Iterable[str] = PUBLIC) -> list[Any]:
    """The issuer documents a model that may see these confidentiality levels may be given."""
    levels = set(levels)
    return [d for d in documents if d.confidentiality.value in levels and d.doc_type not in NOT_ISSUER]


def most_restricted(documents: Iterable[Any]) -> str:
    seen = {d.confidentiality.value for d in documents}
    return next((lvl for lvl in reversed(LEVEL_ORDER) if lvl in seen), "Public")
SECTIONS = ("Strengths", "Key risks")
MAX_RISKS = 15
MAX_PAGE_CHARS = 2500
_FIELDS = Path(__file__).resolve().parents[2] / "catalogue" / "fields.yaml"
_CALCULATIONS = _FIELDS.with_name("calculations.yaml")
_ISSUER_FIELDS = ("issue", "issuer", "shareholding", "financial", "anchor")        # never the bank's own figures
SCHEMA = NARRATIVE_SECTION                                    # app/schemas/llm_io.py
_RISK = re.compile(r"(?:^|\s)(\d{1,2})\.\s+([A-Z][^.]{20,400}?\.)(?=\s|$)")


@dataclass(frozen=True)
class Changed:
    """A value a locked section was written on that is different, or gone, in the frozen version."""
    record_type: str                            # field | metric
    record_id: str
    old_version: int
    new_version: int | None                     # None: no longer in this version
    label: str
    old: str
    new: str


@dataclass
class SectionNarrative:
    section: str
    sentences: list[GuardedSentence] = field(default_factory=list)
    note: str | None = None                     # why there is no narrative, when there is none
    placeholders: dict[str, Placeholder] = field(default_factory=dict)
    page_labels: dict[int, str] = field(default_factory=dict)
    log: dict[str, Any] | None = None
    locked: IcNoteSection | None = None         # the reviewer's version, printed as written
    stale: list[Changed] = field(default_factory=list)

    @property
    def printed(self) -> list[GuardedSentence]:
        return [s for s in self.sentences if s.ok]

    @property
    def blocked(self) -> list[GuardedSentence]:
        return [s for s in self.sentences if not s.ok]


# --- verified values ----------------------------------------------------------------------------------------
def _slice_fields() -> set[str]:
    data = yaml.safe_load(_FIELDS.read_text(encoding="utf-8"))
    return {f["key"] for f in data["fields"] if f.get("slice") and f["key"].split(".")[0] in _ISSUER_FIELDS
            and not f.get("reported_only")}


def _policy_metrics() -> set[str]:
    """Calculations that apply the bank's policy or its limits (holding limit, stop loss, statutory cap): its own
    figures, even where every input is a public fact of the issue."""
    data = yaml.safe_load(_CALCULATIONS.read_text(encoding="utf-8"))
    return {m["key"] for m in data["metrics"] if m.get("params") or m.get("bank_params")
            or m["key"].startswith("statutory_cap")}


def placeholders(frozen: Frozen, documents: Iterable[Any], levels: Iterable[str] = PUBLIC) -> dict[str, Placeholder]:
    """Verified values from the issuer documents a model may see (Public by default), numbered in a stable order."""
    from app.pipeline.s8_generate.excel_working import label
    from app.pipeline.s8_generate.ic_note import display

    public = {d.id for d in usable(documents, levels)}
    basis = primary_basis(frozen.fields)
    wanted = _slice_fields()
    fields = {str(f.record_id): f for f in frozen.fields}
    metrics = {str(m.record_id): m for m in frozen.metrics}
    policy = _policy_metrics()
    memo: dict[str, bool] = {}

    def field_public(f: Any) -> bool:
        return f.source_document_id in public and f.availability == Availability.AVAILABLE

    def input_public(f: Any) -> bool:
        """A calculation's input: also a fact of the issue that a rule has set Not applicable (the fresh issue of a pure
        offer for sale), which has no document to be confidential."""
        return field_public(f) or (f.availability == Availability.NOT_APPLICABLE
                                   and f.field_name.split(".")[0] in _ISSUER_FIELDS)

    def metric_public(rid: str, seen: frozenset = frozenset()) -> bool:
        if rid in memo:
            return memo[rid]
        m = metrics.get(rid)
        ok = m is not None and rid not in seen and bool(m.inputs) and m.metric not in policy
        for i in (m.inputs or []) if ok else []:
            src = str(i.get("record_id"))
            if i.get("kind") == "field":
                ok = ok and src in fields and input_public(fields[src])
            elif i.get("kind") == "metric":
                ok = ok and metric_public(src, seen | {rid})
            else:
                ok = False                                  # an assumption (amount tested): never sent
        memo[rid] = ok
        return ok

    def where(basis_value: Any, period: str | None) -> str:
        parts = [b for b in (None if basis_value.value == "Not applicable" else basis_value.value, period) if b]
        return f" ({', '.join(parts)})" if parts else ""

    entries: list[tuple[tuple, str, str, dict]] = []
    for f in frozen.fields:
        if f.field_name in wanted and field_public(f) and f.reporting_basis.value in (basis.value, "Not applicable") \
                and isinstance(f.value, Decimal | str) and f.value != "":
            name = label(f.field_name) if not f.field_name.startswith("anchor.") else \
                f"Anchor {label(f.field_name).lower()}"
            entries.append(((0, f.field_name, f.period_end or "", f.period_label or ""),
                            f"{name}{where(f.reporting_basis, f.period_label)}",
                            display(f.value, f.unit), {"record_type": "field", "record_id": str(f.record_id),
                                                        "version": f.version}))
    for m in frozen.metrics:
        if m.result is None or m.reporting_basis.value not in (basis.value, "Not applicable") \
                or not metric_public(str(m.record_id)):
            continue
        band = "" if m.price_basis.value == "None" else f", {m.price_basis.value.lower()}"
        entries.append(((1, m.metric, m.period_end or "", m.period_label or "", m.price_basis.value),
                        f"{label(m.metric)}{where(m.reporting_basis, m.period_label)}{band}",
                        display(m.result, m.unit), {"record_type": "metric", "record_id": str(m.record_id),
                                                     "version": m.version}))
    entries.sort(key=lambda e: tuple(str(x) for x in e[0]))
    return {f"P{i}": Placeholder(f"P{i}", lab, disp, ref) for i, (_, lab, disp, ref) in enumerate(entries, start=1)}


# --- passages -----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Passage:
    page_index: int
    page_label: str | None
    section: str
    text: str

    def block(self) -> str:
        printed = f", printed page {self.page_label}" if self.page_label else ""
        return f"[RHP, PDF page {self.page_index}{printed}, {self.section}]\n{self.text}"


# Strengths heading and the heading that ends it: "OUR STRENGTHS" ... "OUR STRATEGIES" first; only if no page prints
# that, a capitals "STRENGTHS" heading ... "BUSINESS STRATEGY" (APPL Containers RHP). Case-sensitive: running text
# ("our strengths include") is never a heading.
_STRENGTHS_HEADS = (
    (re.compile(r"\bOUR\s+(?:KEY\s+)?STRENGTHS\b"), re.compile(r"\bOUR\s+(?:BUSINESS\s+)?STRATEG(?:Y|IES)\b")),
    (re.compile(r"\b(?:KEY\s+|COMPETITIVE\s+)?STRENGTHS\b"),
     re.compile(r"\b(?:OUR\s+(?:BUSINESS\s+)?|BUSINESS\s+|KEY\s+)STRATEG(?:Y|IES)\b")),
)


def passages(session: Session, storage: Storage, documents: Iterable[Any], section: str,
             levels: Iterable[str] = PUBLIC) -> list[Passage]:
    rhp = next((d for d in usable(documents, levels) if d.doc_type == DocumentType.RHP), None)
    if rhp is None:
        return []
    labels = {p.page_index: p.printed_label for p in session.scalars(select(Page).where(Page.document_id == rhp.id))}
    pages = load_pages(session, storage, rhp)
    out: list[Passage] = []
    if section == "Key risks":
        n = 0
        for p in (p for p in pages if p.section == "Risk factors"):
            heads = [f"{num}. {h}" for num, h in _RISK.findall(reading_text(p.words).text)]
            heads = heads[:MAX_RISKS - n]
            if heads:
                out.append(Passage(p.page_index, labels.get(p.page_index), "Risk factors", "\n".join(heads)))
                n += len(heads)
            if n >= MAX_RISKS:
                break
    else:
        texts = [(p, reading_text(p.words).text) for p in pages if p.section == "Our business"]
        start, head, end = None, None, None
        for h, e in _STRENGTHS_HEADS:
            start = next((i for i, (_, t) in enumerate(texts) if h.search(t)), None)
            if start is not None:
                head, end = h, e
                break
        for i, (p, t) in enumerate(texts[start:start + 3] if start is not None else []):
            if i == 0:
                t = t[head.search(t).end():]
            stop = end.search(t)
            t = t[:stop.start()] if stop else t
            if t.strip():
                out.append(Passage(p.page_index, labels.get(p.page_index), "Our business: our strengths",
                                   t.strip()[:MAX_PAGE_CHARS]))
            if stop:
                break
    return out


# --- known periods and dates --------------------------------------------------------------------------------
IST = timezone(timedelta(hours=5, minutes=30))
ISSUE_DATES = {"issue.anchor_date": "Anchor date", "issue.bid_open": "Bid/offer opens",
               "issue.bid_close": "Bid/offer closes"}


def known_dates(frozen: Frozen, as_of: Any = None) -> KnownDates:
    """The frozen version's own periods (full years, stubs) and dates (issue dates, appraisal as-of in IST)."""
    recs = [*frozen.fields, *frozen.metrics]
    full = {r.period_end for r in recs if r.period_type == PeriodType.FULL_YEAR and r.period_end}
    stubs = {(r.period_months, r.period_end) for r in recs
             if r.period_type == PeriodType.STUB and r.period_end and r.period_months}
    dates = {name: f.value_date for f in frozen.fields if (name := ISSUE_DATES.get(f.field_name))
             and isinstance(f.value_date, date)}
    if as_of is not None:
        dates["Appraisal as-of"] = (as_of if as_of.tzinfo else as_of.replace(tzinfo=UTC)).astimezone(IST).date()
    return KnownDates.build(full_years=full, stubs=stubs, dates=dates)


# --- writing a section --------------------------------------------------------------------------------------
def build_request(section: str, issuer: str, values: dict[str, Placeholder], found: list[Passage],
                  known: KnownDates | None = None, confidentiality: str = "Public") -> LLMRequest:
    table = "\n".join(f"{p.pid} | {p.label} | {p.display}" for p in values.values())
    what = ("the issuer's key risks, from its risk factors" if section == "Key risks" else
            "the issuer's strengths as the issuer states them")
    dated = [f"Known periods and dates (the only ones you may write):\n{known.describe() or 'none'}"] if known else []
    return LLMRequest(PROMPT[0], PROMPT[1], [f"Verified values (ID | value | as displayed):\n{table}", *dated,
                                             *[p.block() for p in found]], [], SCHEMA, confidentiality,
                      task=f"Write the '{section}' section of the IC Note on {issuer}: {what}.")


def write_section(session: Session, storage: Storage, frozen: Frozen, documents: list[Any], section: str,
                  issuer: str, *, provider: Any = None, record: bool = False, as_of: Any = None,
                  llm_provider: str | None = None) -> SectionNarrative:
    from app.config import settings
    from app.llm import router

    out = SectionNarrative(section)
    name = provider.name if provider is not None else (llm_provider or settings.llm_provider)
    if name == "none":
        out.note = "no model: LLM_PROVIDER=none; the reviewer writes this section"
        return out
    if provider is None and llm_provider:
        provider = router.get_provider(llm_provider)
    levels = router.allowed_levels(name)
    found = passages(session, storage, documents, section, levels)
    if not found:
        out.note = (f"no RHP passage for this section in the documents {name} may see "
                    f"({', '.join(sorted(levels)) or 'none'})")
        return out
    out.placeholders = placeholders(frozen, documents, levels)
    out.page_labels = {p.page_index: p.page_label or str(p.page_index) for p in found}
    known = known_dates(frozen, as_of)
    req = build_request(section, issuer, out.placeholders, found, known,
                        confidentiality=most_restricted(usable(documents, levels)))
    try:
        result = call_llm(req, provider=provider, cache=StorageCache(storage))
    except LLMError as e:
        out.note = f"{type(e).__name__}: {e}"
        return out
    out.log = result.log()
    if record and not result.cached:                       # a real answer becomes the fixture the mock replays
        from app.llm.providers.mock import record_fixture
        record_fixture(req, result)
    append_event(session, actor=ACTOR, case_id=frozen.version.case_id, record_type="case_version",
                 record_id=frozen.version.id, action="llm.called", after_value={"section": section, **out.log})
    out.sentences = guard(result.data.get("sentences", []), out.placeholders, {p.page_index: p.text for p in found},
                          known)
    if not out.printed:
        out.note = "every sentence was blocked by the narrative guard"
    return out


def _locked(session: Session, case_id: Any, section: str) -> IcNoteSection | None:
    latest = (select(IcNoteSection.record_id, func.max(IcNoteSection.version).label("v"))
              .where(IcNoteSection.case_id == case_id, IcNoteSection.section_name == section)
              .group_by(IcNoteSection.record_id).subquery())
    recs = list(session.scalars(select(IcNoteSection).join(
        latest, (IcNoteSection.record_id == latest.c.record_id) & (IcNoteSection.version == latest.c.v))))
    return next((r for r in sorted(recs, key=lambda r: r.created_at, reverse=True) if r.locked), None)


def write_sections(session: Session, storage: Storage, frozen: Frozen, documents: list[Any], issuer: str, *,
                   provider: Any = None, record: bool = False, as_of: Any = None,
                   section_names: dict[str, str] | None = None,
                   llm_provider: str | None = None) -> dict[str, SectionNarrative]:
    """Strengths and Key risks for one frozen version, guarded; Narrative guard exceptions for blocked text.
    section_names: the IC Note section each narrative is printed in (Strengths -> Competitive strengths), whose
    reviewer-edited (locked) text is kept."""
    out = {}
    for section in SECTIONS:
        shown = (section_names or {}).get(section, section)
        if (locked := _locked(session, frozen.version.case_id, shown)) is not None:
            n = SectionNarrative(section, note="edited by a reviewer (locked); kept as written", locked=locked,
                                 stale=stale_values(session, frozen, locked))
            _raise_or_resolve_stale(session, frozen, n)
            out[section] = n
            continue
        out[section] = write_section(session, storage, frozen, documents, section, issuer, provider=provider,
                                     record=record, as_of=as_of, llm_provider=llm_provider)
        _raise_blocked(session, frozen.version.case_id, out[section])
    return out


def _raise_blocked(session: Session, case_id: Any, n: SectionNarrative) -> None:
    if not n.blocked:
        return
    desc = (f"Narrative guard, {n.section}: {len(n.blocked)} sentence(s) blocked and not printed: "
            + " | ".join(f"{s.draft!r}: {'; '.join(s.reasons)}" for s in n.blocked))[:4000]
    latest = (select(ExceptionRecord.record_id, func.max(ExceptionRecord.version).label("v"))
              .where(ExceptionRecord.case_id == case_id, ExceptionRecord.type == ExceptionType.NARRATIVE_GUARD)
              .group_by(ExceptionRecord.record_id).subquery())
    known = {e.description for e in session.scalars(select(ExceptionRecord).join(        # open, or a reviewer
        latest, (ExceptionRecord.record_id == latest.c.record_id) & (ExceptionRecord.version == latest.c.v)))}  # cleared it
    if desc in known:                    # the same blocked text: raised once (other text gives another exception)
        return
    exc = ExceptionRecord(case_id=case_id, type=ExceptionType.NARRATIVE_GUARD, severity=Severity.HIGH, blocking=True,
                          clear_before_final=True, description=desc, linked_records=[], created_by=ACTOR)
    session.add(exc)
    session.flush()
    append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=exc.record_id,
                 action="exception.raised", after_value={"type": exc.type.value, "severity": exc.severity.value,
                                                         "section": n.section, "blocked": len(n.blocked)})


# --- locked sections ----------------------------------------------------------------------------------------
def _value(rec: Any) -> tuple[Any, str]:
    """Comparable value and display of a field or metric record."""
    from app.pipeline.s8_generate.ic_note import display

    if isinstance(rec, CalculatedMetric):
        v = "NM" if rec.is_nm else rec.result
        return v, display(v, rec.unit) if v != "NM" else "NM"
    return rec.value, display(rec.value, rec.unit)


def _label(rec: Any) -> str:
    from app.pipeline.s8_generate.excel_working import label

    name = label(rec.metric if isinstance(rec, CalculatedMetric) else rec.field_name)
    parts = [b for b in (None if rec.reporting_basis.value == "Not applicable" else rec.reporting_basis.value,
                         rec.period_label) if b]
    return f"{name} ({', '.join(parts)})" if parts else name


def stale_values(session: Session, frozen: Frozen, locked: IcNoteSection) -> list[Changed]:
    """The values the locked text was written on that differ, or are gone, in this frozen version."""
    current = {("field", str(f.record_id)): f for f in frozen.fields}
    current |= {("metric", str(m.record_id)): m for m in frozen.metrics}
    refs = [("field", r) for r in locked.verified_facts or []] + [("metric", r) for r in locked.calculated_facts or []]
    out: list[Changed] = []
    seen: set[tuple[str, str]] = set()
    for kind, ref in refs:
        rid, version = str(ref.get("record_id")), int(ref.get("version") or 0)
        if (kind, rid) in seen:
            continue
        seen.add((kind, rid))
        now = current.get((kind, rid))
        if now is not None and now.version == version:
            continue
        model = ExtractedField if kind == "field" else CalculatedMetric
        old = session.scalars(select(model).where(model.record_id == uuid.UUID(rid), model.version == version)).first()
        if old is None:                                     # nothing to compare against: shown as changed
            old_value, old_display, label = None, "not found", _label(now) if now is not None else rid
        else:
            (old_value, old_display), label = _value(old), _label(old)
        if now is None:
            out.append(Changed(kind, rid, version, None, label, old_display, "no longer in this version"))
            continue
        new_value, new_display = _value(now)
        if old is None or new_value != old_value:
            out.append(Changed(kind, rid, version, now.version, label, old_display, new_display))
    return sorted(out, key=lambda c: (c.label, c.record_id))


def _open_stale(session: Session, case_id: Any, section: str) -> list[ExceptionRecord]:
    latest = (select(ExceptionRecord.record_id, func.max(ExceptionRecord.version).label("v"))
              .where(ExceptionRecord.case_id == case_id, ExceptionRecord.type == ExceptionType.STALE_NARRATIVE)
              .group_by(ExceptionRecord.record_id).subquery())
    return [e for e in session.scalars(select(ExceptionRecord).join(
        latest, (ExceptionRecord.record_id == latest.c.record_id) & (ExceptionRecord.version == latest.c.v)))
        if e.status == ExceptionStatus.OPEN and e.description.startswith(f"Stale narrative, {section}:")]


def _raise_or_resolve_stale(session: Session, frozen: Frozen, n: SectionNarrative) -> None:
    case_id, locked = frozen.version.case_id, n.locked
    desc = (f"Stale narrative, {n.section}: edited by a reviewer and kept as written, but {len(n.stale)} value(s) "
            f"it was written on changed: " + "; ".join(f"{c.label}: {c.old} -> {c.new}" for c in n.stale))[:4000]
    for e in _open_stale(session, case_id, n.section):
        if n.stale and e.description == desc:
            return                                          # raised once while open
        why = ("superseded: the values the text was written on changed again" if n.stale else
               "the reviewer re-confirmed the text on the current values")
        closed = ExceptionRecord(
            record_id=e.record_id, version=e.version + 1, case_id=case_id, type=e.type, severity=e.severity,
            blocking=e.blocking, clear_before_final=e.clear_before_final, linked_records=e.linked_records,
            description=e.description, status=ExceptionStatus.RESOLVED,
            resolution={"action": "superseded" if n.stale else "reconfirmed",
                        "section_version": locked.version if locked else None,
                        "version_number": frozen.version.version_number},
            rationale=f"Version {frozen.version.version_number}: {why}", resolved_by=ACTOR, resolved_at=utcnow(),
            created_by=ACTOR)
        session.add(closed)
        session.flush()
        append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=closed.record_id,
                     action="exception.resolved", before_value={"status": e.status.value},
                     after_value={"status": closed.status.value, "rationale": closed.rationale})
    if not n.stale or locked is None:
        return
    links = [{"record_type": c.record_type, "record_id": c.record_id, "version": c.new_version}
             for c in n.stale if c.new_version is not None]
    links.append({"record_type": "ic_note_section", "record_id": str(locked.record_id), "version": locked.version})
    exc = ExceptionRecord(case_id=case_id, type=ExceptionType.STALE_NARRATIVE, severity=Severity.HIGH, blocking=True,
                          clear_before_final=True, description=desc, linked_records=links, created_by=ACTOR)
    session.add(exc)
    session.flush()
    append_event(session, actor=ACTOR, case_id=case_id, record_type="exception", record_id=exc.record_id,
                 action="exception.raised", after_value={"type": exc.type.value, "severity": exc.severity.value,
                                                         "section": n.section, "changed": len(n.stale)})
