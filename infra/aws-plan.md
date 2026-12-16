# AWS deployment plan

This plan is for the hackathon finale's AWS sandbox, region **ap-south-1 (Mumbai)**, with a budget of **USD 100**. AWS credits are a finale perk, not the bank's platform: the bank works on Microsoft and does not send its data to external AI APIs, so in the bank the same containers run on its own servers or Azure tenant ([decision 0004](../docs/decisions/0004-llm-routing-inside-the-bank.md)). It follows design §11. The prototype runs locally today: Docker Compose with PostgreSQL, the `inline` queue and the `mock`, `groq` (Public documents only), `local` or `none` LLM provider. Nothing in this plan is deployed yet.

All prices below are **estimates** from public AWS list prices. Check them on the AWS pricing pages before quoting them. The volumes come from what we measured on the Tonbo case.

## 1. Services

| Need | Service | Prototype size | Notes |
| --- | --- | --- | --- |
| API | ECS Fargate, 1 task | 0.5 vCPU, 1 GB | Behind an Application Load Balancer. One task is enough for a review team. |
| Workers | ECS Fargate, tasks started per job | 1 vCPU, 3 GB | The Docker image already has LibreOffice and Tesseract. One job per task, so a crashed recalculation never takes the API down. |
| Queue | SQS, with a dead-letter queue | Standard queue | Replaces the `inline` queue. Jobs are already idempotent: a re-run writes new versions and never overwrites. |
| Database | RDS PostgreSQL 16 | db.t4g.micro, 20 GB, single AZ | Alembic migrations already pass on PostgreSQL (`alembic check` is clean). |
| Files | S3 + KMS | One bucket, versioning on | Originals, page images and outputs. Audit exports go under a prefix with Object Lock (compliance mode). Uploads use presigned URLs. |
| LLM | A self-hosted open-weight model (`local`, vLLM or Ollama) in the same VPC; `LLM_PROVIDER=none` if no model server is run; Bedrock only as an optional adapter, Public documents only (global endpoint) | One GPU task, or none | Decision 0004: the bank does not send data to external AI APIs, and its own platform is Microsoft (Azure OpenAI in its tenant). Internal and Confidential documents reach only a model inside the boundary; `groq` and `openai` stay Public-only (enforced in `llm/router.py`). |
| OCR | Amazon Textract | On demand | Scanned pages only. Tesseract stays the fallback. Hindi digits go to the vision model routed as above. |
| Frontend | S3 + CloudFront | Static build | `npm run build` output. |
| Sign-in | Amazon Cognito | User pool with groups | Groups map to the app's roles (Analyst, Reviewer, Approver) and clearance levels. |
| Monitoring | CloudWatch | Logs, metrics, 3 alarms | Alarms: dead-letter queue not empty, job failures, API 5xx. Per-stage timings are already recorded per case. |
| Secrets | Secrets Manager | 2 secrets | Database password and any provider key. Never in the image or in `.env`. |

**Network.** Private subnets for the tasks and RDS. To avoid a NAT gateway (about USD 35 a month on its own), use VPC endpoints for S3 (gateway endpoint, free) and interface endpoints only for what is needed (SQS, Textract, Secrets Manager, CloudWatch Logs; Bedrock only if the optional adapter is used). If interface endpoints cost more than the NAT gateway in the sandbox, take the NAT gateway instead.

## 2. What is scaled down for the prototype

- One API task, no auto scaling, single-AZ database.
- No read replica, no cross-region backup. RDS automated backups for 7 days.
- Workers start per job instead of running all the time.
- One environment. A real rollout would have separate dev, UAT and production accounts.

## 3. Monthly fixed cost (estimate)

| Item | Estimate (USD / month) |
| --- | --- |
| Fargate API task, always on | ~18 |
| Application Load Balancer | ~18 |
| RDS db.t4g.micro + 20 GB storage | ~15 |
| VPC interface endpoints (or NAT gateway) | ~25–35 |
| S3, CloudFront, CloudWatch, Secrets Manager, KMS | ~5 |
| **Total** | **~80–90** |

This fits the USD 100 budget for about one month. To stretch it: stop the API task and the database outside demo hours, which cuts the fixed cost by more than half.

## 4. Cost per IPO (estimate)

**Formula:** scanned pages × Textract price + LLM tokens × the model's price (zero per token for a self-hosted model, which costs its server time instead) + worker run time × Fargate price.

**Volumes measured on Tonbo:**

| Item | Volume per IPO |
| --- | --- |
| Pages processed | ~1,100 (RHP 554, DRHP 537, ads and filings) |
| Scanned pages (OCR) | ~20–30: the Hindi price band ad (6), the scanned anchor letter (7), the scanned NSE bid details (5), a few RHP and DRHP pages, and the bank's scanned policy extract |
| LLM calls | 6 narrative calls (~4,000 tokens in, ~1,200 out each) and ~15 vision calls (~2,400 in, ~1,100 out each) |
| LLM tokens | ~60,000 in, ~25,000 out |
| Worker run time | ~5–7 minutes for a full run (95% of it is parsing and extracting the RHP) |

**Estimate per IPO:**

| Item | How | Estimate (USD) |
| --- | --- | --- |
| Textract | ~30 pages, table analysis on all of them (the dearer option) | < 0.50 |
| LLM | Self-hosted: no per-token charge; ~60k in, ~25k out is a few minutes of GPU time. If the optional Bedrock adapter were used with Claude Opus 5.5 at Anthropic's first-party list price (USD 4 in, USD 20 out per million tokens): ~0.75, up to twice that with thinking tokens | 0 (self-hosted) to ~1.50 (Bedrock) |
| Fargate worker | 1 vCPU, 3 GB for ~10 minutes, including recalculation | < 0.05 |
| **Total** | | **~1–2 per IPO** |

Bedrock prices Claude separately from Anthropic's own API: check the Bedrock pricing page for ap-south-1 before quoting that figure. A GPU task for a self-hosted model is the larger fixed cost and is not in the monthly total above; with `LLM_PROVIDER=none` there is none. A re-run after a reviewer change costs almost nothing: the LLM cache returns the same answer for the same input, and a regenerate alone takes about 3 seconds.

## 5. Deployment steps

1. Build the image (`docker build backend`) and push it to ECR.
2. Create the RDS database and run `alembic upgrade head` from a one-off task.
3. Create the S3 bucket with KMS, versioning and Object Lock, then the SQS queue and dead-letter queue.
4. Register the API and worker task definitions. Environment: `DATABASE_URL`, `STORAGE_BACKEND=s3`, `S3_BUCKET`, `S3_KMS_KEY_ID`, `QUEUE_BACKEND=sqs`, `SQS_QUEUE_URL`, `LLM_PROVIDER=local` with `LOCAL_LLM_BASE_URL` and `LOCAL_LLM_TEXT_MODEL` (or `none`), `AWS_REGION=ap-south-1`, `POLICY_OVERLAY` pointing at the bank's overlay file.
5. Create the Cognito user pool and its groups, then put the frontend build in S3 behind CloudFront.
6. Smoke test: `GET /health`, then load the public Tonbo case and compare its fingerprint with the frozen demo.

The S3 storage backend is already built and tested (`app/core/storage.py`). The code still needed for steps 3–5 is listed in [docs/roadmap.md](../docs/roadmap.md): the SQS queue and worker, and a model server in the VPC (the `local` provider is built).
