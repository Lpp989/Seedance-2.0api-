from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urljoin, urlsplit

import httpx


Resolver = Callable[[str, int], Awaitable[list[str]]]
BLOCKED_HOSTS = {"localhost", "metadata.google.internal", "metadata.azure.internal"}


def _public_address(value: str) -> bool:
    address = ipaddress.ip_address(value)
    return not (
        address.is_private or address.is_loopback or address.is_link_local
        or address.is_multicast or address.is_reserved or address.is_unspecified
    )


async def resolve_host(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    records = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(record[4][0]) for record in records})


async def validate_provider_url(url: str, resolver: Resolver = resolve_host) -> str:
    parsed = urlsplit(url.strip())
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("base_url 必须是不含用户信息的 HTTPS URL")
    if parsed.query or parsed.fragment:
        raise ValueError("base_url 不能包含查询参数或片段")
    hostname = parsed.hostname.rstrip(".").casefold()
    if hostname in BLOCKED_HOSTS or hostname.endswith(".localhost"):
        raise ValueError("base_url 目标地址不允许访问")
    port = parsed.port or 443
    if port != 443:
        raise ValueError("base_url 只允许 HTTPS 443 端口")
    try:
        addresses = [hostname] if ipaddress.ip_address(hostname) else []
    except ValueError:
        addresses = await resolver(hostname, port)
    if not addresses or any(not _public_address(address) for address in addresses):
        raise ValueError("base_url 解析到非公网地址")
    path = parsed.path.rstrip("/")
    return f"https://{hostname}{path}"


async def safe_connection_probe(
    url: str,
    api_key: str,
    *,
    resolver: Resolver = resolve_host,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bool, str]:
    current = await validate_provider_url(url, resolver)
    timeout = httpx.Timeout(5.0, connect=3.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, transport=transport) as client:
        for _ in range(4):
            response = await client.head(
                current,
                headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            )
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if not location:
                    return False, "上游重定向缺少目标"
                current = await validate_provider_url(urljoin(current + "/", location), resolver)
                continue
            if response.status_code in {401, 403}:
                return False, "连接成功，但凭据未通过鉴权"
            if response.status_code >= 500:
                return False, "上游服务暂时不可用"
            return True, "连接测试通过（未创建任务）"
    return False, "上游重定向次数过多"
