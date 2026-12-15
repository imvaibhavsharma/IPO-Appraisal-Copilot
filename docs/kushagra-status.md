# Kushagra's work (K1 to K8): status on 15 Dec 2026

K1, K2, K3 and K6 are done and pushed, but not merged. K7, K5, K4 and K8 are left. Feature freeze is the morning of
19 Dec. I need your answers to the [questions](#questions-for-vaibhav) below; the first four affect the demo.

## To review and merge

Nothing is in `main` yet. Each branch contains the one before it, so review them in this order. Merging the last one
brings in everything, and it merges into today's `main` without conflicts.

| Order | Branch | What it holds |
| --- | --- | --- |
| 1 | `feat/audit-masking` | Fix: the audit list and export showed Confidential figures to users without clearance |
| 2 | `feat/exception-report` | K1 |
| 3 | `feat/audit-export` | K2 |
| 4 | `feat/case-approval` | K3 |
| 5 | `feat/real-api-screens` | K6, and this file |

**Before you pull branch 5, copy `frontend/public/local/rhp.pdf` somewhere else.** Git stops tracking it on this
branch, so pulling deletes it from your folder.

## Done

| Item | Result |
| --- | --- |
| K1 Exception Report | Excel and PDF, grouped by type and severity. Each row has its linked records and, where there is one, its source page. Built from the frozen case version and listed with the outputs. The samples you need for V4 can now be generated. |
| K2 Audit Trail | Excel workbook and CSV with the problem statement's columns and the hash chain result. A changed or deleted event shows as a broken chain. |
| K3 Case approval | `POST /cases/{id}/approve` and an "Approve case" button. A refusal lists everything that blocks approval. The maker cannot approve, and an approved case is locked. Section approvals carry forward only under your three conditions, each with its own audit event. |
| K6 Screens on the real API | All eight screens load from the API. "Confirm policy version" button added. `rhp.pdf` is no longer tracked. The contract and `types.ts` match the live responses. |

Bugs fixed during K6:

- Overview crashed when a case had no price band.
- "Correct value" on directors, credit ratings and peers could save `[object Object]` over the real data. Typed text is
  now refused for these tables; the reviewer chooses one of the readings.
- A value typed into a missing field lost its unit (`665` instead of ₹665.00).
- The audit trail filter for field changes was always empty.
- Edit buttons stayed active on an approved case.

### What was checked

- On branch 5: 800 backend tests passed and 12 were skipped. Lint is clean and the frontend builds.
- Every screen was opened in Chrome as Analyst, Reviewer and IC member, and in mock mode. The main edits were made
  through the screens. The case was a partial Tonbo one: the real RHP and the simulated bank files.
- The console errors left are permission refusals (403) and PDFs that mock mode does not have.

### What was not checked

- The full Tonbo case and the demo fingerprint `47791532f2be31a7`. Five of the six PDFs are not on my machine.
- PostgreSQL and Docker. Docker Desktop was not running. This is K7.

## Pending

| Order | Item | What is left | Waiting for |
| --- | --- | --- | --- |
| 1 | K7 Docker and Postgres | Seed and API running in Docker Compose on Postgres, migration matching the models, README run steps, fingerprint check | Docker Desktop running, and the five PDFs from the team Drive |
| 2 | K5 Scenario and resilience tests | `test_scenarios.py` and `test_resilience.py` (design §13.1, §13.3) | Nothing; can start before K7 |
| 3 | K4 Snapshot staleness | Flag snapshots that are stale or dated after the decision (`s5_validate/snapshots.py`) | Nothing |
| 4 | K8 Documents | Technical note, disclosure, roadmap, AWS plan | Your review once drafted |

The five PDFs go in `data/raw/tonbo/`: `drhp.pdf`, `price_band_ad_en.pdf`, `price_band_ad_jansatta.pdf`,
`anchor_letter.pdf` and `anchor_letter_scanned.pdf`.

## Questions for Vaibhav

### These affect the demo

1. **Should the limits and headroom table be connected?** It is empty on the Policy checks screen because the pipeline
   never calls `s7_policy/limits.py`. The screen says "Headroom per limit is not calculated yet". This is in your
   pipeline files, so I have not changed it.
2. **Should the Demo Analyst be able to download outputs?** Today every download is refused, even for files they
   generated, because the files use Confidential bank data and the analyst has Internal clearance. If this is intended,
   the demo must download as a Reviewer or IC member.
3. **Is this approval order fine for the demo?** Confirm the policy version, generate the outputs, approve the sections,
   then approve the case. Approval is refused if the outputs are older than the current records, because a locked case
   cannot generate them again. I added this rule.
4. **Must every section be approved one by one?** There are 22. The Recommendation is exempt, because it stays empty for
   a human.

### Security

5. **Should the IC Note screen hide the bank's exposure figure from an Analyst with Internal clearance?** It shows the
   figure today, while the fields and the audit trail hide it. I suggest hiding it there too.
6. **What should we do about `rhp.pdf` in the Git history?** It is no longer tracked, but old commits still hold it. We
   agreed not to rewrite `main`'s history, so this matters only if the repo goes public.

### Behaviour to confirm

7. **Can you fix a crash in `excel_working.py`?** If an exception's text has a control character, the whole output run
   fails with `IllegalCharacterError`. The Exception Report removes such characters; the IPO Working does not.
8. **Are the Exception Report and Audit Trail still wanted when the export is blocked?** They are produced today, so the
   reviewer can see why it was blocked.
9. **Do we need a way to reopen an approved case?** There is none now.
10. **Is it fine that files keep their original stamp after approval?** The Outputs list shows "Approved", but files
    generated earlier still carry the stamp they were built with.
11. **Should a section show why its approval was withdrawn when only its text or the template changed?** That reason is
    in the audit trail only.
12. **Should the case record which exposure file it used?** The contract has `pinned.exposure_document_id`, but nothing
    sets it, so it is always empty.
