"""
Parses numbers straight to Decimal; units (₹ lakh/crore/million), brackets, dashes, periods, basis.

Inputs:   raw candidate strings
Outputs:  normalised candidates (original kept)
Tests:    '(1,234.5)' in ₹ lakh → -123450000; missing unit note → Low confidence
Design:   docs/design.md §4.5
Status:   stub (see docs/file-ownership.md)
"""
