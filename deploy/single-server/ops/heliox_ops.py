#!/usr/bin/env python3
"""Backups and monitoring for Heliox on one server. Needs only Python, curl, openssl and PostgreSQL's tools.

    run               check every five minutes and back up every day (what the container does)
    backup            back up now
    check             check now; exits 1 if something is wrong
    restore FILE DB   restore a backup into a new database, which must not exist
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKUPS = Path(os.environ.get("BACKUP_DIR", "/backups"))
DATABASE = "heliox"
TRIAL = "heliox_restore_test"
EVERY = int(os.environ.get("CHECK_EVERY_SECONDS") or 300)
STALE = timedelta(hours=26)
CIPHER = ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-pass", "env:BACKUP_PASSPHRASE"]


class Problem(Exception):
    """Something a person has to look at; the message says what."""


def say(message: str) -> None:
    print(f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} {message}", flush=True)


def run(*command: str, stdin=None) -> str:
    done = subprocess.run(command, stdin=stdin, capture_output=True, text=True)
    if done.returncode:
        raise Problem(f"{command[0]} failed: {done.stderr.strip()[-300:]}")
    return done.stdout


def sql(database: str, query: str) -> str:
    return run("psql", "-X", "-At", "-v", "ON_ERROR_STOP=1", "-d", database, "-c", query).strip()


def pipe(first: list, second: list) -> None:
    """first | second, failing if either fails."""
    a = subprocess.Popen(first, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    b = subprocess.run(second, stdin=a.stdout, capture_output=True, text=True)
    a.stdout.close()
    problem = a.stderr.read().decode()
    if a.wait() or b.returncode:
        raise Problem(f"{first[0]} | {second[0]} failed: {(problem + b.stderr).strip()[-300:]}")


# ── Backups ────────────────────────────────────────────────────────────────────


def newest() -> Path | None:
    return max(BACKUPS.glob("heliox-*.dump.enc"), default=None)


def age(backup: Path) -> timedelta:
    made = datetime.strptime(backup.name, "heliox-%Y%m%dT%H%M%SZ.dump.enc").replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - made


def restore(backup: Path, database: str) -> None:
    run("createdb", "--template=template0", database)  # fails if it exists: nothing is ever overwritten
    pipe([*CIPHER, "-d", "-in", str(backup)], ["pg_restore", "-d", database, "--exit-on-error", "--no-owner"])


def contents(database: str) -> dict:
    """Rows per table."""
    names = sql(database, "select tablename from pg_tables where schemaname = 'public' order by 1").splitlines()
    counts = " union all ".join(f"select '{name}', count(*) from public.\"{name}\"" for name in names)
    return dict(line.split("|") for line in sql(database, counts).splitlines()) if names else {}


def prove(backup: Path) -> str:
    """Restore the backup next to the live database, look at it, and remove it again."""
    run("dropdb", "--if-exists", TRIAL)
    try:
        restore(backup, TRIAL)
        restored, live = contents(TRIAL), contents(DATABASE)
        if not restored:
            raise Problem(f"{backup.name} is empty")
        if set(restored) != set(live):
            raise Problem(f"{backup.name} lacks tables: {', '.join(sorted(set(live) - set(restored)))}")
        # People keep working meanwhile, so counts may move on; a table can't have been empty a minute ago
        lost = [name for name, rows in live.items() if int(rows) > 100 and restored[name] == "0"]
        if lost:
            raise Problem(f"{backup.name} has no rows for: {', '.join(sorted(lost))}")
        return f"{len(restored)} tables, {sum(map(int, restored.values()))} rows"
    finally:
        run("dropdb", "--if-exists", TRIAL)


def copy_away(backup: Path) -> None:
    url = os.environ["BACKUP_S3_URL"].rstrip("/")
    region = os.environ.get("BACKUP_S3_REGION") or "us-east-1"
    # The key goes in on stdin: other processes can read a command line
    config = f'user = "{os.environ["BACKUP_S3_KEY"]}:{os.environ["BACKUP_S3_SECRET"]}"\n'
    command = ["curl", "--config", "-", "--fail-with-body", "-sS", "--retry", "3", "--max-time", "1800"]
    command += ["--aws-sigv4", f"aws:amz:{region}:s3", "-H", "x-amz-content-sha256: UNSIGNED-PAYLOAD"]
    command += ["--upload-file", str(backup), f"{url}/{backup.name}"]
    done = subprocess.run(command, input=config, capture_output=True, text=True)
    if done.returncode:
        reason = re.search(r"<Code>(.*?)</Code>", done.stdout)
        detail = f"{done.stderr.strip()[-200:]} {reason.group(1) if reason else ''}".strip()
        raise Problem(f"copying {backup.name} off the server failed: {detail}")


def back_up() -> None:
    name = f"heliox-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.dump.enc"
    unfinished = BACKUPS / f"{name}.unfinished"
    try:
        pipe(["pg_dump", "-Fc", "-d", DATABASE], [*CIPHER, "-salt", "-out", str(unfinished)])
        found = prove(unfinished)
        backup = unfinished.rename(BACKUPS / name)
    finally:
        unfinished.unlink(missing_ok=True)
    say(f"backup {name}: {backup.stat().st_size:,} bytes, restored to prove it: {found}")
    if os.environ.get("BACKUP_S3_URL"):
        copy_away(backup)
        say(f"copied {name} off the server")
    keep = timedelta(days=int(os.environ.get("BACKUP_KEEP_DAYS") or 14))
    for old in BACKUPS.glob("heliox-*.dump.enc"):
        if old != backup and age(old) > keep:
            old.unlink()


# ── Monitoring ─────────────────────────────────────────────────────────────────


def fetch(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def check_web() -> None:
    status, body = fetch("http://web:3000/login")
    if status != 200 or "heliox" not in body.lower():
        raise Problem(f"the sign-in page answers {status}")


def check_services() -> None:
    status, body = fetch("http://api:8000/api/v1/health")
    broken = [name for name, check in json.loads(body)["checks"].items() if check["status"] != "ok"]
    if status != 200 or broken:
        raise Problem(f"not working: {', '.join(broken) or f'API answers {status}'}")


def check_disk() -> None:
    disk = shutil.disk_usage(BACKUPS)
    if disk.free < disk.total * 0.15:
        raise Problem(f"the disk is {100 - disk.free * 100 // disk.total}% full")


def check_backup() -> None:
    backup = newest()
    if backup is None:
        raise Problem("there is no backup")
    if age(backup) > STALE:
        raise Problem(f"the last good backup is {age(backup).total_seconds() / 3600:.0f} hours old")


CHECKS = {"web app": check_web, "services": check_services, "disk": check_disk, "backup": check_backup}


def problems() -> list:
    found = []
    for name, check in CHECKS.items():
        try:
            check()
        except Problem as problem:
            found.append(f"{name}: {problem}")
        except (OSError, ValueError, KeyError) as error:
            found.append(f"{name}: no usable answer ({type(error).__name__})")
    return found


def send(url: str, body: bytes, kind: str = "text/plain") -> None:
    try:
        urllib.request.urlopen(urllib.request.Request(url, body, {"Content-Type": kind}), timeout=20).close()
    except (OSError, ValueError) as error:
        say(f"an alert could not be sent: {type(error).__name__}")  # not the address: it works like a password


def heartbeat(found: list) -> None:
    url = os.environ.get("HEARTBEAT_URL", "").rstrip("/")
    if url:
        send(url + ("/fail" if found else ""), "\n".join(found).encode())


def tell_slack(text: str) -> None:
    url = os.environ.get("ALERT_SLACK_WEBHOOK_URL")
    if url:
        send(url, json.dumps({"text": text}).encode(), "application/json")


def main_loop() -> None:
    for name, value in {"HEARTBEAT_URL": "alerts", "BACKUP_S3_URL": "copies of backups off this server"}.items():
        if not os.environ.get(name):
            say(f"WARNING: {name} is not set, so there are no {value}")
    hour = int(os.environ.get("BACKUP_HOUR_UTC") or 3)
    failed_before, told, backup_problem, tried = False, False, None, None
    while True:
        now = datetime.now(timezone.utc)
        backup = newest()
        due = backup is None or age(backup) > STALE or (now.hour == hour and age(backup) > timedelta(hours=2))
        # After a failure, try again an hour later
        if (due or backup_problem) and (tried is None or now - tried > timedelta(hours=1)):
            tried = now
            try:
                back_up()
                backup_problem = None
            except (Problem, OSError) as problem:
                backup_problem = f"backup: {problem}"
        found = problems() + ([backup_problem] if backup_problem else [])
        for line in found:
            say(f"PROBLEM {line}")
        # Twice in a row, so that a restart or an update doesn't wake anyone
        failing = bool(found) and (failed_before or bool(backup_problem))
        heartbeat(found if failing else [])
        if failing != told:
            tell_slack("Heliox needs attention:\n" + "\n".join(found) if failing else "Heliox is working again.")
            told = failing
        failed_before = bool(found)
        time.sleep(EVERY)


def main(arguments: list) -> int:
    match arguments:
        case ["run"]:
            main_loop()
        case ["backup"]:
            back_up()
        case ["check"]:
            found = problems()
            print("\n".join(found) or "Everything works.")
            return 1 if found else 0
        case ["restore", backup, database] if database.replace("_", "").isalnum() and database != DATABASE:
            restore(BACKUPS / Path(backup).name, database)
            print(f"Restored into {database}: {len(contents(database))} tables")
        case _:
            print(__doc__)
            return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Problem as problem:
        sys.exit(f"FAILED: {problem}")
