# Heliox Backup & Restore Guide

## Overview

Heliox uses PostgreSQL for primary data and Redis for cache/sessions. This guide covers backup and restore procedures.

## PostgreSQL Backup

### Automated Backups (RDS)

The Terraform in this repository keeps automated backups for 7 days, with point-in-time recovery inside that window. On
another host, check what it keeps: nothing in Heliox makes backups by itself.

Take a manual snapshot before major changes.

### Manual Backup

```bash
# Full database dump
pg_dump -h $DB_HOST -U $DB_USER -d heliox -F c -f heliox_$(date +%Y%m%d).dump

# Schema only
pg_dump -h $DB_HOST -U $DB_USER -d heliox -s -f heliox_schema.sql

# Data only (for migration)
pg_dump -h $DB_HOST -U $DB_USER -d heliox -a -F c -f heliox_data.dump
```

### Restore

Restore into a **new** database, check it, then point `DATABASE_URL` at it. The damaged database stays as it was until you
are sure.

```bash
createdb -h $DB_HOST -U $DB_USER heliox_restored
pg_restore -h $DB_HOST -U $DB_USER -d heliox_restored --exit-on-error --no-owner heliox_YYYYMMDD.dump
```

Keep `INTEGRATIONS_ENCRYPTION_KEY` with your secrets, apart from the backups. Without the same key, saved cloud
connections can't be read after a restore and have to be connected again.

### Drill

`scripts/restore-drill.sh SOURCE_DB NEW_DB` dumps a database, restores it into a new one, and compares the rows and contents
of every table. It only reads the source.

| Date | Where | Result |
|---|---|---|
| 2026-12-24 | Local test database, PostgreSQL 15, schema 048 | 58 tables, 1,128 rows identical in under 2 seconds. The app ran on the restored copy |

**No drill on production has been recorded yet.** Do one before the first customer, and note how long it takes.

## Redis Backup

### RDB Snapshot

```bash
# Trigger save
redis-cli BGSAVE

# Copy RDB file (location: redis data dir)
cp /var/lib/redis/dump.rdb backup/dump_$(date +%Y%m%d).rdb
```

### Restore Redis

```bash
# Stop Redis, replace dump.rdb, restart
redis-cli SHUTDOWN NOSAVE
cp backup/dump_YYYYMMDD.rdb /var/lib/redis/dump.rdb
redis-server
```

## Pre-Restore Checklist

- [ ] Notify stakeholders of restore window
- [ ] Stop API and worker services
- [ ] Backup current state (in case rollback needed)
- [ ] Verify restore target (new DB or overwrite)

## Post-Restore Verification

```bash
# Check row counts
psql -d heliox -c "SELECT 'teams' as tbl, count(*) FROM teams UNION ALL SELECT 'cost_snapshots', count(*) FROM cost_snapshots;"

# Smoke test API: checks the database and Redis too (/health only says that the process runs)
curl --fail https://YOUR_APP_HOST/api/v1/health
```
