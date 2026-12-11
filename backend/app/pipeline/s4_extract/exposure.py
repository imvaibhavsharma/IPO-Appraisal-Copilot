"""
Parses the bank's Capital Market Exposure summary (bank-level, Confidential) into dated exposure rows.

Inputs:   exposure file (xlsx/csv; data/simulated/exposure_summary.csv until the bank's file arrives)
Outputs:  existing holding in issuer; exposure by issuer, group and industry; annual utilisation;
          bank net worth and CME limit; as-on date. Each value cited to sheet/cell.
Tests:    merged cells, hidden sheets, formulas without cached values, date serials (design §16.3);
          missing industry/group detail is reported so R6 returns Manual review
Design:   docs/design.md §4.1 (bank-level documents), §6 (Bank internal), §8.1, §16.3
Status:   stub (see docs/file-ownership.md)
"""
