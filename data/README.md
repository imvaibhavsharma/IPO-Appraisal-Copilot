# Data

| Folder | What | In git? |
| --- | --- | --- |
| `raw/` | Source PDFs (Tonbo RHP, DRHP, ads, anchor letter, exchange and aggregator pages) | No: shared Drive; listed in `sources.yaml` |
| `private/` | Anything from the bank's data package | **Never** (gitignored) |
| `simulated/` | Synthetic policy extract and exposure summary, clearly labelled Simulated | Yes |
| `gold/` | Hand-labelled expected values with RHP page references | Yes |

Copy the files from the team's shared Drive folder (link shared privately, never written in the repo) into
`raw/tonbo/`, then check you have the exact files the gold set was built from:

```bash
cd backend && python scripts/check_sources.py
```

`sources.yaml` lists every file with its SHA-256, date, whether it is dated after the appraisal as-of date
(post-decision data) and whether it may be shared (public filing) or not (third-party site). When you add or
replace a file, update its entry in the same commit.
