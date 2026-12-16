"""Rate limiting and authentication hooks.

* Rate limiting: fixed one-minute window per client IP. Uses Redis when REDIS_URL is set (shared
  across replicas), otherwise an in-process counter.
* Authentication-ready: when API_KEY is set, mutating endpoints require `X-API-Key`. The actor
  name recorded in the audit log comes from `X-Actor` (replace with a real identity provider later).
"""

from __future__ import annotations

import logging
import threading
import time

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

log = logging.getLogger("sentinel.security")


class InMemoryLimiter:
    def __init__(self) -> None:
        self._counts: dict[tuple[str, int], int] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, window: int) -> int:
        with self._lock:
            k = (key, window)
            self._counts[k] = self._counts.get(k, 0) + 1
            if len(self._counts) > 10_000:
                self._counts = {kk: v for kk, v in self._counts.items() if kk[1] >= window - 1}
            return self._counts[k]


class RedisLimiter:
    def __init__(self, url: str) -> None:
        import redis

        self._r = redis.Redis.from_url(url, socket_timeout=0.5)

    def hit(self, key: str, window: int) -> int:
        k = f"sentinel:rl:{key}:{window}"
        pipe = self._r.pipeline()
        pipe.incr(k)
        pipe.expire(k, 120)
        return int(pipe.execute()[0])


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, limit_per_minute: int, redis_url: str | None = None) -> None:
        super().__init__(app)
        self.limit = limit_per_minute
        self.fallback = InMemoryLimiter()
        self.backend = self.fallback
        if redis_url:
            try:
                self.backend = RedisLimiter(redis_url)
            except Exception:  # pragma: no cover
                log.warning("Redis unavailable for rate limiting; using in-memory limiter")

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if self.limit <= 0 or not path.startswith("/api/") or path.endswith("/stream"):
            return await call_next(request)
        client = request.client.host if request.client else "unknown"
        window = int(time.time() // 60)
        try:
            count = self.backend.hit(client, window)
        except Exception:
            count = self.fallback.hit(client, window)
        if count > self.limit:
            retry = 60 - int(time.time() % 60)
            return JSONResponse({"detail": "rate limit exceeded"}, status_code=429,
                                headers={"Retry-After": str(retry)})
        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(self.limit)
        response.headers["X-RateLimit-Remaining"] = str(max(0, self.limit - count))
        return response


def actor_from(x_actor: str | None) -> str:
    if not x_actor:
        return "operator"
    clean = "".join(ch for ch in x_actor if ch.isalnum() or ch in "-_.@")[:64]
    return clean or "operator"
