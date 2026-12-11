"""
Domain exception classes (pipeline failures, guard violations).

Inputs:   -
Outputs:  exception classes
Tests:    -
Design:   docs/design.md §9.2, §15
Status:   done (see docs/file-ownership.md)
"""

class PipelineError(Exception):
    """A stage failed after retries; case moves to a named Failed state."""


class MixedBasisError(ValueError):
    """A metric received consolidated and standalone inputs together."""


class NarrativeGuardError(ValueError):
    """Generated text contains an unverified number or unknown placeholder."""


class AppendOnlyError(RuntimeError):
    """An append-only record (or a frozen column) was updated or deleted. Insert a new version instead."""


class NormalisationError(ValueError):
    """A raw value is malformed or ambiguous. Never guessed: the field gets a Low confidence exception."""


class MissingUnitError(NormalisationError):
    """A currency value has no unit note (lakh, crore, million). The unit is never assumed."""
