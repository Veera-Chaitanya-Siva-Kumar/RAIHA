"""Unit tests for Stage 2B eligibility policy, strict encoding, isolated scanner & verification."""

from __future__ import annotations

import asyncio
import time

import pytest

from app.github.client import GitHubTreeEntry
from app.github.eligibility import (
    evaluate_pre_fetch_eligibility,
    strict_decode_text_bytes,
    validate_raw_git_path,
)
from app.github.exceptions import GitHubSecretRedactionError
from app.github.secret_scanner import IsolatedSecretScannerExecutor, RedactionVerifier


def _hanging_child_worker(conn, _max_line_length: int) -> None:
    """Top-level spawnable worker simulating a C-level regex hang exceeding timeout."""
    conn.send(("ready",))
    conn.recv()
    time.sleep(30.0)


def _leaky_child_worker(conn, _max_line_length: int) -> None:
    """Simulates a buggy scanner returning an unredacted secret to test independent verification."""
    conn.send(("ready",))
    conn.recv()
    conn.send(
        (
            "ok",
            "api_key = '[REDACTED_SECRET:OPENAI_API_KEY]'\nleaked = 'ghp_1234567890abcdefghijklmnopqrstuvwx'",
            [{"rule_id": "openai_api_key", "category": "OPENAI_API_KEY", "line": 1, "confidence": "high"}],
            ["sk-proj-1234567890abcdefghijklmnop"],
        )
    )


def _slow_startup_fast_scan_worker(conn, max_line_length: int) -> None:
    """Simulates cold Windows spawn taking longer than request timeout before becoming ready."""
    from app.github.secret_scanner import _scanner_child_loop

    time.sleep(0.6)
    _scanner_child_loop(conn, max_line_length)


def _startup_hang_child_worker(conn, _max_line_length: int) -> None:
    """Simulates a worker that hangs before completing startup handshake."""
    time.sleep(30.0)


def _startup_crash_child_worker(conn, _max_line_length: int) -> None:
    """Simulates a worker dying before sending readiness handshake."""
    raise RuntimeError("boom during child init")


def _malformed_handshake_child_worker(conn, _max_line_length: int) -> None:
    """Simulates a worker sending an unexpected startup handshake payload."""
    conn.send(("unexpected", 123))
    time.sleep(5.0)


