# Kushagra's work (K1 to K9): status on 16 Dec 2026

Everything assigned to me is in `main`: K1, K2, K3, K5, K6 and K9. Vaibhav did K4, K7 and K8. Nothing is pending.
Feature freeze is the morning of 19 Dec.

**Two steps in the demo script fail as written.** Please read [Before the demo](#before-the-demo) first.

## Done

| Item | Result | Merged in |
| --- | --- | --- |
| K1 Exception Report | Excel and PDF, grouped by type and severity, each row with its linked records and, where there is one, its source page | PR #3 |
| K2 Audit Trail | Excel workbook and CSV with the problem statement's columns and the hash chain result | PR #3 |
| K3 Case approval | `POST /cases/{id}/approve` and an "Approve case" button. A refusal lists everything that blocks approval; the maker cannot approve; an approved case is locked | PR #3 |
| K6 Screens on the real API | All eight screens load from the API; `rhp.pdf` is no longer tracked | PR #4 |
| K5 Scenario and resilience tests | Every scenario in design §13.1 and §13.3 has a test or a note why not (evaluation report §7) | PRs #5 and #6 |
| K9 Bedrock provider | Optional, configuration only: tested against a fake client, never called for real. Public documents only (decision 0004) | PR #7 |

On `main` at `cfeb3a9`: 858 backend tests passed, 10 were skipped, and lint is clean. The skipped tests need Tesseract
or Tonbo documents that are not on my machine. For the same reason I have not run the full Tonbo demo or checked its
fingerprint myself.

## Before the demo

Both are in beat 8 of `docs/demo-script.md`. I have not changed the script.

1. **The analyst cannot regenerate outputs after the case is approved.** The script approves the case first, then asks
   the analyst to regenerate. An approved case is locked, so the API answers 409 `case_locked`. Generate before the
   approval and only download after it.
2. **The analyst cannot download the files.** The demo case uses Confidential bank files and the Demo Analyst has
   Internal clearance, so every download is refused (403). Download as the Second Reviewer, or decide that the analyst
   should have access.

## Questions still open

1. **What should we do about `rhp.pdf` in the Git history?** It is no longer tracked, but old commits still hold it. We
   agreed not to rewrite `main`'s history, so this matters only if the repo goes public.
2. **Are the Exception Report and Audit Trail still wanted when the export is blocked?** They are produced today, so the
   reviewer can see why it was blocked.

## Questions answered since 15 Dec

| Question | Answer |
| --- | --- |
| Limits and headroom table | Connected on the Policy checks screen (`46f5ca2`) |
| Order of approval | The demo script uses it. Design §14.1 still lists it as an assumption to be confirmed |
| Approving every section one by one | Yes, there is no "approve all" (demo script) |
| Bank figures on the IC Note screen | Hidden above the user's clearance, on every screen (`886ebb8`) |
| Crash on control characters in the IPO Working | Fixed (`55701e9`) |
| Reopening an approved case | Never; new information after approval means a new case version (design §14.1) |
| Stamps on files made before approval | They keep their stamp (design §14.1). Reports made after approval name the approver (`75c1bdf`) |
| Why a section's approval was withdrawn | Shown on the section (`886ebb8`) |
| Which exposure file the case used | Recorded and audited (`55701e9`) |
