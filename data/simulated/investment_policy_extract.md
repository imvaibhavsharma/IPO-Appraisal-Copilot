# Investment Policy extract: equity and IPO investments (SIMULATED DATA)

> **Simulated data.** This is not the bank's policy. The bank's redacted extract was not provided, so this file
> restates the thresholds from the UC2 problem statement (Task 4) and adds clearly fictitious limits so the limits
> module can be built and demonstrated. Clause numbers `SIM-x.y` are placeholders. Every output that uses this
> file must carry the label "Simulated data".

**Policy version:** SIM-0.1 · **Effective date:** not applicable (simulated) · **Status:** unconfirmed

Because the policy version is unconfirmed, the system caps the overall conclusion at "Manual review required"
(design §8, §8.2).

## 3. Eligibility of an IPO for investment (thresholds from the problem statement)

| Clause | Check | Threshold | Rule |
| --- | --- | --- | --- |
| SIM-3.1 | Credit rating | BBB− with Stable outlook or better | R1 |
| SIM-3.2 | Post-issue market capitalisation | at least ₹2,000 crore | R2 |
| SIM-3.3 | Profitability | profit in each of the preceding three financial years | R3 |
| SIM-3.4 | Post-issue free float | at least 10% | R4 |
| SIM-3.5 | Bank holding in the issuer after allotment | below 1% of post-issue equity | R5 |
| SIM-3.6 | Allotment concentration | at most ₹50 crore per industry or group | R6 |
| SIM-3.7 | Stop-loss | exit review at 5% below the acquisition price | R7 |

### Definitions assumed until the bank confirms (design §14.1, §14.2)

- **Profit (SIM-3.3):** restated consolidated profit after tax, before exceptional items.
- **Free float (SIM-3.4):** 1 − (promoter and promoter group shares ÷ post-issue shares).
- **Industry (SIM-3.6):** the bank's industry classification; the issuer's mapping is proposed by the system and
  confirmed by a reviewer.

## 4. Limits (fictitious values, for the limits module only)

| Clause | Limit | Value |
| --- | --- | --- |
| SIM-4.1 | Bank net worth (for reference) | ₹18,500 crore |
| SIM-4.2 | Aggregate capital market exposure | 40% of net worth (₹7,400 crore) |
| SIM-4.3 | IPO investments per financial year | ₹500 crore |
| SIM-4.4 | Investment in any single IPO issuer | ₹25 crore |

Utilisation is taken from `exposure_summary.csv` (as on 30 Sep 2026) and pending commitments from
`pending_commitments.csv`.