def test_raw_path_validation_and_eligibility_policy():
    # Raw traversal blocked BEFORE normalization
    assert validate_raw_git_path("src/../.env") is None
    assert validate_raw_git_path("/etc/passwd") is None
    assert validate_raw_git_path("src/./app.py") is None
    assert validate_raw_git_path("src\\app.py") is None
    assert validate_raw_git_path("bad\x00.py") is None
    assert validate_raw_git_path("src/app.py") == "src/app.py"

    # Symlink and submodule skipped never fetched
    sym = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path="link-to-secret", mode="120000", entry_type="blob", sha="s1", size=20),
        max_file_bytes=262_144,
    )
    assert sym.eligible is False and sym.is_symlink is True and sym.skip_reason == "symlink"

    sub = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path="vendor/sub", mode="160000", entry_type="commit", sha="s2", size=None),
        max_file_bytes=262_144,
    )
    assert sub.eligible is False and sub.is_submodule is True and sub.skip_reason == "submodule"

    # Sensitive files blocked BEFORE retrieval, while .env.example is allowed
    env_real = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path=".env.production", mode="100644", entry_type="blob", sha="s3", size=128),
        max_file_bytes=262_144,
    )
    assert env_real.eligible is False
    assert env_real.skip_reason == "sensitive_file_policy"
    assert env_real.redaction_status == "blocked"

    pem_file = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path="certs/private.pem", mode="100644", entry_type="blob", sha="s4", size=512),
        max_file_bytes=262_144,
    )
    assert pem_file.eligible is False and pem_file.skip_reason == "sensitive_file_policy"

    env_ex = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path="backend/.env.example", mode="100644", entry_type="blob", sha="s5", size=128),
        max_file_bytes=262_144,
    )
    assert env_ex.eligible is True

    # Manifests prioritized ahead of general source
    pkg = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path="package.json", mode="100644", entry_type="blob", sha="s6", size=128),
        max_file_bytes=262_144,
    )
    src = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path="src/main.py", mode="100644", entry_type="blob", sha="s7", size=128),
        max_file_bytes=262_144,
    )
    assert pkg.priority_tier < src.priority_tier

    # Oversize, lockfile, binary, minified skipped
    assert (
        evaluate_pre_fetch_eligibility(
            GitHubTreeEntry(path="huge.ts", mode="100644", entry_type="blob", sha="s8", size=500_000),
            max_file_bytes=262_144,
        ).skip_reason
        == "oversize"
    )
    # Supported lockfile is prioritized and bounded by max_lockfile_bytes; unsupported lockfiles stay skipped
    pkg_lock = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path="package-lock.json", mode="100644", entry_type="blob", sha="s9", size=5000),
        max_file_bytes=262_144,
        retrieve_lockfiles=True,
        max_lockfile_bytes=1_048_576,
    )
    assert pkg_lock.eligible is True
    assert pkg_lock.is_lockfile is True
    assert pkg_lock.priority_tier == 0
    assert pkg_lock.max_bytes == 1_048_576

    assert (
        evaluate_pre_fetch_eligibility(
            GitHubTreeEntry(path="yarn.lock", mode="100644", entry_type="blob", sha="s9b", size=5000),
            max_file_bytes=262_144,
            retrieve_lockfiles=True,
            max_lockfile_bytes=1_048_576,
        ).skip_reason
        == "lock_file"
    )
    logo_eligible = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path="logo.png", mode="100644", entry_type="blob", sha="s10", size=5000),
        max_file_bytes=262_144,
    )
    assert logo_eligible.eligible is True
    assert logo_eligible.is_binary is True
    assert logo_eligible.priority_tier == 2
    assert (
        evaluate_pre_fetch_eligibility(
            GitHubTreeEntry(path="logo.png", mode="100644", entry_type="blob", sha="s10", size=5000),
            max_file_bytes=262_144,
            retrieve_binary_assets=False,
        ).skip_reason
        == "binary_file"
    )
    assert (
        evaluate_pre_fetch_eligibility(
            GitHubTreeEntry(path="app.min.js", mode="100644", entry_type="blob", sha="s11", size=5000),
            max_file_bytes=262_144,
        ).skip_reason
        == "minified_or_generated"
    )


def test_strict_utf8_and_bom_encoding_rejects_lossy_and_binary():
    ok_utf8 = strict_decode_text_bytes(b"print('hello')\n")
    assert ok_utf8.ok is True and ok_utf8.encoding == "utf-8"

    ok_bom = strict_decode_text_bytes(b"\xef\xbb\xbfkey=value\n")
    assert ok_bom.ok is True and ok_bom.encoding == "utf-8-bom" and ok_bom.text == "key=value\n"

    # Malformed UTF-8 fails closed (NO latin-1 or replace fallback)
    bad_utf8 = strict_decode_text_bytes(b"secret=\xff\xfe\xfd")
    assert bad_utf8.ok is False and bad_utf8.skip_reason == "unsupported_encoding"

    # UTF-16 LE/BE and UTF-32 LE/BE with BOM decode strictly
    utf16_le = strict_decode_text_bytes(b"\xff\xfe" + "print('unicode')".encode("utf-16-le"))
    assert utf16_le.ok is True and utf16_le.encoding == "utf-16-le" and utf16_le.text == "print('unicode')"

    utf16_be = strict_decode_text_bytes(b"\xfe\xff" + "key = 'value'".encode("utf-16-be"))
    assert utf16_be.ok is True and utf16_be.encoding == "utf-16-be" and utf16_be.text == "key = 'value'"

    utf32_le = strict_decode_text_bytes(b"\xff\xfe\x00\x00" + "raiha".encode("utf-32-le"))
    assert utf32_le.ok is True and utf32_le.encoding == "utf-32-le" and utf32_le.text == "raiha"

    utf32_be = strict_decode_text_bytes(b"\x00\x00\xfe\xff" + "raiha".encode("utf-32-be"))
    assert utf32_be.ok is True and utf32_be.encoding == "utf-32-be" and utf32_be.text == "raiha"

    # Corrupt odd-length UTF-16 BOM fails closed
    bad_utf16 = strict_decode_text_bytes(b"\xff\xfe\x61")
    assert bad_utf16.ok is False and bad_utf16.skip_reason == "unsupported_encoding"

    # Disguised binary containing NUL bytes
    nul_bin = strict_decode_text_bytes(b"#!/usr/bin/env python\x00\x01\x02")
    assert nul_bin.ok is False and nul_bin.is_binary is True and nul_bin.skip_reason == "binary_content"


