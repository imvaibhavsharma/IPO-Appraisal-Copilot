# Simulated inputs (the bank's data package was not provided)

Every output built from these files must carry the label **Simulated data**. All companies, groups and amounts
below are fictitious except Tonbo Imaging's name. Thresholds R1–R7 come from the problem statement; the limits
(issuer, annual, CME) are invented so the limits module can be demonstrated.

| File | What | Confidentiality when ingested |
| --- | --- | --- |
| `exposure_summary.csv` | Capital Market Exposure summary as on 30 Sep 2026: net worth, CME, annual, issuer limits; utilisation by issuer, industry and group; existing holding in Tonbo | Confidential |
| `pending_commitments.csv` | Amounts approved for other open IPOs (one released, which must not count) | Confidential |
| `investment_policy_extract.md` | Policy thresholds and clause placeholders `SIM-x.y`; version SIM-0.1, unconfirmed | Confidential |

They are ingested as Confidential (like the real files would be), so `llm/router.py` never sends them to Groq or
the ChatGPT API.

**Built-in demo cases** (amount tested by the analyst):
- R6, Defence and Aerospace: ₹50 cr limit − ₹18 cr used − ₹10 cr pending (SIM-PC-001) = ₹22 cr headroom.
  Testing ₹15 cr passes; testing ₹25 cr fails.
- Issuer limit SIM-4.4: ₹25 cr per issuer, Tonbo utilisation 0.
- SIM-PC-003 is `released` and must not reduce any headroom.
