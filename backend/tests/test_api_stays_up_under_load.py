"""More requests than database connections must wait their turn, not stop the whole API."""

import asyncio
import inspect
from unittest.mock import MagicMock, patch

from redis.exceptions import ConnectionError as RedisDown

from app.api.routes.events import _resolve_team_id
from app.auth import deps, team_resolution
from app.core.db import MAX_OVERFLOW, POOL_SIZE
from app.main import app, readiness_check
from app.middleware.concurrency import MAX_IN_PROGRESS, ConcurrencyLimitMiddleware


def _call(limiter, path="/api/v1/me"):
    sent = []

    async def send(message):
        sent.append(message)

    async def run():
        await limiter({"type": "http", "path": path, "method": "GET", "headers": []}, None, send)
        return sent

    return run()


def test_requests_beyond_the_limit_wait_and_are_all_answered():
    running, most = 0, 0

    async def slow_app(scope, receive, send):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.005)
        running -= 1
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def main():
        limiter = ConcurrencyLimitMiddleware(slow_app, limit=3)
        return await asyncio.gather(*[_call(limiter) for _ in range(12)])

    answers = asyncio.run(main())
    assert most == 3
    assert [a[0]["status"] for a in answers] == [200] * 12


def test_a_full_api_says_so_but_still_answers_health_checks():
    async def main():
        release = asyncio.Event()

        async def app_(scope, receive, send):
            if scope["path"] != "/health":
                await release.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})

        limiter = ConcurrencyLimitMiddleware(app_, limit=1, max_wait=0.01)
        first = asyncio.create_task(_call(limiter))
        await asyncio.sleep(0)
        refused, health = await _call(limiter), await _call(limiter, "/health")
        release.set()
        await first
        return refused, health, await _call(limiter)

    refused, health, after = asyncio.run(main())
    assert refused[0]["status"] == 503
    assert (b"retry-after", b"5") in refused[0]["headers"]
    assert health[0]["status"] == 200
    assert after[0]["status"] == 200  # the place was given back


def test_a_failing_request_gives_its_place_back():
    async def broken(scope, receive, send):
        raise RuntimeError("boom")

    async def main():
        limiter = ConcurrencyLimitMiddleware(broken, limit=1, max_wait=0.01)
        for _ in range(3):
            try:
                await _call(limiter)
            except RuntimeError:
                continue
            raise AssertionError("refused instead of tried")

    asyncio.run(main())


def test_the_api_uses_the_limit_and_it_is_below_the_pool():
    assert any(m.cls is ConcurrencyLimitMiddleware for m in app.user_middleware)
    assert MAX_IN_PROGRESS < POOL_SIZE + MAX_OVERFLOW


def test_sign_in_checks_run_off_the_event_loop():
    for check in (
        deps.get_current_user,
        deps.get_current_user_optional,
        team_resolution.verify_team_api_key_or_session,
        team_resolution.get_team_api_key_or_session_optional,
    ):
        assert not inspect.iscoroutinefunction(check), check.__name__


def test_an_open_event_stream_keeps_no_database_connection():
    assert inspect.signature(_resolve_team_id).parameters["db"].default.scope == "function"


def test_readiness_notices_redis_going_down_after_start():
    client = MagicMock()
    client.ping.side_effect = RedisDown()
    with patch("app.main.get_redis", return_value=client), patch("app.main.check_db_connection", return_value=True):
        assert readiness_check().status_code == 503