def test_isolated_secret_scanner_redacts_multiple_and_preserves_placeholders():
    sample = "\n".join(
        [
            'GITHUB_PAT = "ghp_AlphaBetaGammaDeltaEpsilon1234567890"',
            'AWS_KEY = "AKIAIOSFODNN7EXAMPL1"',
            'GOOGLE_KEY = "AIzaSyD-1234567890abcdefghijklmnopqrstu"',
            'OPENAI_KEY = "sk-proj-abcdefghijklmnopqrstuvwxyz123456"',
            'ANTHROPIC_KEY = "sk-ant-api03-abcdefghijklmnopqrstuvwxyz123456"',
            'DB_URL = "postgresql+psycopg://raiha:Sup3rS3cretDBPass!@db.internal:5432/raiha"',
            'JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"',
            'API_SECRET = "very_high_entropy_secret_value_998877"',
            'SAFE_PLACEHOLDER = "CHANGE_ME_BEFORE_DEPLOY"',
            "-----BEGIN RSA PRIVATE KEY-----",
            "MIIEowIBAAKCAQEAtestprivatekeybodyline123456",
            "-----END RSA PRIVATE KEY-----",
        ]
    )

    scanner = IsolatedSecretScannerExecutor(timeout_seconds=5.0, max_line_length=16_384)
    try:
        outcome = scanner.scan_and_verify(sample)
        assert outcome.redaction_status == "redacted"
        assert outcome.redactions_count >= 9
        assert "ghp_AlphaBeta" not in outcome.sanitized_text
        assert "AKIAIOSFODNN7EXAMPL1" not in outcome.sanitized_text
        assert "AIzaSyD-" not in outcome.sanitized_text
        assert "sk-proj-" not in outcome.sanitized_text
        assert "sk-ant-" not in outcome.sanitized_text
        assert "Sup3rS3cretDBPass!" not in outcome.sanitized_text
        assert "dBjftJeZ4CVP" not in outcome.sanitized_text
        assert "MIIEowIBAAKCAQEA" not in outcome.sanitized_text
        assert "very_high_entropy_secret_value_998877" not in outcome.sanitized_text
        # Host/safe structure and safe placeholder preserved
        assert "db.internal:5432/raiha" in outcome.sanitized_text
        assert "CHANGE_ME_BEFORE_DEPLOY" in outcome.sanitized_text
        # Diagnostic metadata contains NO secret substrings
        joined_findings = repr([f.to_dict() for f in outcome.findings])
        assert "Sup3rS3cretDBPass!" not in joined_findings
        assert "ghp_AlphaBeta" not in joined_findings
    finally:
        scanner.close()


def test_secret_scanner_avoids_code_syntax_and_uri_placeholder_false_positives():
    sample = "\n".join(
        [
            "# Template URI placeholders in .env.example / README.md must pass safely",
            "MONGO_URI=mongodb+srv://<username>:<password>@cluster0.example.mongodb.net/app",
            "POSTGRES_URI=postgresql://app:${DB_PASSWORD}@localhost:5432/app",
            "JWT_SECRET=your_super_secret_jwt_key_change_in_production",
            "DATABASE_SECRET=my_local_placeholder_jwt_secret_key",
            "# TypeScript & Python code syntax/annotations must NOT be quarantined as secrets",
            "type TokenProvider = () => string | null;",
            "type RefreshHandler = () => Promise<string | null>;",
            "refreshAccessToken: RefreshHandler;",
            "def __init__(self, *, api_key: str | None = None, client = None) -> None:",
            "    self._api_key = api_key",
            "    jwt_secret_key = _BASE_JWT",
            "    jwt_token = settings.jwt_secret_key",
            '    json_payload = {"refresh_token": new_tokens["refresh_token"]}',
            "const schema = { password: { type: String, required: true } };",
            "# Real unquoted .env secret with digits MUST still be redacted",
            "LIVE_UNQUOTED_SECRET=prod_token_9876543210_xyz",
        ]
    )

    scanner = IsolatedSecretScannerExecutor(timeout_seconds=5.0, max_line_length=16_384)
    try:
        outcome = scanner.scan_and_verify(sample)
        assert outcome.redaction_status == "redacted"
        assert outcome.redactions_count == 1
        assert "[REDACTED_SECRET:SECRET_ASSIGNMENT]" in outcome.sanitized_text
        assert "prod_token_9876543210_xyz" not in outcome.sanitized_text
        assert "<password>" in outcome.sanitized_text
        assert "api_key: str | None" in outcome.sanitized_text
        assert "refreshAccessToken: RefreshHandler" in outcome.sanitized_text
        assert "jwt_secret_key = _BASE_JWT" in outcome.sanitized_text

        # Real DB URI credentials MUST still fail closed in independent sweep
        with pytest.raises(GitHubSecretRedactionError):
            RedactionVerifier.verify(
                sanitized_text="DB=postgresql://admin:RealS3cretPass99!@db.internal:5432/prod",
                findings=[],
                transient_secrets=[],
            )
    finally:
        scanner.close()


