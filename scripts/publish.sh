#!/bin/sh
# Fetch from APH, build the static site, and deploy it to Cloudflare Pages.
# For cron or launchd on the publishing machine (it must reach APH; see docs/publishing.md).
#
#   ./scripts/publish.sh            # fetch + build + deploy
#   ./scripts/publish.sh --no-fetch # build + deploy only
#
# Needs a .env file next to docker-compose.yml with CLOUDFLARE_API_TOKEN and
# CLOUDFLARE_ACCOUNT_ID (and optionally PAGES_PROJECT). The file is git-ignored.
set -eu
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  echo "Missing .env with CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID." >&2
  exit 1
fi

echo "$(date -u +%FT%TZ) billwatch publish: start"
if [ "${1:-}" != "--no-fetch" ]; then
  docker compose run --rm billwatch fetch
fi
docker compose --profile publish run --rm site
docker compose --profile publish run --rm deploy
echo "$(date -u +%FT%TZ) billwatch publish: done"
