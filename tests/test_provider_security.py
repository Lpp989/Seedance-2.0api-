from __future__ import annotations

import unittest

import httpx
from pydantic import ValidationError

from app.core.safe_url import safe_connection_probe, validate_provider_url
from app.providers.mapping_schema import DeclarativeProviderMapping


async def public_dns(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"]


class ProviderURLSecurityTests(unittest.IsolatedAsyncioTestCase):
    async def test_blocks_loopback_private_metadata_and_dns_rebinding(self):
        urls = [
            "https://127.0.0.1", "https://[::1]", "https://10.0.0.1",
            "https://169.254.169.254/latest/meta-data", "https://metadata.google.internal",
        ]
        for url in urls:
            with self.subTest(url=url), self.assertRaises(ValueError):
                await validate_provider_url(url, public_dns)

        async def private_dns(_host: str, _port: int) -> list[str]:
            return ["192.168.1.20"]

        with self.assertRaises(ValueError):
            await validate_provider_url("https://public-looking.example", private_dns)

    async def test_allows_public_https_and_revalidates_redirect(self):
        self.assertEqual("https://example.com/api", await validate_provider_url("https://EXAMPLE.com/api/", public_dns))

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"location": "https://127.0.0.1/private"})

        with self.assertRaises(ValueError):
            await safe_connection_probe(
                "https://example.com", "not-logged", resolver=public_dns,
                transport=httpx.MockTransport(handler),
            )


class DeclarativeMappingSecurityTests(unittest.TestCase):
    def valid_mapping(self) -> dict:
        return {
            "auth": {"kind": "bearer"},
            "create": {"method": "POST", "path": "/tasks", "body": {"prompt": "{{prompt}}"}},
            "query": {"method": "GET", "path": "/tasks/{{upstream_task_id}}"},
            "response": {"task_id_path": "data.id", "status_path": "data.status"},
        }

    def test_rejects_unknown_fields_code_env_tls_bypass_and_unbounded_retry(self):
        mutations = [
            {"unknown": True},
            {"verify_tls": False},
            {"create": {"method": "POST", "path": "/tasks", "body": {"x": "{{env.SECRET}}"}}},
            {"create": {"method": "POST", "path": "/tasks", "body": {"x": "eval(payload)"}}},
            {"create": {"method": "POST", "path": "/tasks", "max_retries": 999}},
            {"create": {"method": "POST", "path": "/tasks", "body": {"api_key": "plaintext"}}},
        ]
        for mutation in mutations:
            candidate = self.valid_mapping()
            candidate.update(mutation)
            with self.subTest(mutation=mutation), self.assertRaises(ValidationError):
                DeclarativeProviderMapping.model_validate(candidate)
