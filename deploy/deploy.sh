#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
docker compose -f deploy/compose.yml up -d --build
