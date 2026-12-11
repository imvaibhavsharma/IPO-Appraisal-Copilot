"""
SQLAlchemy declarative base, portable column types and shared mixins (id, version, created_at).

Portable on SQLite (local dev, tests) and PostgreSQL (Docker, AWS):
- DecimalType: exact NUMERIC on Postgres, exact string on SQLite. Never float; a float raises TypeError.
- UTCDateTime: rejects naive datetimes, stores UTC, always returns timezone-aware UTC.
- JSONType: JSONB on Postgres, JSON elsewhere.

Append-only (design §5, §4.10):
- `__append_only__ = True`: rows are never updated or deleted. A correction inserts a new row with the same
  `record_id` and `version + 1`. UNIQUE(record_id, version) is the optimistic lock: two reviewers saving the
  same next version, the second is refused.
- `__immutable_columns__ = (...)`: only those columns are frozen (e.g. a Case Version's manifest).
- Mutable tables (Case state, Page section, User, Pending Commitment status) record every change as an
  Audit Event instead.

Actors (`created_by`, `uploaded_by`, `actor`) are strings: a user ID ("user:<uuid>") or a system component
("system:s5_validate"), because both act on records.

Inputs:   -
Outputs:  `Base`, `DecimalType`, `UTCDateTime`, `JSONType`, `enum_column`, mixins, the append-only guard
Tests:    tests/test_models.py
Design:   docs/design.md §5, §4.5 (Decimal), §4.10 (optimistic locking)
Status:   done (see docs/file-ownership.md)
"""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Integer, MetaData, Numeric, String, Uuid, event, inspect
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.types import TypeDecorator

from app.core.errors import AppendOnlyError
from app.models.enums import PeriodType, ValueKind

# Stable constraint names so Alembic migrations are deterministic on both databases.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


# --- portable types --------------------------------------------------------------------------------------------
class DecimalType(TypeDecorator):
    """Exact decimal: NUMERIC (arbitrary precision) on Postgres, canonical string on SQLite."""

    impl = String(80)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(Numeric(asdecimal=True))
        return dialect.type_descriptor(String(80))

    def process_bind_param(self, value: Any, dialect) -> Any:
        if value is None:
            return None
        if isinstance(value, float):
            raise TypeError("float is not allowed for financial values; pass a str, int or Decimal")
        d = value if isinstance(value, Decimal) else Decimal(str(value))
        if not d.is_finite():
            raise ValueError(f"non-finite Decimal not allowed: {d}")
        return d if dialect.name == "postgresql" else format(d, "f")

    def process_result_value(self, value: Any, dialect) -> Decimal | None:
        if value is None:
            return None
        return value if isinstance(value, Decimal) else Decimal(str(value))


class UTCDateTime(TypeDecorator):
    """Timezone-aware datetime, stored in UTC (shown in IST by the UI)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime: pass a timezone-aware datetime (UTC)")
        value = value.astimezone(UTC)
        return value.replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


JSONType = JSON().with_variant(postgresql.JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


def enum_column(enum_cls: type[StrEnum], **kw: Any) -> Any:
    """Enum stored as its design-wording value in a VARCHAR, portable across databases."""
    return mapped_column(
        SAEnum(enum_cls, native_enum=False, length=40, validate_strings=True,
               values_callable=lambda e: [m.value for m in e]),
        **kw,
    )


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {
        Decimal: DecimalType(),
        datetime: UTCDateTime(),
        date: Date(),
        uuid.UUID: Uuid(),
        dict[str, Any]: JSONType,
        list[Any]: JSONType,
    }


# --- mixins ----------------------------------------------------------------------------------------------------
class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)


class CreatedMixin:
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[str] = mapped_column(String(80), default="system")


class VersionedRecordMixin(IdMixin, CreatedMixin):
    """One row per version. `record_id` is the stable logical identity; `id` identifies one version.
    Classes add UniqueConstraint("record_id", "version") in __table_args__."""

    __append_only__ = True

    record_id: Mapped[uuid.UUID] = mapped_column(default=uuid.uuid4, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)


class PeriodMixin:
    """Structured period (§4.5): FY26 means 1 Apr 2025 to 31 Mar 2026. Stubs never mix with full years."""

    period_type: Mapped[PeriodType | None] = enum_column(PeriodType, nullable=True)
    period_start: Mapped[date | None]
    period_end: Mapped[date | None]
    period_months: Mapped[int | None]
    period_label: Mapped[str | None] = mapped_column(String(32))


class SourceRefMixin:
    """Citation (§1 principle 2): document, PDF page index, printed page label, section, bounding box."""

    source_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"), index=True)
    page_index: Mapped[int | None]                       # 0-based PDF page index
    page_label: Mapped[str | None] = mapped_column(String(32))   # printed label shown in citations
    section: Mapped[str | None] = mapped_column(String(80))
    bbox: Mapped[list[Any] | None]                       # [x0, y0, x1, y1] in PDF points, top-left origin


class TypedValueMixin:
    """A value that is a Decimal, text, date or JSON (list / structured). Exactly one column is set,
    named by `value_kind`. Use the `value` property; never assign a float."""

    value_kind: Mapped[ValueKind | None] = enum_column(ValueKind, nullable=True)
    value_decimal: Mapped[Decimal | None]
    value_text: Mapped[str | None]
    value_date: Mapped[date | None]
    value_json: Mapped[Any | None] = mapped_column(JSONType)

    @property
    def value(self) -> Any:
        return {
            ValueKind.DECIMAL: self.value_decimal,
            ValueKind.TEXT: self.value_text,
            ValueKind.DATE: self.value_date,
            ValueKind.JSON: self.value_json,
            None: None,
        }[self.value_kind]

    @value.setter
    def value(self, v: Any) -> None:
        if isinstance(v, float):
            raise TypeError("float is not allowed for values; pass a str, int or Decimal")
        self.value_decimal = self.value_text = self.value_date = self.value_json = None
        if v is None:
            self.value_kind = None
        elif isinstance(v, (Decimal, int)) and not isinstance(v, bool):
            self.value_kind, self.value_decimal = ValueKind.DECIMAL, Decimal(v)
        elif isinstance(v, datetime):
            raise TypeError("store dates as date; timestamps belong in UTCDateTime columns")
        elif isinstance(v, date):
            self.value_kind, self.value_date = ValueKind.DATE, v
        elif isinstance(v, str):
            self.value_kind, self.value_text = ValueKind.TEXT, v
        else:
            self.value_kind, self.value_json = ValueKind.JSON, v


# --- append-only guard -----------------------------------------------------------------------------------------
@event.listens_for(Session, "before_flush")
def _guard_append_only(session: Session, flush_context, instances) -> None:
    for obj in session.dirty:
        cls = type(obj)
        if getattr(cls, "__append_only__", False):
            if session.is_modified(obj, include_collections=False):
                raise AppendOnlyError(f"{cls.__name__} is append-only: insert a new version instead of updating")
            continue
        frozen = getattr(cls, "__immutable_columns__", ())
        if frozen:
            state = inspect(obj)
            changed = [c for c in frozen if state.attrs[c].history.has_changes()]
            if changed:
                raise AppendOnlyError(f"{cls.__name__}: columns {changed} are frozen once written")
    for obj in session.deleted:
        cls = type(obj)
        if getattr(cls, "__append_only__", False) or getattr(cls, "__immutable_columns__", ()):
            raise AppendOnlyError(f"{cls.__name__} rows are never deleted")
