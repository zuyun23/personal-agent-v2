#!/bin/bash
# Saves the whole database to a file, and removes the files older than two weeks.
#
#   scripts/backup.sh                          to ~/backups/ and the name of this folder
#   BACKUP_DIR=/elsewhere scripts/backup.sh
#
# Made to be run every day by cron. A file gets its name only when it could be read through to
# its end, and old ones go only after that: a day that fails takes nothing away.
set -euo pipefail
cd "$(dirname "$0")/.."

FOLDER=${BACKUP_DIR:-$HOME/backups/$(basename "$PWD")}
KEEP_DAYS=${KEEP_DAYS:-14}
# A full disk would stop the database, which is worse than a day without a copy.
LEAVE_FREE_MB=1024

say() { echo "$(date -Is) $*"; }

mkdir -p -m 700 "$FOLDER"
free=$(df -Pm "$FOLDER" | awk 'NR==2 {print $4}')
[ "$free" -ge "$LEAVE_FREE_MB" ] || { say "not saved: only $free MB free"; exit 1; }

name=agent-$(date -u +%Y%m%dT%H%M%SZ).dump
part=$FOLDER/.$name.part
trap '[ $? = 0 ] || say "not saved"; rm -f "$part"' EXIT
umask 077
docker compose exec -T db pg_dump -U agent -Fc --no-owner agent < /dev/null > "$part"
docker compose exec -T db pg_restore -f /dev/null < "$part"
mv "$part" "$FOLDER/$name"
find "$FOLDER" -maxdepth 1 -name 'agent-*.dump' -mtime "+$KEEP_DAYS" -delete
say "saved $name, $(du -h "$FOLDER/$name" | cut -f1)"
