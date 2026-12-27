# Heliox on one server

Runs all of Heliox on a single Linux server with Docker: web app, API, worker, scheduler, PostgreSQL, Redis, HTTPS, daily
backups and monitoring. Meant for a pilot with a few customers. One server is a single point of failure: if it breaks,
Heliox is down until you restore it elsewhere.

**Status:** tested on a Mac in an ARM Linux virtual machine on 2026-12-26, about 900 MB of memory in use when idle. Not yet run on a
public server.

## What you need

- A server with 2 cores, 4 GB of memory or more and 40 GB of disk, ARM or x86, with Ubuntu 24.04. Oracle Cloud's free
  "Ampere" server fits (2 cores and 12 GB when checked in December 2026).
- An address that points at it. Without a domain, `203-0-113-7.sslip.io` (your server's IP address, with dashes) works for free.
- A mailbox or mail service to send from. Gmail works with an app password, up to about 500 messages a day.

## First start

1. Open TCP ports 80 and 443 in the provider's firewall. Oracle's Ubuntu also blocks them on the server itself:

   ```bash
   sudo iptables -I INPUT 5 -p tcp -m multiport --dports 80,443 -j ACCEPT && sudo netfilter-persistent save
   ```

2. Install Docker ([instructions](https://docs.docker.com/engine/install/ubuntu/)) and clone this repository.
3. Create the settings:

   ```bash
   cd deploy/single-server && ./setup.sh app.example.com
   ```

4. Edit `.env`: your name and address for the legal pages, email, alerts, and the bucket for backups. **Store a copy of the
   file in a password manager.** Without it, backups can't be opened.
5. Start it. The first build takes about 10 minutes.

   ```bash
   docker compose up -d --build
   ```

6. Check it, and see that the first backup was made:

   ```bash
   docker compose exec ops python3 /usr/local/bin/heliox_ops.py check
   ```

Then sign up at your address and go through section 6 of the [checklist](../../docs/DEPLOYMENT_CHECKLIST.md). Also fail one
sign-in from your phone and look at the keys in Redis: `rl:ip:` must show your phone's public address, not one that
starts with `172.30.57`. Otherwise Heliox sees all visitors as one.

## Alerts

The `ops` service checks the sign-in page, database, Redis, worker, scheduler, disk space and age of the last backup every
five minutes.

- **`HEARTBEAT_URL`:** make a check at [healthchecks.io](https://healthchecks.io) with a period of 5 minutes and a grace time of
  10, and paste its ping address. You get an email when something fails twice in a row, and also when the whole server is
  gone. **Set this one:** nothing on the server can tell you that the server is down.
- **`ALERT_SLACK_WEBHOOK_URL`:** the same problems in Slack.
- Your address can break while everything inside works, for example through DNS or the certificate. Add a free uptime
  monitor on `https://YOUR-ADDRESS/login`.

## Backups

Every day at `BACKUP_HOUR_UTC` the database is dumped, encrypted, **restored into a trial database to prove that it works**, and
copied to your bucket. The server keeps `BACKUP_KEEP_DAYS` days.

- **Set the bucket.** Until then, backups are on the same disk as the database. On Oracle: create a bucket and a "customer
  secret key", then use `https://NAMESPACE.compat.objectstorage.REGION.oraclecloud.com/BUCKET`.
- **Delete old copies.** Give the bucket a rule that deletes files after 30 days. The privacy notice promises that.
- Uploaded report files aren't in the backup. They can be made again from the data.

To restore, stop what writes, restore into a new database, and swap the names. The damaged database stays as `heliox_old`.

```bash
docker compose stop web api worker beat
docker compose exec ops ls /backups
docker compose exec ops python3 /usr/local/bin/heliox_ops.py restore FILE heliox_new
docker compose stop ops
docker compose exec postgres psql -U heliox -d postgres -c 'ALTER DATABASE heliox RENAME TO heliox_old' -c 'ALTER DATABASE heliox_new RENAME TO heliox'
docker compose up -d
```

On a new server: put your saved `.env` in place first, run `docker compose up -d ops`, and copy the file from the bucket in with
`docker compose cp FILE ops:/backups/`.

## Updating

```bash
docker compose exec ops python3 /usr/local/bin/heliox_ops.py backup
git pull
SECURITY_UPDATES_DATE=$(date +%F) docker compose build --pull
docker compose up -d
```

The site is away for up to a minute. To go back, read [RELEASE_RUNBOOK.md](../../docs/RELEASE_RUNBOOK.md) first. Set `VERSION` to a
new value before each build to keep the earlier images.