def test_isolated_scanner_hard_kill_timeout_and_verifier_fail_closed():
    # 1. Hard OS process kill when scanner hangs
    hanging_scanner = IsolatedSecretScannerExecutor(
        timeout_seconds=0.35,
        child_target=_hanging_child_worker,
    )
    try:
        t0 = time.monotonic()
        with pytest.raises(GitHubSecretRedactionError, match="timed out"):
            hanging_scanner.scan_and_verify("print('hello')")
        elapsed = time.monotonic() - t0
        assert elapsed < 3.0
        assert hanging_scanner._proc is None
    finally:
        hanging_scanner.close()

    # 2. Long line rejected before regex execution
    scanner = IsolatedSecretScannerExecutor(timeout_seconds=2.0, max_line_length=100)
    try:
        with pytest.raises(GitHubSecretRedactionError):
            scanner.scan_and_verify("x" * 200)
    finally:
        scanner.close()

    # 3. Independent verifier catches residual leak if Pass 1 misses anything
    leaky_scanner = IsolatedSecretScannerExecutor(
        timeout_seconds=2.0,
        child_target=_leaky_child_worker,
    )
    try:
        with pytest.raises(GitHubSecretRedactionError):
            leaky_scanner.scan_and_verify("dummy")
    finally:
        leaky_scanner.close()

    # 4. Verifier rejects unredacted repeated occurrence in sanitized output
    with pytest.raises(GitHubSecretRedactionError):
        RedactionVerifier.verify(
            sanitized_text="[REDACTED_SECRET:GITHUB_TOKEN] and repeated my_secret_token_9999",
            findings=[{"rule_id": "test", "category": "GITHUB_TOKEN", "line": 1, "confidence": "high"}],
            transient_secrets=["my_secret_token_9999"],
        )


def test_isolated_scanner_startup_handshake_and_failure_cleanup():
    # 1. Slow cold-start > request timeout still succeeds when within startup_timeout_seconds
    slow_boot = IsolatedSecretScannerExecutor(
        timeout_seconds=0.35,
        startup_timeout_seconds=3.0,
        child_target=_slow_startup_fast_scan_worker,
    )
    try:
        outcome = slow_boot.scan_and_verify("print('clean')\n")
        assert outcome.redaction_status == "clean"
        assert slow_boot._proc is not None and slow_boot._proc.is_alive()
    finally:
        slow_boot.close()

    # 2. Startup timeout kills child and closes Pipe endpoints cleanly
    hung_boot = IsolatedSecretScannerExecutor(
        timeout_seconds=2.0,
        startup_timeout_seconds=0.3,
        child_target=_startup_hang_child_worker,
    )
    try:
        t0 = time.monotonic()
        with pytest.raises(GitHubSecretRedactionError, match="startup timed out"):
            hung_boot.scan_and_verify("print('hello')")
        assert time.monotonic() - t0 < 4.0
        assert hung_boot._proc is None
        assert hung_boot._parent_conn is None
    finally:
        hung_boot.close()

    # 3. Child crash during startup fails closed with clean state
    crash_boot = IsolatedSecretScannerExecutor(
        timeout_seconds=2.0,
        startup_timeout_seconds=3.0,
        child_target=_startup_crash_child_worker,
    )
    try:
        with pytest.raises(GitHubSecretRedactionError, match="startup handshake"):
            crash_boot.scan_and_verify("print('hello')")
        assert crash_boot._proc is None
        assert crash_boot._parent_conn is None
    finally:
        crash_boot.close()

    # 4. Malformed handshake fails closed and kills child
    bad_boot = IsolatedSecretScannerExecutor(
        timeout_seconds=2.0,
        startup_timeout_seconds=3.0,
        child_target=_malformed_handshake_child_worker,
    )
    try:
        with pytest.raises(GitHubSecretRedactionError, match="invalid startup handshake"):
            bad_boot.scan_and_verify("print('hello')")
        assert bad_boot._proc is None
        assert bad_boot._parent_conn is None
    finally:
        bad_boot.close()


