# Inconsistencies in the bank's reference files (sanitised)

The bank's data package is Confidential. This list names each inconsistency we found in the bank's own reference
files (the expected IPO working, the expected IC Note, the Capital Market Exposure deck and the Investment Policy
extract). It also says how the system handles each one. Bank-only figures are left out on purpose. Figures quoted here are
public: they are printed in the offer documents, or computed from them.

The rule behind every row: **never silently pick between sources.** A disagreement beyond tolerance is an
exception for the reviewer. The system does not copy a defect from the reference files.

| # | Where | Inconsistency | How the system handles it |
|---|---|---|---|
| 1 | Expected IC Note | P/E stated two ways in the same note: 78.81 / 74.87 (the bank's method: FY26 PAT ÷ post-issue shares) in the summary and annexure, 78.83 / 74.89 (as printed in the RHP and the price band ad) in the rationale. | Both kept. The bank's method is computed (`pe`). The printed figure is a cited reference (`valuation.pe_printed_*`). `pe_printed_check` raises a Conflicting value exception. This is the demo's source conflict: the reviewer overrides it to the bank's method and gives a reason. |
| 2 | Expected IC Note, peer comparison | The RoNW column repeats each peer's EPS. | Not copied. Peer figures come from the RHP's peer comparison table (`valuation.peers`), each cited to it. |
| 3 | Expected IC Note, Annexure 1 | Director designations in the annexure contradict the note's own director biographies. | Not copied. The directors and their designations are read from the RHP's Management section (`issuer.directors`), cited to the page. |
| 4 | Expected working vs expected IC Note | The maximum holding is stated in lakh shares with different rounding in the two files (a difference of 0.01 lakh). | One rule, set in `calculations.yaml`: lakh shares are rounded down for display, and values stay unrounded internally. |
| 5 | Expected working and IC Note vs exposure deck | Current capital market exposure: the working and the note's limits table give a different total from the deck and the note's regulatory-limits table, for the same as-on date. | Bank inputs are cited to the bank file they come from. The team lead must confirm which figure applies before it is used. Until then the limit sections say the figures are pending. Two filed values that disagree raise a Conflicting value exception. |
| 6 | Expected working | The "net worth" used for P/B differs from the issuer's total equity printed in the RHP (FY26, ₹553.15 crore), and the working cites no source for it. | P/B uses the RHP's printed net worth, cited. The unsourced figure is not used. |
| 7 | Expected working vs expected IC Note vs policy | Profitability record: the working's policy column says 2 years; the note says 3 years (technology-led: at least 2); the policy says 3 years excluding technology-led issuers (2 years). | R3 follows the policy: 3 years, with FY24 counted on the standalone basis as presented in the RHP, and that basis noted. The technology-led alternative (2 years) applies only when a reviewer records the issuer as technology-led. |
| 8 | Expected working vs the Data Document | PAT margin is computed on total income in the working, but the Data Document defines it on revenue from operations. | The working's definition is used, as decided. `definition_source` in `calculations.yaml` records the choice and the Data Document's definition. |
| 9 | Expected working | Issue size: the lower end is gross of the employee discount and the upper end is net of it. | Both ends are computed net of the employee discount, as the price band ad prints the offer size. The difference at the lower end is listed for the reviewer. |
| 10 | Expected working | Limit amounts are rounded half-up in one row and truncated in the others. | One display rule per metric in `calculations.yaml`: ₹ million to crore truncated to 2 decimals, and ratios rounded to 2 decimals. |
| 11 | Investment Policy extract | No version number, approval date or effective date is printed. | `policy_version` stays UNCONFIRMED, so the conclusion is capped at Manual review until the bank confirms the version. Clause citations give the policy page and the extract page. |
| 12 | Expected working | A hidden sheet holds unrelated personal comments about a bank employee, and another hidden sheet holds a different IPO's leftovers. | Never ingested, quoted or committed. The specification is the "IPO Summary" sheet and the expected IC Note. |
