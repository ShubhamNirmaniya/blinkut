#!/bin/bash
# docker compose on the EC2 host, with the secrets read from SSM Parameter Store into the
# environment rather than kept in a file. Usage: bash deploy/aws/compose.sh up -d --build
set -euo pipefail
cd "$(dirname "$0")/../.."
params=$(aws ssm get-parameters-by-path --region "${REGION:-ap-south-1}" --path /blinkut/ \
  --with-decryption --query 'Parameters[].[Name,Value]' --output text)
while IFS=$'\t' read -r name value; do
  export "${name##*/}=$value"
done <<<"$params"
exec docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.aws.yml "$@"
