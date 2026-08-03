from __future__ import annotations

from fastapi import Request

from app.api.errors import APIError


async def enforce_rate_limit(
    request: Request, scope: str, identity: str, limit: int, window_seconds: int
) -> None:
    key = f"rate:{scope}:{identity}"
    client = request.app.state.redis.client
    ttl = window_seconds
    if hasattr(client, "eval"):
        count, ttl = await client.eval(
            "local n=redis.call('INCR',KEYS[1]); "
            "if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end; "
            "return {n,redis.call('TTL',KEYS[1])}",
            1,
            key,
            window_seconds,
        )
        count = int(count)
        ttl = max(int(ttl), 1)
    else:
        count = int(await client.incr(key))
        if count == 1:
            await client.expire(key, window_seconds)
    if count > limit:
        raise APIError(
            429,
            "rate_limit_exceeded",
            "请求过于频繁，请稍后再试。",
            details={"scope": scope, "retry_after_seconds": ttl},
        )
