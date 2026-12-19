"""Reusable async GitHub REST & App OAuth client backed by httpx with TLS & ETag/rate-limit handling."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import random
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from app.github.exceptions import (
    GitHubBlobTooLargeError,
    GitHubEmptyRepositoryError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubReconnectRequiredError,
    GitHubResourceNotFoundError,
    GitHubUpstreamError,
)

logger = logging.getLogger("raiha.github.client")

_GITHUB_TOKEN_RE = re.compile(
    r"(?:gh[pousr]_[A-Za-z0-9_]{8,}|github_pat_[A-Za-z0-9_]{8,})"
)
_AUTH_HEADER_RE = re.compile(r"(?i)\b(bearer|token|basic)\s+[A-Za-z0-9._~+/=-]{6,}")
_API_VERSION = "2022-11-28"
_MAX_ETAG_ENTRIES = 128


def redact_github_secrets(text: str) -> str:
    """Scrub GitHub personal/app tokens and HTTP Authorization credentials from text."""
    if not text:
        return ""
    scrubbed = _GITHUB_TOKEN_RE.sub("[REDACTED_GITHUB_TOKEN]", text)
    return _AUTH_HEADER_RE.sub(r"\1 [REDACTED]", scrubbed)


@dataclass(frozen=True)
class GitHubTokenExchangeResult:
    access_token: str
    refresh_token: str | None
    expires_in: int | None
    refresh_token_expires_in: int | None
    scope: str
    token_type: str


@dataclass(frozen=True)
class GitHubUserProfile:
    github_user_id: int
    github_username: str
    avatar_url: str | None


@dataclass(frozen=True)
class GitHubInstallationInfo:
    installation_id: int
    permissions: dict[str, Any]
    repository_selection: str | None


@dataclass(frozen=True)
class GitHubRemoteRepoRecord:
    github_repo_id: int
    full_name: str
    owner_login: str
    name: str
    description: str | None
    html_url: str
    default_branch: str
    is_private: bool
    primary_language: str | None
    visibility: str


@dataclass(frozen=True)
class GitHubBranchHead:
    branch: str
    commit_sha: str
    tree_sha: str


@dataclass(frozen=True)
class GitHubTreeEntry:
    path: str
    mode: str
    entry_type: str
    sha: str
    size: int | None


@dataclass(frozen=True)
class GitHubTreeResult:
    sha: str
    truncated: bool
    entries: list[GitHubTreeEntry]


@dataclass(frozen=True)
class GitHubBlobResult:
    sha: str
    content_bytes: bytes


class _BoundedETagCache:
    """Thread-safe/lightweight LRU ETag cache keyed by SHA-256(token) + URL."""

    def __init__(self, max_entries: int = _MAX_ETAG_ENTRIES) -> None:
        self._max = max_entries
        self._store: OrderedDict[str, tuple[str, Any]] = OrderedDict()

    @staticmethod
    def _key(token: str, url: str) -> str:
        tok_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
        return f"{tok_hash}:{url}"

    def get(self, token: str, url: str) -> tuple[str, Any] | None:
        key = self._key(token, url)
        entry = self._store.get(key)
        if entry is not None:
            self._store.move_to_end(key)
        return entry

    def set(self, token: str, url: str, etag: str, payload: Any) -> None:
        key = self._key(token, url)
        self._store[key] = (etag, payload)
        self._store.move_to_end(key)
        while len(self._store) > self._max:
            self._store.popitem(last=False)


class AsyncGitHubClient:
    """Strictly HTTPS async GitHub REST + App token client."""

    def __init__(
        self,
        *,
        api_base_url: str = "https://api.github.com",
        oauth_base_url: str = "https://github.com",
        timeout_seconds: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
        http_max_retries: int = 3,
        http_retry_base_seconds: float = 0.4,
        http_retry_max_sleep_seconds: float = 8.0,
    ) -> None:
        clean_api = api_base_url.rstrip("/")
        clean_oauth = oauth_base_url.rstrip("/")
        if not clean_api.lower().startswith("https://") or not clean_oauth.lower().startswith("https://"):
            raise ValueError("GitHub base URLs must strictly use HTTPS.")
        self.api_base_url = clean_api
        self.oauth_base_url = clean_oauth
        self.timeout_seconds = timeout_seconds
        self._transport = transport
        self.http_max_retries = max(0, int(http_max_retries))
        self.http_retry_base_seconds = max(0.01, float(http_retry_base_seconds))
        self.http_retry_max_sleep_seconds = max(0.05, float(http_retry_max_sleep_seconds))
        self._etag_cache = _BoundedETagCache()

    async def _run_with_http_retry(
        self,
        op_factory,
        *,
        context: str,
    ):
        for attempt in range(self.http_max_retries + 1):
            try:
                return await op_factory()
            except GitHubRateLimitError as exc:
                if (
                    attempt >= self.http_max_retries
                    or exc.retry_after_seconds is None
                    or exc.retry_after_seconds > 10
                ):
                    raise
                delay = min(
                    self.http_retry_max_sleep_seconds,
                    max(
                        float(exc.retry_after_seconds),
                        self.http_retry_base_seconds * (2**attempt),
                    )
                    * random.uniform(0.85, 1.25),
                )
                logger.info(
                    "GitHub rate limit short retry (context=%s, attempt=%d/%d, delay=%.2fs)",
                    context,
                    attempt + 1,
                    self.http_max_retries,
                    delay,
                )
                await asyncio.sleep(delay)
            except GitHubUpstreamError as exc:
                retryable = exc.code in (
                    "GITHUB_TIMEOUT",
                    "GITHUB_CONNECTION_ERROR",
                ) or exc.status_code in (500, 502, 503, 504)
                if not retryable or attempt >= self.http_max_retries:
                    raise
                delay = min(
                    self.http_retry_max_sleep_seconds,
                    self.http_retry_base_seconds
                    * (2**attempt)
                    * random.uniform(0.5, 1.5),
                )
                logger.info(
                    "GitHub transient error retry (context=%s, code=%s, attempt=%d/%d, delay=%.2fs)",
                    context,
                    exc.code,
                    attempt + 1,
                    self.http_max_retries,
                    delay,
                )
                await asyncio.sleep(delay)

    def _new_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            verify=True,
            timeout=httpx.Timeout(self.timeout_seconds),
            follow_redirects=False,
            transport=self._transport,
        )

    @staticmethod
    def _parse_retry_after(headers: httpx.Headers) -> int | None:
        retry_raw = headers.get("retry-after")
        if retry_raw and retry_raw.isdigit():
            return max(1, int(retry_raw))
        reset_raw = headers.get("x-ratelimit-reset")
        if reset_raw and reset_raw.isdigit():
            delta = int(reset_raw) - int(time.time())
            return max(1, delta) if delta > 0 else 1
        return None

    def _raise_for_api_error(self, response: httpx.Response, *, context: str) -> None:
        status_code = response.status_code
        retry_after = self._parse_retry_after(response.headers)
        remaining = response.headers.get("x-ratelimit-remaining")

        body_message = ""
        try:
            payload = response.json()
            if isinstance(payload, dict):
                raw_msg = str(payload.get("message") or "")
                body_message = redact_github_secrets(raw_msg)
        except Exception:
            body_message = ""

        lower_msg = body_message.lower()
        logger.warning(
            "GitHub API request failed (context=%s, status=%d, remaining=%s)",
            context,
            status_code,
            remaining or "unknown",
        )

        if status_code == 401:
            raise GitHubReconnectRequiredError()

        if status_code == 429 or (
            status_code == 403
            and (
                remaining == "0"
                or "rate limit" in lower_msg
                or "secondary rate limit" in lower_msg
                or response.headers.get("retry-after") is not None
            )
        ):
            raise GitHubRateLimitError(
                "GitHub API rate limit reached. Please wait before retrying.",
                retry_after_seconds=retry_after,
            )

        if status_code == 403:
            raise GitHubPermissionError(
                "GitHub authorization does not allow access to this resource."
            )

        if status_code == 404:
            raise GitHubResourceNotFoundError()

        if status_code == 409:
            if "empty" in lower_msg:
                raise GitHubEmptyRepositoryError()
            raise GitHubUpstreamError(
                "GitHub reported a repository state conflict (409 Conflict).",
                status_code=409,
                code="GITHUB_CONFLICT",
            )

        if status_code == 422:
            raise GitHubUpstreamError(
                "GitHub rejected the request parameters (422 Unprocessable Entity).",
                status_code=422,
                code="GITHUB_VALIDATION_ERROR",
            )

        if status_code >= 500:
            raise GitHubUpstreamError(
                f"GitHub upstream service error (status {status_code}).",
                status_code=502,
            )

        raise GitHubUpstreamError(
            f"Unexpected GitHub API response (status {status_code}).",
            status_code=502,
        )

    async def _get_json(
        self,
        path: str,
        *,
        access_token: str,
        params: dict[str, Any] | None = None,
        use_etag: bool = True,
    ) -> tuple[Any, httpx.Headers]:
        url = f"{self.api_base_url}{path}"
        req = httpx.Request("GET", url, params=params)
        cache_key_url = str(req.url)

        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {access_token}",
            "X-GitHub-Api-Version": _API_VERSION,
            "User-Agent": "RAIHA-GitHub-Intelligence/1.0",
        }
        cached = self._etag_cache.get(access_token, cache_key_url) if use_etag else None
        if cached is not None:
            headers["If-None-Match"] = cached[0]

        async def _once() -> tuple[Any, httpx.Headers]:
            try:
                async with self._new_client() as client:
                    response = await client.get(url, params=params, headers=headers)
            except httpx.TimeoutException as exc:
                raise GitHubUpstreamError(
                    "Timed out communicating with GitHub API.",
                    status_code=504,
                    code="GITHUB_TIMEOUT",
                ) from exc
            except httpx.HTTPError as exc:
                raise GitHubUpstreamError(
                    "Unable to reach GitHub API.",
                    status_code=503,
                    code="GITHUB_CONNECTION_ERROR",
                ) from exc

            if response.status_code == 304 and cached is not None:
                return cached[1], response.headers

            if response.status_code >= 400:
                self._raise_for_api_error(response, context=path)

            data = response.json()
            etag = response.headers.get("etag")
            if use_etag and etag:
                self._etag_cache.set(access_token, cache_key_url, etag, data)
            return data, response.headers

        return await self._run_with_http_retry(_once, context=path)

    async def exchange_code_for_tokens(
        self,
        *,
        client_id: str,
        client_secret: str,
        code: str,
        redirect_uri: str,
        code_verifier: str | None = None,
    ) -> GitHubTokenExchangeResult:
        payload: dict[str, str] = {
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "redirect_uri": redirect_uri,
        }
        if code_verifier:
            payload["code_verifier"] = code_verifier

        return await self._post_oauth_token(payload)

    async def refresh_user_access_token(
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
    ) -> GitHubTokenExchangeResult:
        return await self._post_oauth_token(
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            }
        )

    async def _post_oauth_token(self, payload: dict[str, str]) -> GitHubTokenExchangeResult:
        url = f"{self.oauth_base_url}/login/oauth/access_token"
        headers = {
            "Accept": "application/json",
            "User-Agent": "RAIHA-GitHub-Intelligence/1.0",
        }
        try:
            async with self._new_client() as client:
                response = await client.post(url, data=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise GitHubUpstreamError(
                "Timed out exchanging authorization code with GitHub.",
                status_code=504,
                code="GITHUB_TIMEOUT",
            ) from exc
        except httpx.HTTPError as exc:
            raise GitHubUpstreamError(
                "Unable to connect to GitHub OAuth endpoint.",
                status_code=503,
                code="GITHUB_CONNECTION_ERROR",
            ) from exc

        if response.status_code >= 400:
            self._raise_for_api_error(response, context="/login/oauth/access_token")

        data = response.json()
        if not isinstance(data, dict) or data.get("error") or not data.get("access_token"):
            err_code = str((data or {}).get("error") or "oauth_exchange_failed")
            logger.warning("GitHub OAuth token exchange returned error=%s", redact_github_secrets(err_code))
            if err_code in {"bad_refresh_token", "bad_verification_code", "expired_token"}:
                raise GitHubReconnectRequiredError()
            raise GitHubUpstreamError(
                "GitHub authorization exchange failed.",
                status_code=502,
                code="GITHUB_OAUTH_EXCHANGE_FAILED",
            )

        return GitHubTokenExchangeResult(
            access_token=str(data["access_token"]),
            refresh_token=str(data["refresh_token"]) if data.get("refresh_token") else None,
            expires_in=int(data["expires_in"]) if data.get("expires_in") is not None else None,
            refresh_token_expires_in=(
                int(data["refresh_token_expires_in"])
                if data.get("refresh_token_expires_in") is not None
                else None
            ),
            scope=str(data.get("scope") or ""),
            token_type=str(data.get("token_type") or "bearer"),
        )

    async def revoke_user_token(
        self,
        *,
        client_id: str,
        client_secret: str,
        access_token: str,
    ) -> bool:
        """Best-effort revocation via DELETE /applications/{client_id}/token."""
        url = f"{self.api_base_url}/applications/{client_id}/token"
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": _API_VERSION,
            "User-Agent": "RAIHA-GitHub-Intelligence/1.0",
        }
        try:
            async with self._new_client() as client:
                response = await client.request(
                    "DELETE",
                    url,
                    headers=headers,
                    auth=(client_id, client_secret),
                    json={"access_token": access_token},
                )
            return response.status_code in (204, 404, 422)
        except httpx.HTTPError as exc:
            logger.warning(
                "GitHub token revocation request encountered transport failure: %s",
                redact_github_secrets(type(exc).__name__),
            )
            return False

    async def get_authenticated_user(self, *, access_token: str) -> GitHubUserProfile:
        data, _ = await self._get_json("/user", access_token=access_token, use_etag=False)
        if not isinstance(data, dict) or "id" not in data or "login" not in data:
            raise GitHubUpstreamError("Invalid user profile returned by GitHub API.")
        return GitHubUserProfile(
            github_user_id=int(data["id"]),
            github_username=str(data["login"]),
            avatar_url=str(data["avatar_url"]) if data.get("avatar_url") else None,
        )

    async def list_user_installations(
        self, *, access_token: str
    ) -> list[GitHubInstallationInfo]:
        installations: list[GitHubInstallationInfo] = []
        page = 1
        while page <= 10:
            data, headers = await self._get_json(
                "/user/installations",
                access_token=access_token,
                params={"per_page": 100, "page": page},
            )
            batch = data.get("installations", []) if isinstance(data, dict) else []
            for item in batch:
                if not isinstance(item, dict) or "id" not in item:
                    continue
                installations.append(
                    GitHubInstallationInfo(
                        installation_id=int(item["id"]),
                        permissions=dict(item.get("permissions") or {}),
                        repository_selection=(
                            str(item["repository_selection"])
                            if item.get("repository_selection")
                            else None
                        ),
                    )
                )
            link_header = headers.get("link", "")
            if 'rel="next"' not in link_header or not batch:
                break
            page += 1
        return installations

    @staticmethod
    def _parse_repo_item(raw: dict[str, Any]) -> GitHubRemoteRepoRecord:
        full_name = str(raw["full_name"])
        owner_obj = raw.get("owner") or {}
        owner_login = str(owner_obj.get("login") or full_name.split("/", 1)[0])
        is_private = bool(raw.get("private", False))
        visibility = str(raw.get("visibility") or ("private" if is_private else "public"))
        return GitHubRemoteRepoRecord(
            github_repo_id=int(raw["id"]),
            full_name=full_name,
            owner_login=owner_login,
            name=str(raw.get("name") or full_name.split("/", 1)[-1]),
            description=str(raw["description"]) if raw.get("description") else None,
            html_url=str(raw["html_url"]),
            default_branch=str(raw.get("default_branch") or "main"),
            is_private=is_private,
            primary_language=str(raw["language"]) if raw.get("language") else None,
            visibility=visibility,
        )

    async def list_installation_repositories(
        self, *, access_token: str, installation_id: int, max_pages: int = 10
    ) -> list[GitHubRemoteRepoRecord]:
        repos: list[GitHubRemoteRepoRecord] = []
        page = 1
        while page <= max_pages:
            data, headers = await self._get_json(
                f"/user/installations/{installation_id}/repositories",
                access_token=access_token,
                params={"per_page": 100, "page": page},
            )
            batch = data.get("repositories", []) if isinstance(data, dict) else []
            for raw in batch:
                if isinstance(raw, dict) and "id" in raw and "full_name" in raw:
                    repos.append(self._parse_repo_item(raw))
            link_header = headers.get("link", "")
            if 'rel="next"' not in link_header or not batch:
                break
            page += 1
        return repos

    async def get_repository(
        self, *, access_token: str, full_name: str
    ) -> GitHubRemoteRepoRecord:
        owner, repo = full_name.split("/", 1)
        data, _ = await self._get_json(
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}",
            access_token=access_token,
            use_etag=False,
        )
        if not isinstance(data, dict) or "id" not in data:
            raise GitHubUpstreamError("Invalid repository payload returned by GitHub API.")
        return self._parse_repo_item(data)

    async def get_branch_head(
        self, *, access_token: str, full_name: str, branch: str
    ) -> GitHubBranchHead:
        owner, repo = full_name.split("/", 1)
        encoded_branch = quote(branch, safe="")
        data, _ = await self._get_json(
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/branches/{encoded_branch}",
            access_token=access_token,
            use_etag=True,
        )
        commit_obj = data.get("commit") if isinstance(data, dict) else None
        commit_inner = commit_obj.get("commit") if isinstance(commit_obj, dict) else None
        tree_obj = commit_inner.get("tree") if isinstance(commit_inner, dict) else None
        commit_sha = commit_obj.get("sha") if isinstance(commit_obj, dict) else None
        tree_sha = tree_obj.get("sha") if isinstance(tree_obj, dict) else None
        if not commit_sha or not tree_sha:
            raise GitHubUpstreamError("Invalid branch metadata returned by GitHub API.")
        return GitHubBranchHead(
            branch=str(data.get("name") or branch),
            commit_sha=str(commit_sha),
            tree_sha=str(tree_sha),
        )

    async def get_git_tree(
        self,
        *,
        access_token: str,
        full_name: str,
        tree_sha: str,
        recursive: bool = True,
    ) -> GitHubTreeResult:
        owner, repo = full_name.split("/", 1)
        params = {"recursive": "1"} if recursive else None
        data, _ = await self._get_json(
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/git/trees/{quote(tree_sha, safe='')}",
            access_token=access_token,
            params=params,
            use_etag=True,
        )
        if not isinstance(data, dict) or "tree" not in data:
            raise GitHubUpstreamError("Invalid Git tree payload returned by GitHub API.")

        raw_entries = data.get("tree") or []
        entries: list[GitHubTreeEntry] = []
        for item in raw_entries:
            if not isinstance(item, dict):
                continue
            path = item.get("path")
            mode = item.get("mode")
            entry_type = item.get("type")
            sha = item.get("sha")
            if not path or not mode or not entry_type or not sha:
                continue
            raw_size = item.get("size")
            entries.append(
                GitHubTreeEntry(
                    path=str(path),
                    mode=str(mode),
                    entry_type=str(entry_type),
                    sha=str(sha),
                    size=int(raw_size) if raw_size is not None else None,
                )
            )
        return GitHubTreeResult(
            sha=str(data.get("sha") or tree_sha),
            truncated=bool(data.get("truncated", False)),
            entries=entries,
        )

    async def get_git_blob_bounded(
        self,
        *,
        access_token: str,
        full_name: str,
        blob_sha: str,
        max_file_bytes: int,
    ) -> GitHubBlobResult:
        """Stream GET /git/blobs/{sha} enforcing wire/decoded byte limits with zero ETag caching."""
        owner, repo = full_name.split("/", 1)
        url = (
            f"{self.api_base_url}/repos/{quote(owner, safe='')}/"
            f"{quote(repo, safe='')}/git/blobs/{quote(blob_sha, safe='')}"
        )
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {access_token}",
            "X-GitHub-Api-Version": _API_VERSION,
            "User-Agent": "RAIHA-GitHub-Intelligence/1.0",
        }
        # Account for Base64 4/3 expansion, GitHub 60-char line breaks, and JSON envelope
        max_http_bytes = ((max_file_bytes * 4) // 3) + (max_file_bytes // 45) + 4096

        async def _fetch_blob_once() -> GitHubBlobResult:
            buf = bytearray()
            try:
                async with self._new_client() as client:
                    async with client.stream("GET", url, headers=headers) as response:
                        if response.status_code >= 400:
                            err_buf = bytearray()
                            async for err_chunk in response.aiter_bytes(chunk_size=4096):
                                err_buf.extend(err_chunk[: max(0, 8192 - len(err_buf))])
                                if len(err_buf) >= 8192:
                                    break
                            bounded_resp = httpx.Response(
                                status_code=response.status_code,
                                headers=response.headers,
                                content=bytes(err_buf),
                            )
                            self._raise_for_api_error(bounded_resp, context="/git/blobs")

                        content_len_raw = response.headers.get("content-length")
                        if content_len_raw and content_len_raw.isdigit():
                            if int(content_len_raw) > max_http_bytes:
                                raise GitHubBlobTooLargeError()

                        async for chunk in response.aiter_bytes(chunk_size=16_384):
                            if len(buf) + len(chunk) > max_http_bytes:
                                raise GitHubBlobTooLargeError()
                            buf.extend(chunk)
            except GitHubBlobTooLargeError:
                raise
            except httpx.TimeoutException as exc:
                raise GitHubUpstreamError(
                    "Timed out retrieving GitHub blob.",
                    status_code=504,
                    code="GITHUB_TIMEOUT",
                ) from exc
            except httpx.HTTPError as exc:
                raise GitHubUpstreamError(
                    "Unable to reach GitHub blob API.",
                    status_code=503,
                    code="GITHUB_CONNECTION_ERROR",
                ) from exc

            try:
                payload = json.loads(buf.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise GitHubUpstreamError(
                    "GitHub returned an invalid JSON blob response.",
                    status_code=502,
                    code="GITHUB_INVALID_BLOB",
                ) from exc
            finally:
                buf.clear()

            if not isinstance(payload, dict) or payload.get("encoding") != "base64":
                raise GitHubUpstreamError(
                    "Unsupported Git blob encoding returned by GitHub API.",
                    status_code=502,
                    code="GITHUB_INVALID_BLOB",
                )

            raw_b64 = payload.get("content")
            if not isinstance(raw_b64, str):
                raise GitHubUpstreamError(
                    "Missing base64 content in Git blob payload.",
                    status_code=502,
                    code="GITHUB_INVALID_BLOB",
                )

            try:
                compact_b64 = "".join(raw_b64.split())
                decoded = base64.b64decode(compact_b64, validate=True)
            except Exception as exc:
                raise GitHubUpstreamError(
                    "Malformed base64 content in Git blob response.",
                    status_code=502,
                    code="GITHUB_INVALID_BLOB",
                ) from exc

            if len(decoded) > max_file_bytes:
                raise GitHubBlobTooLargeError()

            return GitHubBlobResult(
                sha=str(payload.get("sha") or blob_sha),
                content_bytes=decoded,
            )

        return await self._run_with_http_retry(_fetch_blob_once, context="/git/blobs")
