#!/usr/bin/env bash
# Runs on the EC2 server (Ubuntu), as root: installs Docker, writes the settings, starts the app. Safe to run again:
# it keeps the database password and the site password it already made. Guide: infra/aws/README.md.
# Usage: bash infra/aws/setup.sh <s3-bucket-name>
set -euo pipefail
cd "$(dirname "$0")"
BUCKET="${1:?usage: setup.sh <s3-bucket-name>}"

echo "== 1/4 Docker"
if ! docker compose version >/dev/null 2>&1; then
  apt-get update -q
  apt-get install -y -q docker.io docker-compose-v2 docker-buildx
fi

echo "== 2/4 Settings"
umask 077
IMDS=http://169.254.169.254/latest                 # the server asks EC2 which region it is in
TOKEN="$(curl -sf -m 5 -X PUT "$IMDS/api/token" -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
REGION="$(curl -sf -m 5 -H "X-aws-ec2-metadata-token: $TOKEN" "$IMDS/meta-data/placement/region")"
if [ ! -f .env ]; then
  printf 'DB_PASSWORD=%s\nSTORAGE_BACKEND=s3\nAWS_REGION=%s\n' "$(openssl rand -hex 24)" "$REGION" > .env
fi
sed -i '/^S3_BUCKET=/d' .env
echo "S3_BUCKET=$BUCKET" >> .env

echo "== 3/4 Site password"
mkdir -p var
if [ ! -s var/htpasswd ]; then
  SITE_PASSWORD="$(openssl rand -hex 8)"
  echo "cipher:$(openssl passwd -apr1 "$SITE_PASSWORD")" > var/htpasswd
  echo "   user: cipher    password: $SITE_PASSWORD    <- write this down, it is not shown again"
fi
chmod 755 var && chmod 644 var/htpasswd            # nginx's worker reads it

echo "== 4/4 Build and start (the first build takes several minutes)"
docker compose up -d --build --wait
docker compose ps
