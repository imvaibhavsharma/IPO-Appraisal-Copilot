"""
Worker loop: pulls jobs, runs idempotent stage functions, moves failures to Failed states.

Inputs:   queue
Outputs:  stage results
Tests:    killed mid-OCR → resume from last finished page
Design:   docs/design.md §13.3
Status:   stub (see docs/file-ownership.md)
"""
