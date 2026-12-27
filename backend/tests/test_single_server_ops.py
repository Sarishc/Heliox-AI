"""deploy/single-server/ops: a backup counts only once it was restored, and a person hears about what breaks."""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SOURCE = Path(__file__).parents[2] / "deploy" / "single-server" / "ops" / "heliox_ops.py"


@pytest.fixture
def ops(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("heliox_ops", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "BACKUPS", tmp_path)
    for name in ("BACKUP_S3_URL", "HEARTBEAT_URL", "ALERT_SLACK_WEBHOOK_URL", "BACKUP_KEEP_DAYS"):
        monkeypatch.delenv(name, raising=False)
    return module


def _file(ops, hours_old):
    made = datetime.now(timezone.utc) - timedelta(hours=hours_old)
    path = ops.BACKUPS / f"heliox-{made:%Y%m%dT%H%M%SZ}.dump.enc"
    path.write_text("x")
    return path


def _dump(ops, monkeypatch, proof):
    monkeypatch.setattr(ops, "pipe", lambda first, second: Path(second[-1]).write_text("dump"))
    monkeypatch.setattr(ops, "prove", proof)


def test_a_backup_that_does_not_restore_is_not_kept(ops, monkeypatch):
    def broken(_):
        raise ops.Problem("lacks tables")

    old = _file(ops, 30)
    _dump(ops, monkeypatch, broken)
    with pytest.raises(ops.Problem):
        ops.back_up()
    assert list(ops.BACKUPS.iterdir()) == [old]
    with pytest.raises(ops.Problem, match="30 hours old"):
        ops.check_backup()


def test_old_backups_go_only_after_a_good_one(ops, monkeypatch):
    expired, kept = _file(ops, 15 * 24), _file(ops, 24)
    _dump(ops, monkeypatch, lambda _: "fine")
    ops.back_up()
    assert not expired.exists() and kept.exists() and ops.age(ops.newest()) < timedelta(minutes=1)
    ops.check_backup()


@pytest.mark.parametrize(
    "restored, live, complaint",
    [
        ({}, {}, "empty"),
        ({"teams": "1"}, {"teams": "1", "jobs": "5"}, "lacks tables: jobs"),
        ({"jobs": "0"}, {"jobs": "500"}, "no rows for: jobs"),
    ],
)
def test_finds_what_a_restored_copy_lacks(ops, monkeypatch, restored, live, complaint):
    commands = []
    monkeypatch.setattr(ops, "run", lambda *command, **_: commands.append(command) or "")
    monkeypatch.setattr(ops, "restore", lambda *_: None)
    monkeypatch.setattr(ops, "contents", lambda database: restored if database == ops.TRIAL else live)
    with pytest.raises(ops.Problem, match=complaint):
        ops.prove(Path("heliox-x"))
    assert commands[-1] == ("dropdb", "--if-exists", ops.TRIAL), "the trial copy never stays behind"


def test_every_check_runs_and_an_unreachable_service_is_a_problem(ops, monkeypatch):
    def unreachable(_):
        raise ConnectionRefusedError

    monkeypatch.setattr(ops, "fetch", unreachable)
    monkeypatch.setattr(ops, "check_disk", lambda: None)
    found = ops.problems()
    assert [line.split(":")[0] for line in found if not line.startswith("disk")] == ["web app", "services", "backup"]


def test_names_the_stopped_service(ops, monkeypatch):
    body = '{"checks": {"database": {"status": "ok"}, "scheduler": {"status": "stopped"}}}'
    monkeypatch.setattr(ops, "fetch", lambda _: (200, body))
    with pytest.raises(ops.Problem, match="not working: scheduler$"):
        ops.check_services()


def test_never_restores_over_the_live_database(ops, monkeypatch):
    monkeypatch.setattr(ops, "restore", lambda *_: pytest.fail("restored"))
    assert ops.main(["restore", "heliox-x.dump.enc", "heliox"]) == 2
