#!/usr/bin/env bash
# Copy the otteur database to Cloud Storage. Run nightly by otteur-backup.timer.
# The bucket's lifecycle rule deletes copies after 30 days.
set -euo pipefail

. /etc/default/otteur-backup   # BUCKET=gs://...
DB=/opt/otteur/data/auteur.json
[ -f "$DB" ] || { echo "No database at $DB" >&2; exit 1; }

tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
# Hold the same lock otteur uses, so the copy is never half-written. Take it
# as the otteur user, so the lock file is never created owned by root.
runuser -u otteur -- flock "$DB.lock" cat "$DB" > "$tmp"
gcloud storage cp --quiet "$tmp" "$BUCKET/auteur-$(date -u +%Y-%m-%d).json"
echo "Backed up $(du -h "$tmp" | cut -f1) to $BUCKET"
