"""
Stamps outputs with case ID, case version, manifest hash, template version and generation time; Draft watermark
(design §4.9).

- Every output of a Case Version carries the same Stamp. The stamp lines go on the Excel cover sheet and in every
  sheet's footer, and in the IC Note's first table and footer.
- Draft: while the frozen version has an open exception that is Critical, blocking, or to be cleared before final
  (freeze.draft_reasons), every output says DRAFT in its header and on its cover, with the count and the first
  reasons. Outputs are never final without a human: even with no open exception the status reads "For review".
- Approved: a file made after a reviewer approved the case version (the Exception Report and Audit Trail are made
  again after approval) says who approved it and when, in place of "For review". Files made before keep the status
  they were made with: stored files never change.
- Simulated: when any document behind the version is simulated (data/simulated/), every output says
  "Simulated data" next to the status.

Inputs:   Case, Case Version, open exceptions keeping it in Draft, documents
Outputs:  Stamp (lines and flags) used by excel_working.py and ic_note.py
Tests:    tests/test_generate.py: an open critical exception gives DRAFT on both files; test_exception_report.py,
          test_audit_export.py: a report made after approval names the approver
Design:   docs/design.md §4.9
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

DRAFT = "DRAFT"
SIMULATED = ("Simulated data: the bank's figures (exposure, limits, policy values) are simulated for this demo; "
             "the IPO figures are from the RHP, cited")
SIMULATED_SHORT = "Simulated bank data"                 # beside one item built from a simulated bank file
NOT_A_RECOMMENDATION = ("First draft for human review. The system does not recommend or decide: the "
                        "Recommendation is left empty for the reviewer's sign-off.")


@dataclass(frozen=True)
class Stamp:
    case_id: str
    issuer: str
    version_number: int
    manifest_hash: str
    template_version: str
    generated_at: datetime
    draft: bool
    draft_reasons: tuple[str, ...]
    simulated: bool
    approved_by: str | None = None              # display name, when the version was approved
    approved_at: datetime | None = None

    @property
    def status(self) -> str:
        draft = f"{DRAFT}: {len(self.draft_reasons)} open exception(s) keep this output in Draft"
        if self.approved_at is not None:
            parts = [f"Approved by {self.approved_by} on {self.approved_at:%Y-%m-%d %H:%M} UTC "
                     f"(case version {self.version_number})"] + ([draft] if self.draft else [])
        else:
            parts = [draft if self.draft else "For review: no open exception keeps this output in Draft"]
        return " | ".join(parts + ([SIMULATED] if self.simulated else []))

    def lines(self) -> list[tuple[str, str]]:
        return [("Case ID", self.case_id), ("Issuer", self.issuer), ("Case version", str(self.version_number)),
                ("Manifest hash", self.manifest_hash), ("Template version", self.template_version),
                ("Generated at", self.generated_at.isoformat(timespec="seconds")), ("Status", self.status)]

    def footer(self) -> str:
        return (f"Case {self.case_id} v{self.version_number} | manifest {self.manifest_hash[:16]} | template "
                f"{self.template_version} | {self.generated_at:%Y-%m-%d %H:%M %Z}".strip())


def make_stamp(*, case: Any, version: Any, draft: Iterable[Any], documents: Iterable[Any], template_version: str,
               generated_at: datetime, issuer: str | None = None, names: dict[str, str] | None = None) -> Stamp:
    """issuer: the resolved legal name when the version has one, else the name the case was opened with. names:
    actor string -> display name, for the approver."""
    reasons = tuple(f"{e.severity.value}{' blocking' if e.blocking else ''}: {e.description}" for e in draft)
    approved = str(getattr(version, "approval_status", "")) == "Approved" and version.approved_at is not None
    approver = (names or {}).get(version.approved_by, version.approved_by) if approved else None
    approved_at = version.approved_at if approved else None
    if approved_at is not None and approved_at.tzinfo is not None:
        approved_at = approved_at.astimezone(UTC)
    return Stamp(str(case.id), issuer or case.issuer_name, version.version_number, version.manifest_hash, template_version,
                 generated_at, bool(reasons), reasons, any(getattr(d, "simulated", False) for d in documents),
                 approver, approved_at)
