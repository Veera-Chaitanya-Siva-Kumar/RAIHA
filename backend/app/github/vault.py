"""AES-256-GCM authenticated Token Vault with key-rotation support and AAD binding."""

from __future__ import annotations

import base64
import hashlib
import os
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.github.exceptions import GitHubIntegrationNotConfiguredError, GitHubVaultError

_VERSION_PREFIX = "v1"
_NONCE_BYTES = 12


def _decode_key_material(raw_key: str) -> bytes:
    stripped = raw_key.strip()
    if not stripped or stripped.startswith("CHANGE_ME"):
        raise ValueError("Encryption key cannot be empty or a placeholder.")

    # Pad URL-safe base64 if unpadded
    padded = stripped + "=" * ((4 - len(stripped) % 4) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception as exc:
        raise ValueError("Encryption key must be valid URL-safe base64.") from exc

    if len(decoded) != 32:
        raise ValueError("Encryption key must decode to exactly 32 bytes (256 bits).")
    return decoded


def parse_encryption_keyring(raw_config: str) -> dict[str, bytes]:
    """Parse either a single key or `key_id:base64_key,...` keyring for key rotation."""
    entries = [part.strip() for part in raw_config.split(",") if part.strip()]
    if not entries:
        raise ValueError("GITHUB_TOKEN_ENCRYPTION_KEY cannot be empty.")

    keyring: dict[str, bytes] = {}
    for entry in entries:
        if ":" in entry:
            key_id, key_val = entry.split(":", 1)
            clean_id = key_id.strip()
            if not clean_id or len(clean_id) > 32 or not clean_id.replace("-", "").replace("_", "").isalnum():
                raise ValueError("Invalid encryption key identifier in GITHUB_TOKEN_ENCRYPTION_KEY.")
            key_bytes = _decode_key_material(key_val)
        else:
            key_bytes = _decode_key_material(entry)
            # Stable key ID derived from SHA-256 of the key so rotations remain identifiable
            clean_id = hashlib.sha256(key_bytes).hexdigest()[:8]

        if clean_id in keyring:
            raise ValueError(f"Duplicate encryption key identifier '{clean_id}'.")
        keyring[clean_id] = key_bytes

    return keyring


class GitHubTokenVault:
    """Encrypts and decrypts GitHub OAuth credentials using AES-256-GCM + context AAD."""

    def __init__(self, raw_keyring: str | None) -> None:
        if not raw_keyring or not raw_keyring.strip():
            raise GitHubIntegrationNotConfiguredError(
                "GITHUB_TOKEN_ENCRYPTION_KEY must be configured before connecting GitHub."
            )
        try:
            self._keyring = parse_encryption_keyring(raw_keyring)
        except ValueError as exc:
            raise GitHubVaultError(str(exc), status_code=500) from exc

        self._primary_key_id = next(iter(self._keyring))

    @staticmethod
    def _build_aad(user_id: uuid.UUID, purpose: str) -> bytes:
        return f"raiha:github:{user_id}:{purpose}".encode("utf-8")

    def encrypt(self, plaintext: str, *, user_id: uuid.UUID, purpose: str) -> str:
        if not plaintext:
            raise GitHubVaultError("Cannot encrypt an empty credential.")
        key_bytes = self._keyring[self._primary_key_id]
        nonce = os.urandom(_NONCE_BYTES)
        aesgcm = AESGCM(key_bytes)
        ciphertext = aesgcm.encrypt(
            nonce,
            plaintext.encode("utf-8"),
            self._build_aad(user_id, purpose),
        )
        blob = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
        return f"{_VERSION_PREFIX}:{self._primary_key_id}:{blob}"

    def decrypt(self, envelope: str, *, user_id: uuid.UUID, purpose: str) -> str:
        if not envelope or ":" not in envelope:
            raise GitHubVaultError("Malformed encrypted token envelope.")
        parts = envelope.split(":", 2)
        if len(parts) != 3 or parts[0] != _VERSION_PREFIX:
            raise GitHubVaultError("Unsupported encrypted token version.")

        _, key_id, payload_b64 = parts
        key_bytes = self._keyring.get(key_id)
        if key_bytes is None:
            raise GitHubVaultError(
                "Stored token references an unknown encryption key ID; re-authentication required."
            )

        padded = payload_b64 + "=" * ((4 - len(payload_b64) % 4) % 4)
        try:
            raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        except Exception as exc:
            raise GitHubVaultError("Corrupted base64 token payload.") from exc

        if len(raw) <= _NONCE_BYTES + 16:
            raise GitHubVaultError("Truncated encrypted token payload.")

        nonce, ciphertext = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
        aesgcm = AESGCM(key_bytes)
        try:
            plaintext = aesgcm.decrypt(
                nonce, ciphertext, self._build_aad(user_id, purpose)
            )
            return plaintext.decode("utf-8")
        except InvalidTag as exc:
            raise GitHubVaultError(
                "Token authentication tag verification failed under active encryption keys."
            ) from exc
        except UnicodeDecodeError as exc:
            raise GitHubVaultError("Decrypted token is not valid UTF-8.") from exc
