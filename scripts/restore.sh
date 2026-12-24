#!/bin/bash
# Brings back what backup.sh saved.
#
#   scripts/restore.sh FILE              only tries it, and says how it differs from now
#   scripts/restore.sh FILE --replace    puts it in the place of what is there now
#
# Both fill a second database first, so a broken file changes nothing. What was there before
# stays in the database server under another name, until you remove it.
set -euo pipefail

usage() { sed -n '4,5s/^# *//p' "$0" >&2; exit 1; }
[ $# = 1 ] || { [ $# = 2 ] && [ "$2" = --replace ]; } || usage
[ -r "$1" ] || { echo "Cannot read $1" >&2; exit 1; }
file=$(realpath "$1")
cd "$(dirname "$0")/.."

NEW=agent_restore
# Nothing here may take the answer typed below, so the input is always given.
sql() {
  docker compose exec -T -e PGOPTIONS="-c client_min_messages=warning" db \
    psql -U agent -v ON_ERROR_STOP=1 -qtA -d "$1" -c "$2" < /dev/null
}
counts() {
  sql "$1" "select tablename || ' ' || (xpath('/row/n/text()', query_to_xml(
    format('select count(*) as n from public.%I', tablename), false, true, '')))[1]
    from pg_tables where schemaname = 'public' order by tablename collate \"C\""
}

stopped=
leave() {
  sql postgres "drop database if exists $NEW with (force)" || true
  [ -z "$stopped" ] || docker compose up -d app
}
trap leave EXIT

sql postgres "drop database if exists $NEW with (force)"
sql postgres "create database $NEW"
docker compose exec -T db pg_restore -U agent -d "$NEW" --no-owner --exit-on-error < "$file"
echo "The file is whole. Rows that differ (table, now, in the file; - is no such table):"
differ=$(LC_ALL=C join -a1 -a2 -e- -o 0,1.2,2.2 <(counts agent) <(counts $NEW) | awk '$2 != $3')
echo "${differ:-none}"
[ "${2:-}" = --replace ] || exit 0

read -r -p "Put it in the place of what is there now? Type yes: " answer || true
[ "$answer" = yes ] || { echo "Nothing changed."; exit 1; }

# Phones remember the number of the last notice they showed, and a receipt on a screen is undone
# by its number. A number used since the file was made must not come to mean something else.
sql $NEW "select setval(format('%I.%I', schemaname, sequencename)::regclass,
  coalesce(last_value, start_value) + 100000) from pg_sequences where schemaname = 'public'" > /dev/null

before=agent_before_$(date -u +%Y%m%dt%H%M%S)
stopped=yes
docker compose stop app
# Both names change, or neither.
sql postgres "alter database agent rename to $before; alter database $NEW rename to agent"
echo "What was there before is in $before. When it is not needed any more:"
echo "  docker compose exec db dropdb -U agent $before"
docker compose up -d --wait app
stopped=
