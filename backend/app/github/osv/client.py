"""Dedicated asynchronous HTTP client for Google OSV (api.osv.dev) with bounded retries & timeouts."""

from __future__ import annotations

import asyncio
import logging
import random
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypeVar
from urllib.parse import quote

import httpx

from app.github.exceptions import OsvUpstreamError

logger = logging.getLogger("raiha.github.osv")

_T = TypeVar("_T")
_DEFAULT_OSV_BASE_URL = "https://api.osv.dev/v1"
_MAX_OSV_BATCH_SIZE = 1000
_SAFE_OSV_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{1,127}$")


@dataclass(frozen=True, slots=True)
class OsvBatchQueryItem:
    """Single exact package+version entry sent inside POST /v1/querybatch."""

    ecosystem: str
    package_name: str
    version: str

    def to_payload(self) -> dict[str, Any]:
        return {
            "package": {
                "name": self.package_name,
                "ecosystem": self.ecosystem,
            },
            "version": self.version,
        }


class AsyncOsvClient:
    """Connection-reusing async OSV API client enforcing bounds, timeouts, and retries."""

    def __init__(
        self,
        *,
        api_base_url: str = _DEFAULT_OSV_BASE_URL,
        connect_timeout_seconds: float = 5.0,
        request_timeout_seconds: float = 15.0,
        http_max_retries: int = 3,
        http_retry_base_seconds: float = 0.5,
        http_retry_max_sleep_seconds: float = 10.0,
        max_response_bytes: int = 2_097_152,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        cleaned_url = api_base_url.strip().rstrip("/")
        if not cleaned_url.lower().startswith("https://"):
            raise ValueError("OSV API base URL must use HTTPS.")
        self.api_base_url = cleaned_url
        self.timeout = httpx.Timeout(
            connect=connect_timeout_seconds,
            read=request_timeout_seconds,
            write=request_timeout_seconds,
            pool=connect_timeout_seconds,
        )
        self.http_max_retries = max(0, int(http_max_retries))
        self.http_retry_base_seconds = max(0.01, float(http_retry_base_seconds))
        self.http_retry_max_sleep_seconds = max(0.1, float(http_retry_max_sleep_seconds))
        self.max_response_bytes = max(16_384, int(max_response_bytes))
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            kwargs: dict[str, Any] = {
                "timeout": self.timeout,
                "follow_redirects": False,
                "limits": httpx.Limits(max_connections=20, max_keepalive_connections=10),
                "headers": {
                    "Accept": "application/json",
                    "User-Agent": "RAIHA-OSV-Scanner/1.0",
                },
            }
            if self._transport is not None:
                kwargs["transport"] = self._transport
            self._client = httpx.AsyncClient(**kwargs)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def __aenter__(self) -> "AsyncOsvClient":
        await self._get_client()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.aclose()

    @staticmethod
    def _parse_retry_after(header_val: str | None) -> int | None:
        if not header_val:
            return None
        try:
            parsed = int(header_val.strip())
            return max(0, parsed)
        except ValueError:
            return None

    async def _run_with_retry(
        self,
        op: Callable[[], Awaitable[_T]],
        *,
        context: str,
    ) -> _T:
        attempt = 0
        while True:
            try:
                return await op()
            except OsvUpstreamError as exc:
                if not exc.retryable or attempt >= self.http_max_retries:
                    raise
                delay = (self.http_retry_base_seconds * (2**attempt)) + random.uniform(
                    0.05, 0.35
                )
                if exc.retry_after_seconds is not None:
                    if exc.retry_after_seconds > self.http_retry_max_sleep_seconds:
                        raise
                    delay = max(delay, float(exc.retry_after_seconds))
                delay = min(self.http_retry_max_sleep_seconds, delay)
                attempt += 1
                logger.warning(
                    "OSV API transient error (%s), retry %d/%d in %.2fs",
                    context,
                    attempt,
                    self.http_max_retries,
                    delay,
                )
                await asyncio.sleep(delay)

    async def _read_bounded_json(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        context: str,
    ) -> dict[str, Any]:
        import json

        async def _once() -> dict[str, Any]:
            client = await self._get_client()
            buf = bytearray()
            try:
                async with client.stream(method, url, json=json_body) as response:
                    status_code = response.status_code
                    if status_code >= 400:
                        retry_after = self._parse_retry_after(
                            response.headers.get("retry-after")
                        )
                        if status_code == 429:
                            raise OsvUpstreamError(
                                "OSV API rate limit exceeded.",
                                status_code=429,
                                code="OSV_RATE_LIMITED",
                                retry_after_seconds=retry_after,
                                retryable=True,
                            )
                        if status_code in (500, 502, 503, 504):
                            raise OsvUpstreamError(
                                f"OSV API temporarily unavailable (status {status_code}).",
                                status_code=503 if status_code == 503 else 502,
                                code="OSV_UNAVAILABLE",
                                retry_after_seconds=retry_after,
                                retryable=True,
                            )
                        raise OsvUpstreamError(
                            f"OSV API rejected request (status {status_code}).",
                            status_code=502,
                            code="OSV_REQUEST_REJECTED",
                            retryable=False,
                        )

                    content_len_raw = response.headers.get("content-length")
                    if content_len_raw and content_len_raw.isdigit():
                        if int(content_len_raw) > self.max_response_bytes:
                            raise OsvUpstreamError(
                                "OSV API response exceeded maximum size limit.",
                                status_code=502,
                                code="OSV_RESPONSE_TOO_LARGE",
                                retryable=False,
                            )

                    async for chunk in response.aiter_bytes(chunk_size=16_384):
                        if len(buf) + len(chunk) > self.max_response_bytes:
                            raise OsvUpstreamError(
                                "OSV API response exceeded maximum size limit.",
                                status_code=502,
                                code="OSV_RESPONSE_TOO_LARGE",
                                retryable=False,
                            )
                        buf.extend(chunk)
            except OsvUpstreamError:
                raise
            except httpx.TimeoutException as exc:
                raise OsvUpstreamError(
                    "Timed out waiting for OSV API response.",
                    status_code=504,
                    code="OSV_TIMEOUT",
                    retryable=True,
                ) from exc
            except httpx.HTTPError as exc:
                raise OsvUpstreamError(
                    "Unable to reach OSV API.",
                    status_code=503,
                    code="OSV_CONNECTION_ERROR",
                    retryable=True,
                ) from exc

            try:
                parsed = json.loads(buf.decode("utf-8", errors="strict"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise OsvUpstreamError(
                    "OSV API returned invalid JSON payload.",
                    status_code=502,
                    code="OSV_MALFORMED_RESPONSE",
                    retryable=False,
                ) from exc
            finally:
                buf.clear()

            if not isinstance(parsed, dict):
                raise OsvUpstreamError(
                    "OSV API returned unexpected JSON structure.",
                    status_code=502,
                    code="OSV_MALFORMED_RESPONSE",
                    retryable=False,
                )
            return parsed

        return await self._run_with_retry(_once, context=context)

    async def query_batch(
        self, queries: list[OsvBatchQueryItem]
    ) -> list[list[dict[str, Any]]]:
        """Execute POST /v1/querybatch for 1..1000 exact package/version queries."""
        if not queries:
            return []
        if len(queries) > _MAX_OSV_BATCH_SIZE:
            raise ValueError(
                f"OSV querybatch supports at most {_MAX_OSV_BATCH_SIZE} queries per call."
            )

        payload = {"queries": [q.to_payload() for q in queries]}
        data = await self._read_bounded_json(
            "POST",
            f"{self.api_base_url}/querybatch",
            json_body=payload,
            context="/v1/querybatch",
        )

        raw_results = data.get("results")
        if not isinstance(raw_results, list) or len(raw_results) != len(queries):
            raise OsvUpstreamError(
                "OSV querybatch response length or shape did not match submitted queries.",
                status_code=502,
                code="OSV_MALFORMED_RESPONSE",
                retryable=False,
            )

        out: list[list[dict[str, Any]]] = []
        for entry in raw_results:
            if not isinstance(entry, dict):
                raise OsvUpstreamError(
                    "Malformed result item inside OSV querybatch response.",
                    status_code=502,
                    code="OSV_MALFORMED_RESPONSE",
                    retryable=False,
                )
            vulns = entry.get("vulns")
            if vulns is None:
                out.append([])
            elif isinstance(vulns, list):
                valid_vulns = [v for v in vulns if isinstance(v, dict) and v.get("id")]
                if len(valid_vulns) != len(vulns):
                    raise OsvUpstreamError(
                        "Malformed vulnerability object inside OSV querybatch response.",
                        status_code=502,
                        code="OSV_MALFORMED_RESPONSE",
                        retryable=False,
                    )
                out.append(valid_vulns)
            else:
                raise OsvUpstreamError(
                    "Invalid 'vulns' list inside OSV querybatch response.",
                    status_code=502,
                    code="OSV_MALFORMED_RESPONSE",
                    retryable=False,
                )
        return out

    async def get_vulnerability(self, osv_id: str) -> dict[str, Any]:
        """Fetch full OSV advisory details via GET /v1/vulns/{id}."""
        cleaned_id = osv_id.strip()
        if not _SAFE_OSV_ID_RE.fullmatch(cleaned_id):
            raise OsvUpstreamError(
                "Invalid OSV advisory identifier requested.",
                status_code=400,
                code="OSV_INVALID_ADVISORY_ID",
                retryable=False,
            )
        encoded = quote(cleaned_id, safe="")
        data = await self._read_bounded_json(
            "GET",
            f"{self.api_base_url}/vulns/{encoded}",
            context=f"/v1/vulns/{cleaned_id}",
        )
        if not data.get("id"):
            raise OsvUpstreamError(
                "OSV advisory payload missing 'id'.",
                status_code=502,
                code="OSV_MALFORMED_RESPONSE",
                retryable=False,
            )
        return data
