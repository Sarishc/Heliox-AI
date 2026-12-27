"""A stopped scheduler (Celery Beat) shows up in the health check, which the outside check alerts on."""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from celery import signals
from fastapi.testclient import TestClient

from app.core import scheduler_liveness as liveness


class Marks:
    """Just enough of Redis: remembers the mark and its lifetime."""

    def __init__(self):
        self.kept = {}

    def set(self, key, value, ex):
        self.kept[key] = ex

    def exists(self, key):
        return int(key in self.kept)


@pytest.fixture
def marks(monkeypatch):
    client = Marks()
    monkeypatch.setattr(liveness, "get_redis", lambda: client)
    monkeypatch.setattr(liveness, "_in_beat", False)
    return client


def publish():
    signals.after_task_publish.send(sender="any.task", headers={}, body=(), exchange="", routing_key="celery")


def test_beat_marks_itself_alive_when_it_starts_and_on_every_publish(marks):
    signals.beat_init.send(sender=None)
    assert marks.kept == {liveness.KEY: liveness.SILENT_AFTER_SECONDS}
    marks.kept.clear()
    publish()
    assert liveness.scheduler_is_alive(marks)


def test_a_job_published_by_the_api_or_a_worker_says_nothing_about_beat(marks):
    publish()
    assert not liveness.scheduler_is_alive(marks)


def test_beat_keeps_publishing_when_redis_refuses_the_mark(monkeypatch):
    broken = MagicMock()
    broken.set.side_effect = ConnectionError("down")
    monkeypatch.setattr(liveness, "get_redis", lambda: broken)
    monkeypatch.setattr(liveness, "_in_beat", True)
    publish()
    broken.set.assert_called_once()


def test_beat_publishes_often_enough_for_the_mark_to_last():
    from app.celery_app import celery_app

    every_five_minutes = celery_app.conf.beat_schedule["integration-syncs"]["schedule"]
    assert every_five_minutes.minute == set(range(0, 60, 5))
    assert len(every_five_minutes.hour) == 24
    assert liveness.SILENT_AFTER_SECONDS >= 3 * 5 * 60


@pytest.mark.parametrize("alive, status, overall", [(True, "ok", "healthy"), (False, "degraded", "degraded")])
def test_health_names_a_stopped_scheduler_without_restarting_the_api(marks, alive, status, overall):
    from app.main import app

    if alive:
        marks.set(liveness.KEY, "1", ex=1)
    redis = MagicMock()
    redis.exists.side_effect = marks.exists
    redis.incr.return_value = 1
    worker = MagicMock()
    worker.control.inspect.return_value.active.return_value = {"worker": []}
    with (
        patch("app.api.routes.health.get_redis", return_value=redis),
        patch("app.api.routes.health.check_db_connection", return_value=True),
        patch("app.core.rate_limit.require_redis", return_value=redis),
        patch("app.celery_app.celery_app", worker),
    ):
        response = TestClient(app).get("/api/v1/health")
    assert response.status_code == 200  # a 503 would make the host restart a healthy API
    assert response.json()["checks"]["scheduler"] == {"status": status}
    assert response.json()["checks"]["celery"] == {"status": "ok"}
    assert response.json()["status"] == overall


def test_the_migration_script_never_prints_the_database_password():
    script = Path(__file__).parents[1] / "scripts" / "migrate.py"

    result = subprocess.run(
        [sys.executable, str(script), "--current"],
        env={**os.environ, "ENV": "dev", "DATABASE_URL": "postgresql+psycopg2://app:hunter2@127.0.0.1:9/heliox"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1
    assert "127.0.0.1:9/heliox" in result.stdout
    assert "hunter2" not in result.stdout + result.stderr
