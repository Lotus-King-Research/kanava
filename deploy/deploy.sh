#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
exec flock /var/lock/kanava-deploy.lock docker compose -f deploy/compose.yml up -d --build
