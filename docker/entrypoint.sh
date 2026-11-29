#!/bin/sh
# billwatch container entry point.
#   - First start with an empty /data volume: seed from the latest published snapshot
#     (set BILLWATCH_SEED=0 to start empty instead).
#   - "watch": run `billwatch fetch` now and then every BILLWATCH_INTERVAL_HOURS.
#   - Anything else is passed to the billwatch command.
set -e

# Seed when the database has no bills (not only when the file is missing: a failed
# seed followed by any command leaves an empty database behind).
if [ "${BILLWATCH_SEED}" = "1" ] && [ "$1" != "seed" ] && [ "$1" != "--help" ]; then
  billwatch seed --if-empty \
    || echo "Seeding failed. Continuing; the next start will try again." >&2
fi

if [ "$1" = "watch" ]; then
  shift
  while true; do
    echo "$(date -u +%FT%TZ) billwatch fetch" >&2
    billwatch fetch "$@" || echo "fetch failed; will try again next interval" >&2
    sleep "$(( ${BILLWATCH_INTERVAL_HOURS} * 3600 ))"
  done
fi

exec billwatch "$@"
