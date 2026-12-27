#!/bin/bash
# Run as root on the EC2 host. Installs Docker, fetches the code and starts every service.
# Usage: SITE_ADDRESS=host BRANCH=name bash bootstrap.sh
set -euo pipefail
: "${SITE_ADDRESS:?}" "${BRANCH:?}"
REPO=https://github.com/ShubhamNirmaniya/blinkut.git
APP=/opt/blinkut
COMPOSE_VERSION=v2.40.3
BUILDX_VERSION=v0.30.1

dnf install -y -q docker git
systemctl enable --now docker

plugins=/usr/local/lib/docker/cli-plugins
mkdir -p "$plugins"
curl -fsSL -o "$plugins/docker-compose" \
  "https://github.com/docker/compose/releases/download/$COMPOSE_VERSION/docker-compose-linux-x86_64"
curl -fsSL -o "$plugins/docker-buildx" \
  "https://github.com/docker/buildx/releases/download/$BUILDX_VERSION/buildx-$BUILDX_VERSION.linux-amd64"
chmod +x "$plugins"/*

[ -d "$APP/.git" ] || git clone -q --branch "$BRANCH" "$REPO" "$APP"

# Settings only. Secrets stay in SSM Parameter Store; compose.sh reads them.
if [ ! -f "$APP/deploy/.env" ]; then
  cat > "$APP/deploy/.env" <<ENV
EVAL_SETUP_ENABLED=true
SITE_ADDRESS=$SITE_ADDRESS
AWS_REGION=ap-south-1
SQS_ENDPOINT_URL=
AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
ENV
fi

bash "$APP/deploy/aws/compose.sh" up -d --build
