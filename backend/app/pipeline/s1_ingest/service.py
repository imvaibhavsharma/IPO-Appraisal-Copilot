"""
Registers uploaded files: checksum, metadata, scope, confidentiality; links duplicates.

Inputs:   S3 key + analyst-entered metadata
Outputs:  Document row + audit event
Tests:    same checksum twice → one Document
Design:   docs/design.md §4.1
Status:   stub (see docs/file-ownership.md)
"""
