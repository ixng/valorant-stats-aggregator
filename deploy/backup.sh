#!/usr/bin/env bash
# Dump the database, prove the file reads back, then copy it off the server.
set -euo pipefail
umask 077

folder="${BACKUP_DIR:-/var/backups/valstats}"
file="$folder/valstats-$(date -u +%Y%m%dT%H%M%SZ).dump"

# Named .partial until it is checked, so a broken dump never looks finished.
pg_dump -Fc "${BACKUP_DATABASE:-valstats}" -f "$file.partial"
pg_restore -f /dev/null "$file.partial"
mv "$file.partial" "$file"

if [[ -n "${BACKUP_BUCKET:-}" ]]; then
    aws s3 cp "$file" "s3://$BACKUP_BUCKET/pg/"
else
    echo "BACKUP_BUCKET is not set, so this backup is only on this machine"
fi

# Only reached if everything above worked.
find "$folder" -name 'valstats-*.dump' -mtime +7 -delete
echo "backed up to $file"