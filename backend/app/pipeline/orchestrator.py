"""
Runs stages in order and re-runs only downstream stages after a correction.

Inputs:   case ID, trigger (new doc / correction / rule change)
Outputs:  jobs enqueued, state updates
Tests:    correction to a value re-runs validate→generate only
Design:   docs/design.md §3
Status:   stub (see docs/file-ownership.md)
"""

def run_case(case_id: str, start_stage: int = 1) -> None:
    """Enqueue stages from start_stage onward."""
    raise NotImplementedError

def downstream_of(change_kind: str) -> int:
    """Map a change kind to the first stage to re-run."""
    raise NotImplementedError
