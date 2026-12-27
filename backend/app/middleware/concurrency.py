"""
Keeps the number of requests in progress below the number of database connections.

A request holds its connection from the first query until its answer is sent. With more requests than
connections, the ones waiting for a connection take the threads that the others need to finish, and the
whole API stops until the pool gives up 30 seconds later. Here the extra requests wait their turn instead,
without holding anything.
"""

import asyncio

from starlette.responses import JSONResponse

from app.core.db import MAX_OVERFLOW, POOL_SIZE

# The rest is for what isn't counted here: live event streams, readiness checks and background work
MAX_IN_PROGRESS = POOL_SIZE + MAX_OVERFLOW - 10
MAX_WAIT_SECONDS = 15

# Health checks must answer when the API is full. An event stream stays open for hours, without a connection.
UNCOUNTED_PATHS = {
    "/health",
    "/health/db",
    "/ready",
    "/readiness",
    "/liveness",
    "/metrics",
    "/api/v1/events/stream",
}


class ConcurrencyLimitMiddleware:
    """Plain ASGI, so a place is given back only after the request's database session is closed."""

    def __init__(self, app, limit: int = MAX_IN_PROGRESS, max_wait: float = MAX_WAIT_SECONDS):
        self.app = app
        self.max_wait = max_wait
        self.places = asyncio.Semaphore(limit)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] in UNCOUNTED_PATHS:
            return await self.app(scope, receive, send)
        try:
            await asyncio.wait_for(self.places.acquire(), self.max_wait)
        except asyncio.TimeoutError:
            busy = JSONResponse({"detail": "Heliox is busy. Please try again shortly."}, 503, {"Retry-After": "5"})
            return await busy(scope, receive, send)
        try:
            await self.app(scope, receive, send)
        finally:
            self.places.release()
