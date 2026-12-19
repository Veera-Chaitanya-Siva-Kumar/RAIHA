"""Isolated fail-closed secret detection, redaction, and independent verification."""

from __future__ import annotations

import math
import multiprocessing
import re
import threading
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus, unquote_plus

from app.github.exceptions import GitHubSecretRedactionError

_PLACEHOLDER_PREFIX = "[REDACTED_SECRET:"
_VALID_PLACEHOLDER_RE = re.compile(r"\[REDACTED_SECRET:[A-Z0-9_]+\]")

_SAFE_PLACEHOLDER_RE = re.compile(
    r"(?i)^(?:"
    r"change[_-]?me.*|"
    r"your[_-]?.*|"
    r"example[_-]?.*|"
    r"dummy[_-]?.*|"
    r"fake[_-]?.*|"
    r"placeholder[_-]?.*|"
    r"test[_-]?(?:placeholder|example|dummy|fake).*|"
    r"<[^>]+>|"
    r"\*+|"
    r"\$\{[^}]+\}|"
    r"\$[A-Z_][A-Z0-9_]*|"
    r"true|false|null|none|undefined|localhost|127\.0\.0\.1|"
    r"\[redacted[^\]]*\]"
    r")$"
)


@dataclass(frozen=True)
class SecretFindingMetadata:
    """Safe diagnostic metadata only — never carries raw secret strings or spans."""

    rule_id: str
    category: str
    line: int
    confidence: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "category": self.category,
            "line": self.line,
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class SecretScanOutcome:
    sanitized_text: str
    redaction_status: str  # "clean" | "redacted"
    redactions_count: int
    findings: list[SecretFindingMetadata]


@dataclass(frozen=True)
class _SpanMatch:
    start: int
    end: int
    rule_id: str
    category: str
    confidence: str


# ---------------------------------------------------------------------------
# Layer 1 & 2 Compiled Signatures (bounded quantifiers to prevent backtracking)
# ---------------------------------------------------------------------------

_MULTILINE_PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 _-]{1,48}PRIVATE KEY-----[\s\S]{1,16384}?-----END [A-Z0-9 _-]{1,48}PRIVATE KEY-----"
)
_ESCAPED_PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 _-]{1,48}PRIVATE KEY-----(?:[^\"\\]|\\.){1,16384}?-----END [A-Z0-9 _-]{1,48}PRIVATE KEY-----"
)

_PROVIDER_PATTERNS: tuple[tuple[str, str, str, re.Pattern[str], int], ...] = (
    (
        "github_token",
        "GITHUB_TOKEN",
        "high",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,255}|github_pat_[A-Za-z0-9_]{20,255})\b"),
        0,
    ),
    (
        "aws_access_key",
        "AWS_ACCESS_KEY",
        "high",
        re.compile(r"\b(?:AKIA|ASIA|AROA|AIDA)[0-9A-Z]{16}\b"),
        0,
    ),
    (
        "google_api_key",
        "GOOGLE_API_KEY",
        "high",
        re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),
        0,
    ),
    (
        "anthropic_api_key",
        "ANTHROPIC_API_KEY",
        "high",
        re.compile(r"\bsk-ant-[A-Za-z0-9\-_]{20,255}\b"),
        0,
    ),
    (
        "openai_api_key",
        "OPENAI_API_KEY",
        "high",
        re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9\-_]{20,255}\b"),
        0,
    ),
    (
        "stripe_key",
        "STRIPE_KEY",
        "high",
        re.compile(r"\b[rs]k_(?:live|test)_[0-9a-zA-Z]{16,128}\b"),
        0,
    ),
    (
        "slack_token",
        "SLACK_TOKEN",
        "high",
        re.compile(r"\bxox[baprs]-[0-9a-zA-Z\-]{10,128}\b"),
        0,
    ),
    (
        "pypi_token",
        "PYPI_TOKEN",
        "high",
        re.compile(r"\bpypi-[A-Za-z0-9\-_]{20,255}\b"),
        0,
    ),
    (
        "npm_token",
        "NPM_TOKEN",
        "high",
        re.compile(r"\bnpm_[A-Za-z0-9]{20,128}\b"),
        0,
    ),
    (
        "sendgrid_key",
        "SENDGRID_KEY",
        "high",
        re.compile(r"\bSG\.[A-Za-z0-9\-_]{16,64}\.[A-Za-z0-9\-_]{16,64}\b"),
        0,
    ),
    (
        "jwt_token",
        "JWT_TOKEN",
        "high",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,512}\.eyJ[A-Za-z0-9_-]{8,512}\.[A-Za-z0-9_-]{8,512}\b"),
        0,
    ),
    (
        "db_connection_password",
        "DB_CREDENTIAL",
        "high",
        re.compile(
            r"\b(?:postgres(?:ql)?(?:\+[a-z0-9_]+)?|mysql(?:\+[a-z0-9_]+)?|mariadb|mongodb(?:\+srv)?|redis|rediss|amqps?|mssql)://[^:\s/'\"`]{1,64}:([^@\s/'\"`]{1,128})@"
        ),
        1,
    ),
    (
        "auth_header_token",
        "AUTH_HEADER",
        "high",
        re.compile(r"(?i)\b(?:bearer|basic)\s+([A-Za-z0-9._~+/=-]{16,256})\b"),
        1,
    ),
)

