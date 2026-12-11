# Data

| Folder | What | In git? |
| --- | --- | --- |
| `raw/` | Public source PDFs (Tonbo RHP, DRHP, price band ads) | No (gitignored, large) |
| `private/` | Anything from the bank's data package | **Never** (gitignored) |
| `simulated/` | Synthetic policy extract and exposure summary, clearly labelled Simulated | Yes |
| `gold/` | Hand-labelled expected values with RHP page references | Yes |

Download the Tonbo RHP from SEBI / the exchange website into `raw/tonbo/`.