def test_budget_coordinator_concurrent_release_and_no_double_release():
    from app.github.sync_service import RetrievalBudgetCoordinator

    async def _exercise() -> None:
        budget = RetrievalBudgetCoordinator(max_files=1, max_bytes=100)
        outcomes: list[str] = []

        async def _rejected_worker() -> None:
            res = await budget.reserve_or_wait(40)
            assert res is not None
            try:
                await asyncio.sleep(0.03)
                outcomes.append("rejected")
            finally:
                await res.release()
                await res.release()  # double release must be a safe no-op

        async def _valid_worker() -> None:
            await asyncio.sleep(0.01)
            res = await budget.reserve_or_wait(40)
            if res is None:
                outcomes.append("valid:budget_limit")
                return
            try:
                assert await res.adjust_actual(25) is True
                assert await res.commit() is True
                outcomes.append("valid:committed")
            finally:
                await res.release()  # release after commit must be a safe no-op

        async def _extra_worker() -> None:
            await asyncio.sleep(0.02)
            res = await budget.reserve_or_wait(10)
            if res is None:
                outcomes.append("extra:budget_limit")
                return
            try:
                await res.commit()
                outcomes.append("extra:committed")
            finally:
                await res.release()

        await asyncio.gather(_rejected_worker(), _valid_worker(), _extra_worker())
        assert "rejected" in outcomes
        assert "valid:committed" in outcomes
        assert "extra:budget_limit" in outcomes
        assert budget.consumed_files == 1
        assert budget.consumed_bytes == 25
        assert budget.inflight_files == 0
        assert budget.inflight_bytes == 0
        assert budget.reserved_files == 1
        assert budget.reserved_bytes == 25

        # Byte-limit adjust failure cleanly frees reservation
        b2 = RetrievalBudgetCoordinator(max_files=5, max_bytes=50)
        res2 = await b2.reserve_or_wait(20)
        assert res2 is not None
        assert await res2.adjust_actual(80) is False
        await res2.release()
        assert b2.inflight_files == 0
        assert b2.inflight_bytes == 0
        assert b2.consumed_files == 0

    asyncio.run(_exercise())


def test_repeated_confirmed_secret_literal_redacted_across_file():
    from app.github.secret_scanner import IsolatedSecretScannerExecutor, RedactionVerifier

    sample = "\n".join(
        [
            'client_secret = "SyntheticTestSecretValue_12345"',
            'GITHUB_PAT = "ghp_SyntheticAlphaBeta123456789012"',
            'assert "SyntheticTestSecretValue_12345" in output',
            'assert "ghp_SyntheticAlphaBeta123456789012" not in output',
        ]
    )
    executor = IsolatedSecretScannerExecutor(
        timeout_seconds=3.0,
        startup_timeout_seconds=10.0,
    )
    try:
        outcome = executor.scan_and_verify(sample)
        assert outcome.redaction_status == "redacted"
        assert outcome.redactions_count >= 4
        assert "SyntheticTestSecretValue_12345" not in outcome.sanitized_text
        assert "ghp_SyntheticAlphaBeta123456789012" not in outcome.sanitized_text
        # RedactionVerifier explicitly passes on the clean sanitized text
        RedactionVerifier.verify(
            sanitized_text=outcome.sanitized_text,
            findings=[f.to_dict() for f in outcome.findings],
            transient_secrets=[
                "SyntheticTestSecretValue_12345",
                "ghp_SyntheticAlphaBeta123456789012",
            ],
        )
    finally:
        executor.close()


def test_redaction_verifier_still_rejects_unredacted_leaks():
    from app.github.secret_scanner import RedactionVerifier

    raw = 'token = "ghp_StillLeakingToken1234567890123456"'
    with pytest.raises(GitHubSecretRedactionError):
        RedactionVerifier.verify(
            sanitized_text=raw,
            findings=[],
            transient_secrets=["ghp_StillLeakingToken1234567890123456"],
        )
