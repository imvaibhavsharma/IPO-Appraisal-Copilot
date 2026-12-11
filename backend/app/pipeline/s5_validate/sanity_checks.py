"""
Sanity checks on issue terms against SEBI structural rules. Catches OCR misreads early; never auto-corrects.

Inputs:   resolved issue fields (price band, lot size, offer shares, issue size, IPO type)
Outputs:  check results; a failure raises a Low confidence exception on the fields involved
Tests:    price band cap <= 120% of floor; Mainboard lot x upper band in the minimum application range
          (Tonbo: 21 x 700 = 14,700); issue size = offer shares x upper band (Tonbo: 12,174,046 x 700 = 8,521,832,200)
Design:   docs/design.md §16.1 (sanity checks on issue terms); idea-phase deck slide 9 (item 5)
Status:   stub (see docs/file-ownership.md)
"""