# Layer 3: Sensitive key-value assignments (Python, JS/TS, JSON, YAML, .env)
_SENSITIVE_ASSIGNMENT_RE = re.compile(
    r"(?i)(?:['\"`]?(?:[A-Z0-9_.-]{0,40}[_.-])?(?:"
    r"api[_-]?key|apikey|secret[_-]?key|client[_-]?secret|access[_-]?token|"
    r"auth[_-]?token|refresh[_-]?token|private[_-]?key|db[_-]?pass(?:word)?|"
    r"password|passwd|encryption[_-]?key|signing[_-]?key|aws[_-]?secret[_-]?access[_-]?key|"
    r"jwt[_-]?secret|webhook[_-]?secret|secret|token"
    r")['\"`]?)\s*(?:=|:)\s*(['\"`]?)([^'\"`\r\n#;,]{8,512})\1"
)


def _shannon_entropy(value: str) -> float:
    if not value:
        return 0.0
    counts: dict[str, int] = {}
    for ch in value:
        counts[ch] = counts.get(ch, 0) + 1
    length = len(value)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


_CAMEL_IDENT_RE = re.compile(r"^_?[A-Za-z]+(?:[A-Z][a-z]+)+$")
_SNAKE_WORDS_RE = re.compile(r"^[a-z]+(?:_[a-z]+){2,}$")


def _is_non_secret_unquoted_assignment(candidate: str) -> bool:
    """Filter out type annotations, code expressions, and variable references when unquoted."""
    stripped = candidate.strip()
    if any(ch.isspace() for ch in stripped):
        return True
    if any(ch in stripped for ch in "()[]{}<>|\\"):
        return True
    if "=>" in stripped or "->" in stripped:
        return True
    has_digit = any(ch.isdigit() for ch in stripped)
    if not has_digit:
        if stripped.isidentifier() and stripped.isupper():
            return True
        if "." in stripped and all(part.isidentifier() for part in stripped.split(".")):
            return True
        if stripped.isidentifier() and _CAMEL_IDENT_RE.fullmatch(stripped):
            return True
        if _SNAKE_WORDS_RE.fullmatch(stripped):
            return True
    return False


def _is_safe_placeholder(candidate: str) -> bool:
    stripped = candidate.strip()
    if len(stripped) < 6:
        return True
    if _SAFE_PLACEHOLDER_RE.match(stripped):
        return True
    if "os.environ" in stripped or "process.env" in stripped or "getenv(" in stripped:
        return True
    return False


