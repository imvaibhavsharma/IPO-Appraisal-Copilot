"""
Stamps outputs with case ID, case version, manifest hash, template version and generation time; Draft watermark
(design §4.9).

- Every output of a Case Version carries the same Stamp. The stamp lines go on the Excel cover sheet and in every
  sheet's footer, and in the IC Note's first table and footer.
- Draft: while the frozen version has an open exception that is Critical, blocking, or to be cleared before final
  (freeze.draft_reasons), every output says DRAFT in its header and on its cover, with the count and the first
  reasons. Outputs are never final without a human: even with no open exception the status reads "For review".
- Simulated: when any document behind the version is simulated (data/simulated/), every output says
  "Simulated data" next to the status.

Inputs:   Case, Case Version, open exceptions keeping it in Draft, documents
Outputs:  Stamp (lines and flags) used by excel_working.py and ic_note.py
Tests:    tests/test_generate.py: an open critical exception gives DRAFT on both files
Design:   docs/design.md §4.9
Status:   done (see docs/file-ownership.md)
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

DRAFT = "DRAFT"
SIMULATED = "Simulated data"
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

    @property
    def status(self) -> str:
        head = f"{DRAFT}: {len(self.draft_reasons)} open exception(s) keep this output in Draft" if self.draft \
            else "For review: no open exception keeps this output in Draft"
        return f"{head} | {SIMULATED}" if self.simulated else head

    def lines(self) -> list[tuple[str, str]]:
        return [("Case ID", self.case_id), ("Issuer", self.issuer), ("Case version", str(self.version_number)),
                ("Manifest hash", self.manifest_hash), ("Template version", self.template_version),
                ("Generated at", self.generated_at.isoformat(timespec="seconds")), ("Status", self.status)]

    def footer(self) -> str:
        return (f"Case {self.case_id} v{self.version_number} | manifest {self.manifest_hash[:16]} | template "
                f"{self.template_version} | {self.generated_at:%Y-%m-%d %H:%M %Z}".strip())


def make_stamp(*, case: Any, version: Any, draft: Iterable[Any], documents: Iterable[Any], template_version: str,
               generated_at: datetime, issuer: str | None = None) -> Stamp:
    """issuer: the resolved legal name when the version has one, else the name the case was opened with."""
    reasons = tuple(f"{e.severity.value}{' blocking' if e.blocking else ''}: {e.description}" for e in draft)
    return Stamp(str(case.id), issuer or case.issuer_name, version.version_number, version.manifest_hash, template_version,
                 generated_at, bool(reasons), reasons, any(getattr(d, "simulated", False) for d in documents))
