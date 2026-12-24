#!/usr/bin/env bash
# Prove that a backup restores: dump SOURCE_DB, restore it into a new database, and compare every table.
# Reads SOURCE_DB only. Needs pg_dump/psql for the server's version, and the usual PGHOST, PGPORT, PGUSER, PGPASSWORD.
# Pause writes to SOURCE_DB first, or tables that change during the drill show up as different.
# Usage: scripts/restore-drill.sh SOURCE_DB NEW_DB
set -euo pipefail
source_db=${1:?Usage: $0 SOURCE_DB NEW_DB}
new_db=${2:?Usage: $0 SOURCE_DB NEW_DB}
work=$(mktemp -d)
trap 'rm -r "$work"' EXIT

# One line per table: name, rows, hash of the contents
contents() {
  psql -X -d "$1" -At -v ON_ERROR_STOP=1 -c "select format(
      'select %L, count(*), coalesce(md5(string_agg(t::text, '''' order by t::text)), ''-'') from public.%I t;',
      tablename, tablename) from pg_tables where schemaname = 'public' order by tablename" |
    psql -X -d "$1" -At -v ON_ERROR_STOP=1
}

pg_dump -d "$source_db" -F c -f "$work/backup.dump"
createdb "$new_db" # fails if it exists: the drill never writes to a database it didn't create
pg_restore -d "$new_db" --exit-on-error --no-owner "$work/backup.dump"

contents "$source_db" > "$work/source"
contents "$new_db" > "$work/restored"
if ! diff "$work/source" "$work/restored"; then
  echo "FAILED: the tables above differ (lines with < are the source)" >&2
  exit 1
fi
echo "OK: $(wc -l < "$work/source" | tr -d ' ') tables and $(awk -F'|' '{n += $2} END {print n}' "$work/source") rows restored identically into $new_db"
echo "Schema version: $(psql -X -d "$new_db" -Atc 'select version_num from alembic_version')"