def _line_number_at(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _detect_and_redact_core(
    text: str, *, max_line_length: int
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Run in-memory 3-layer detection inside the isolated child process."""
    for line in text.splitlines():
        if len(line) > max_line_length:
            raise ValueError(
                f"Line length {len(line)} exceeds maximum scan threshold {max_line_length}."
            )

    spans: list[_SpanMatch] = []

    # Layer 1: Multi-line and JSON-escaped PEM private keys
    for pattern in (_MULTILINE_PEM_RE, _ESCAPED_PEM_RE):
        for match in pattern.finditer(text):
            spans.append(
                _SpanMatch(
                    start=match.start(),
                    end=match.end(),
                    rule_id="private_key_block",
                    category="PRIVATE_KEY",
                    confidence="high",
                )
            )

    # Layer 2: Structured provider / protocol tokens
    for rule_id, category, confidence, pattern, group_idx in _PROVIDER_PATTERNS:
        for match in pattern.finditer(text):
            val = match.group(group_idx)
            if _is_safe_placeholder(val):
                continue
            spans.append(
                _SpanMatch(
                    start=match.start(group_idx),
                    end=match.end(group_idx),
                    rule_id=rule_id,
                    category=category,
                    confidence=confidence,
                )
            )

    # Layer 3: Line-by-line contextual assignment + Shannon entropy heuristics
    offset = 0
    for line in text.splitlines(keepends=True):
        for match in _SENSITIVE_ASSIGNMENT_RE.finditer(line):
            quote = match.group(1)
            val = match.group(2).strip()
            if _is_safe_placeholder(val):
                continue
            if not quote and _is_non_secret_unquoted_assignment(val):
                continue
            # Ignore values that look like non-secret identifier words unless high entropy
            if val.replace("_", "").replace("-", "").isalpha() and val.islower() and _shannon_entropy(val) < 3.4:
                continue
            entropy = _shannon_entropy(val)
            confidence = "high" if entropy >= 3.3 or len(val) >= 20 else "medium"
            spans.append(
                _SpanMatch(
                    start=offset + match.start(2),
                    end=offset + match.end(2),
                    rule_id="sensitive_assignment",
                    category="SECRET_ASSIGNMENT",
                    confidence=confidence,
                )
            )
        offset += len(line)

    if not spans:
        return text, [], []

    # File-local repeated literal sweep: if a confirmed secret literal (>= 12 chars)
    # appears again verbatim elsewhere in the same file (e.g. duplicated config or test
    # assertion lines), redact every additional non-overlapping occurrence deterministically
    # before running independent RedactionVerifier verification.
    confirmed_literals: list[tuple[str, str, str, str]] = []
    seen_vals: set[str] = set()
    for span in spans:
        raw_val = text[span.start : span.end]
        stripped_val = raw_val.strip()
        if len(stripped_val) >= 12 and stripped_val not in seen_vals:
            seen_vals.add(stripped_val)
            confirmed_literals.append((stripped_val, span.rule_id, span.category, span.confidence))

    if confirmed_literals:
        occupied = [(s.start, s.end) for s in spans]
        for lit, rule_id, category, confidence in sorted(
            confirmed_literals, key=lambda item: -len(item[0])
        ):
            search_from = 0
            lit_len = len(lit)
            while True:
                idx = text.find(lit, search_from)
                if idx < 0:
                    break
                end_idx = idx + lit_len
                if not any(not (end_idx <= o_s or idx >= o_e) for o_s, o_e in occupied):
                    spans.append(
                        _SpanMatch(
                            start=idx,
                            end=end_idx,
                            rule_id=rule_id,
                            category=category,
                            confidence=confidence,
                        )
                    )
                    occupied.append((idx, end_idx))
                search_from = end_idx

    # Sort and merge overlapping spans deterministically
    spans.sort(key=lambda s: (s.start, -s.end))
    merged: list[_SpanMatch] = []
    for span in spans:
        if not merged or span.start > merged[-1].end:
            merged.append(span)
        else:
            prev = merged[-1]
            # Keep higher-priority category (non-generic over generic) and extend end
            chosen_rule = prev.rule_id if prev.rule_id != "sensitive_assignment" else span.rule_id
            chosen_cat = prev.category if prev.category != "SECRET_ASSIGNMENT" else span.category
            chosen_conf = "high" if ("high" in (prev.confidence, span.confidence)) else "medium"
            merged[-1] = _SpanMatch(
                start=prev.start,
                end=max(prev.end, span.end),
                rule_id=chosen_rule,
                category=chosen_cat,
                confidence=chosen_conf,
            )

    # Capture raw values transiently for verification in parent process (never persisted/logged)
    transient_secrets: list[str] = []
    findings: list[dict[str, Any]] = []
    parts: list[str] = []
    cursor = 0
    for item in merged:
        raw_secret = text[item.start : item.end]
        if len(raw_secret.strip()) >= 6:
            transient_secrets.append(raw_secret)
        parts.append(text[cursor : item.start])
        parts.append(f"{_PLACEHOLDER_PREFIX}{item.category}]")
        cursor = item.end
        findings.append(
            SecretFindingMetadata(
                rule_id=item.rule_id,
                category=item.category,
                line=_line_number_at(text, item.start),
                confidence=item.confidence,
            ).to_dict()
        )
    parts.append(text[cursor:])
    return "".join(parts), findings, transient_secrets


def _scanner_child_loop(conn: Any, max_line_length: int) -> None:
    """Child process entrypoint isolated from DB/API state for hard-kill preemption."""
    try:
        conn.send(("ready",))
    except Exception:
        return
    while True:
        try:
            payload = conn.recv()
        except EOFError:
            break
        if payload is None:
            break
        try:
            sanitized, findings, transient_secrets = _detect_and_redact_core(
                str(payload),
                max_line_length=max_line_length,
            )
            conn.send(("ok", sanitized, findings, transient_secrets))
        except Exception as exc:
            conn.send(("error", type(exc).__name__, str(exc)[:120]))


# Independent verification patterns distinct from Pass 1 span-merging logic: (pattern, group_idx)
_INDEPENDENT_SWEEP_PATTERNS: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"-----BEGIN [A-Z0-9 _-]{1,48}PRIVATE KEY-----"), 0),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), 0),
    (re.compile(r"\b(?:AKIA|ASIA|AROA|AIDA)[0-9A-Z]{16}\b"), 0),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"), 0),
    (re.compile(r"\bsk-(?:ant-|proj-|svcacct-)?[A-Za-z0-9\-_]{20,}\b"), 0),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"), 0),
    (
        re.compile(
            r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqps?|mssql)://[^:\s/'\"`]{1,64}:([^@\s/'\"`]{1,128})@"
        ),
        1,
    ),
)


class RedactionVerifier:
    """3-part independent post-redaction verification (span alignment, raw absence, second sweep)."""

    @staticmethod
    def verify(
        *,
        sanitized_text: str,
        findings: list[dict[str, Any]],
        transient_secrets: list[str],
    ) -> None:
        # Part 1: Verify expected placeholder count matches detected spans
        found_placeholders = _VALID_PLACEHOLDER_RE.findall(sanitized_text)
        if len(found_placeholders) < len(findings):
            raise GitHubSecretRedactionError(
                "Sanitized output placeholder count is lower than detected secret count."
            )

        # Part 2: Verify original matched secret values (and escaped/encoded variants) are absent
        for raw_secret in transient_secrets:
            if len(raw_secret) < 8:
                continue
            variants = {
                raw_secret,
                raw_secret.strip(),
                raw_secret.replace("\n", "\\n"),
                raw_secret.replace("\r\n", "\\n"),
                quote_plus(raw_secret),
                unquote_plus(raw_secret),
            }
            for variant in variants:
                if len(variant) >= 8 and variant in sanitized_text:
                    raise GitHubSecretRedactionError(
                        "Post-redaction verification detected residual secret value."
                    )

        # Part 3: Independent second sweep ignoring our own [REDACTED_SECRET:*] placeholders
        scrubbed_tags = _VALID_PLACEHOLDER_RE.sub("", sanitized_text)
        for pattern, group_idx in _INDEPENDENT_SWEEP_PATTERNS:
            for match in pattern.finditer(scrubbed_tags):
                matched_val = match.group(group_idx)
                if group_idx > 0 and _is_safe_placeholder(matched_val):
                    continue
                raise GitHubSecretRedactionError(
                    "Independent secret sweep matched residual credential pattern."
                )


class IsolatedSecretScannerExecutor:
    """Manages a persistent isolated child process with genuine OS proc.kill() timeout."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 2.0,
        startup_timeout_seconds: float = 10.0,
        max_line_length: int = 16_384,
        recycle_after_files: int = 250,
        child_target=_scanner_child_loop,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.startup_timeout_seconds = startup_timeout_seconds
        self.max_line_length = max_line_length
        self.recycle_after_files = recycle_after_files
        self._child_target = child_target
        self._ctx = multiprocessing.get_context("spawn")
        self._lock = threading.Lock()
        self._proc: Any = None
        self._parent_conn: Any = None
        self._files_processed = 0

    def _ensure_started(self) -> None:
        if self._proc is not None and self._proc.is_alive():
            if self._files_processed < self.recycle_after_files:
                return
            self._close_unlocked()
        elif self._proc is not None or self._parent_conn is not None:
            self._close_unlocked()

        parent_conn, child_conn = self._ctx.Pipe(duplex=True)
        proc = self._ctx.Process(
            target=self._child_target,
            args=(child_conn, self.max_line_length),
            daemon=True,
        )
        try:
            proc.start()
        except Exception as exc:
            try:
                child_conn.close()
            except Exception:
                pass
            try:
                parent_conn.close()
            except Exception:
                pass
            raise GitHubSecretRedactionError(
                "Secret scanner worker failed to start; failing closed."
            ) from exc

        try:
            child_conn.close()
        except Exception:
            pass

        try:
            if not parent_conn.poll(self.startup_timeout_seconds):
                raise GitHubSecretRedactionError(
                    "Secret scanner worker startup timed out; failing closed."
                )
            handshake = parent_conn.recv()
        except GitHubSecretRedactionError:
            self._terminate_process_and_conn(proc, parent_conn)
            raise
        except Exception as exc:
            self._terminate_process_and_conn(proc, parent_conn)
            raise GitHubSecretRedactionError(
                "Secret scanner worker failed during startup handshake; failing closed."
            ) from exc

        if not (isinstance(handshake, tuple) and len(handshake) == 1 and handshake[0] == "ready"):
            self._terminate_process_and_conn(proc, parent_conn)
            raise GitHubSecretRedactionError(
                "Secret scanner worker sent an invalid startup handshake; failing closed."
            )

        self._proc = proc
        self._parent_conn = parent_conn
        self._files_processed = 0

    @staticmethod
    def _terminate_process_and_conn(proc: Any, conn: Any) -> None:
        try:
            conn.close()
        except Exception:
            pass
        try:
            if proc.is_alive():
                proc.kill()
            proc.join(timeout=2.0)
        except Exception:
            pass

    def _kill_and_reset(self) -> None:
        proc = self._proc
        conn = self._parent_conn
        self._proc = None
        self._parent_conn = None
        self._files_processed = 0
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if proc is not None:
            try:
                if proc.is_alive():
                    proc.kill()
                proc.join(timeout=2.0)
            except Exception:
                pass

    def _close_unlocked(self) -> None:
        conn = self._parent_conn
        proc = self._proc
        if conn is not None and proc is not None and proc.is_alive():
            try:
                conn.send(None)
                proc.join(timeout=1.0)
            except Exception:
                pass
        self._kill_and_reset()

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()

    def scan_and_verify(self, text: str) -> SecretScanOutcome:
        """Scan text in isolated child process, kill on timeout, verify clean output."""
        if not text:
            return SecretScanOutcome(
                sanitized_text="",
                redaction_status="clean",
                redactions_count=0,
                findings=[],
            )

        transient_secrets: list[str] = []
        with self._lock:
            self._ensure_started()
            assert self._parent_conn is not None
            assert self._proc is not None

            try:
                self._parent_conn.send(text)
                if not self._parent_conn.poll(self.timeout_seconds):
                    self._kill_and_reset()
                    raise GitHubSecretRedactionError(
                        "Secret scanner timed out and was hard-terminated."
                    )
                response = self._parent_conn.recv()
                self._files_processed += 1
            except GitHubSecretRedactionError:
                raise
            except Exception as exc:
                self._kill_and_reset()
                raise GitHubSecretRedactionError(
                    f"Isolated secret scanner failed ({type(exc).__name__})."
                ) from exc

            if not isinstance(response, tuple) or not response:
                self._kill_and_reset()
                raise GitHubSecretRedactionError("Malformed response from secret scanner process.")

        status_tag = response[0]
        if status_tag != "ok":
            raise GitHubSecretRedactionError(
                f"Secret scanner rejected input ({response[1] if len(response) > 1 else 'ERROR'})."
            )

        _, sanitized_text, findings_raw, transient_secrets = response
        try:
            RedactionVerifier.verify(
                sanitized_text=sanitized_text,
                findings=findings_raw,
                transient_secrets=transient_secrets,
            )
        finally:
            transient_secrets.clear()

        findings = [SecretFindingMetadata(**item) for item in findings_raw]
        return SecretScanOutcome(
            sanitized_text=sanitized_text,
            redaction_status="redacted" if findings else "clean",
            redactions_count=len(findings),
            findings=findings,
        )
