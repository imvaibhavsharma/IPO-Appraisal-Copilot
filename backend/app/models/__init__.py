"""Importing this package registers every model on Base.metadata (used by Alembic and tests)."""

from app.models.audit_event import AuditEvent
from app.models.base import Base
from app.models.calculated_metric import CalculatedMetric
from app.models.case import Case
from app.models.case_version import CaseVersion
from app.models.compliance_test import ComplianceTest
from app.models.document import CaseDocument, Document
from app.models.exception import ExceptionRecord
from app.models.extracted_field import ExtractedField
from app.models.field_candidate import FieldCandidate
from app.models.ic_note_section import IcNoteSection
from app.models.page import Page
from app.models.pending_commitment import PendingCommitment
from app.models.policy_rule import PolicyRule
from app.models.snapshot import Snapshot
from app.models.user import User

__all__ = [
    "AuditEvent", "Base", "CalculatedMetric", "Case", "CaseDocument", "CaseVersion", "ComplianceTest", "Document",
    "ExceptionRecord", "ExtractedField", "FieldCandidate", "IcNoteSection", "Page", "PendingCommitment",
    "PolicyRule", "Snapshot", "User",
]
