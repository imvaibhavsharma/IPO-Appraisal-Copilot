# Roadmap: from prototype to production

This page lists what the prototype needs before a bank's DCM desk can use it on live IPOs. It is grouped by when the work should happen. The deployment itself is in [infra/aws-plan.md](../infra/aws-plan.md); the known limits are in [evaluation-report.md](evaluation-report.md) §5.

The principles do not change in any phase: the LLM extracts, code computes, rules decide, a human approves; no fact without a source; uncertainty gives Manual review.

## 1. Before the first deployment in the bank's sandbox

| Work | Why | State today |
| --- | --- | --- |
| **Bedrock provider** (`llm/providers/bedrock.py`) | The design allows only Bedrock to see Internal and Confidential documents. Without it, the AI narrative sections (Competitive strengths, Key risks) print "Not available" whenever the RHP is filed as Confidential, which is the 2 completeness gaps in the evaluation. | Placeholder file. The adapter, router, cache and confidentiality check are built and tested. |
| **SQS queue and worker** (`workers/queue.py`, `workers/worker.py`) | A full run takes 5–7 minutes. In AWS it must run off the request path, with a dead-letter queue. | Placeholder files. Jobs already run `inline` and are idempotent. |
| **Cognito sign-in** | Today the user is chosen with the `X-Demo-User` header (`api/deps.py`), which is a demo device only. | Roles, clearance levels and masking are built and enforced on every screen. Only the identity source changes. |
| **Textract OCR** | Better table reading on scanned pages than Tesseract. | Tesseract works today; the parse stage already records which engine read a page. |
| **Policy extract reader** (`s4_extract/policy_extract.py`) | To cite the policy clause next to each R1–R7 result. | Placeholder file. Today the policy values come from a reviewed overlay file and the policy version must be confirmed by a reviewer. |

## 2. Before use on live IPOs

| Work | Why |
| --- | --- |
| **Answers to the open questions** (design §14.2) | Profit definition for the three-year profitability check, free float definition, which band end applies, snapshot staleness threshold. Until answered, the affected checks stay at Manual review. |
| **A second gold set** (an SME issue, a loss-making issue, an issue with a fresh issue part) | Tonbo is an offer for sale only. The readers must be measured on other RHP layouts before anyone relies on them. |
| **Productivity measurement** | A timed manual draft against the reviewed system draft (method in evaluation-report.md §6). |
| **Bank's data feeds** | The exposure summary and commitment ledger are files today. A feed from the bank's treasury system removes re-keying and stale figures. |
| **Exchange data as approved snapshots** | NSE and BSE pages are captured by hand today and flagged when stale. An approved, time-stamped capture job is needed. |
| **PyMuPDF licence** | PyMuPDF is AGPL-3.0. A bank deployment needs Artifex's commercial licence, or the PDF layer moved to pdfplumber and pypdfium2 (both permissive). |
| **Security review and penetration test** | Required by the bank before any production use. |

## 3. Scaling up

| Work | Why |
| --- | --- |
| Separate dev, UAT and production accounts | Change control. |
| Multi-AZ database and backups across regions | Availability and recovery targets. |
| Auto scaling of workers on queue depth | Several IPOs in the same week. |
| Reopen an approved case as a new version | Today new information after approval means a new case. A reopen flow would carry the history across. |
| More output templates | SME and debt issues have different IC Note layouts; templates are already configurable. |

## 4. What stays the same

- Every number in an output comes from code, never from the LLM, and every figure keeps its document, page and box.
- The Recommendation section stays empty for a human. The best automated conclusion stays "Eligible subject to conditions".
- Records are append-only and the audit trail is hash-chained.
- Policy thresholds stay in YAML that the bank owns, loaded with `yaml.safe_load`.
