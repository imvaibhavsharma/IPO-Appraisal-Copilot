# AWS deployment plan (USD 100 budget) · draft

To write: ECS Fargate (api, worker) or a single EC2 instance, RDS PostgreSQL
(db.t4g.micro), S3 (KMS, versioning, object lock for audit exports), SQS + DLQ,
Bedrock, CloudWatch. Include a cost-per-IPO estimate (pages x OCR price + LLM
tokens x price) and what is scaled down for the prototype.
