"""
Queue abstraction: inline (local dev) or SQS (visibility heartbeat, DLQ).

Inputs:   job messages
Outputs:  enqueue / receive / ack
Tests:    duplicate delivery creates no duplicate records
Design:   docs/design.md §11, §13.3
Status:   stub (see docs/file-ownership.md)
"""
