#!/usr/bin/env bash
# Runs on the EC2 server, as root: copies the Tonbo PDFs from the bucket's deploy/tonbo/ and loads the frozen demo
# case (backend/scripts/seed_demo.py). Public PDFs and simulated bank files only. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")"
BUCKET="$(sed -n 's/^S3_BUCKET=//p' .env)"
mkdir -p ../../data/raw/tonbo
aws s3 sync "s3://$BUCKET/deploy/tonbo/" ../../data/raw/tonbo/
docker compose exec -T api python scripts/seed_demo.py --data /data
