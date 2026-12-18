#!/usr/bin/env bash
# Runs on the EC2 server, as root, after setup.sh: puts HTTPS on the server itself (no CloudFront, no domain to buy).
# First open ports 80 and 443 in the security group. Safe to run again. Guide: infra/aws/README.md, step 9b.
set -euo pipefail
cd "$(dirname "$0")"
IMDS=http://169.254.169.254/latest
TOKEN="$(curl -sf -m 5 -X PUT "$IMDS/api/token" -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
IP="$(curl -sf -m 5 -H "X-aws-ec2-metadata-token: $TOKEN" "$IMDS/meta-data/public-ipv4")"
NAME="${IP//./-}.sslip.io"                          # a free public name that always points to this IP

sed -i -E '/^(COMPOSE_FILE|HTTP_PORT|SITE_NAME|SITE_IP)=/d' .env
printf 'COMPOSE_FILE=docker-compose.yml:docker-compose.https.yml\nHTTP_PORT=127.0.0.1:8080\nSITE_NAME=%s\nSITE_IP=%s\n' \
  "$NAME" "$IP" >> .env
docker compose up -d

echo "Waiting for the certificates (up to 2 minutes)..."
for url in "https://$NAME" "https://$IP"; do
  code=000
  for _ in $(seq 24); do
    code="$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$url/health" || true)"
    [ "$code" = 401 ] && break
    sleep 5
  done
  if [ "$code" = 401 ]; then echo "READY      $url"; else echo "NOT READY  $url (got $code)"; fi
done
echo "If both are NOT READY: check ports 80 and 443 in the security group, then: docker compose logs --tail 40 https"
