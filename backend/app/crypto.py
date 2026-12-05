"""Application-layer encryption for provider tokens (spec §10.4).

* Fernet (AES-128-CBC + HMAC-SHA256, authenticated) via ``MultiFernet`` so
  keys can be rotated: ``TOKEN_ENCRYPTION_KEY`` may hold several
  comma-separated keys; the first encrypts, all can decrypt.
* Each ciphertext is bound to its connection id and token kind. Copying an
  encrypted token into another row (or swapping access/refresh) fails to
  decrypt, so a SQL-level mistake cannot hand user A's token to user B.
* Production requires an explicit key (enforced in ``Settings``). In
  development an empty key is derived from ``SESSION_SECRET`` so local setup
  needs one secret less; a warning is logged.
"""

from __future__ import annotations

import base64
import json
import logging
import uuid

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import Settings

log = logging.getLogger(__name__)
_warned_dev_key = False


class TokenDecryptionError(Exception):
    pass


def _derive_dev_key(secret: str) -> bytes:
    raw = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"teamwork-dev-token-key", info=b"v1").derive(
        secret.encode()
    )
    return base64.urlsafe_b64encode(raw)


class TokenCipher:
    def __init__(self, keys: list[bytes]) -> None:
        if not keys:
            raise ValueError("at least one encryption key is required")
        self._fernet = MultiFernet([Fernet(k) for k in keys])

    @classmethod
    def from_settings(cls, settings: Settings) -> TokenCipher:
        configured = [k.strip() for k in settings.token_encryption_key.split(",") if k.strip()]
        if configured:
            return cls([k.encode() for k in configured])
        if settings.is_production:  # pragma: no cover - Settings already rejects this
            raise ValueError("TOKEN_ENCRYPTION_KEY is required in production")
        global _warned_dev_key
        if not _warned_dev_key:
            log.warning("TOKEN_ENCRYPTION_KEY not set; deriving a development key from SESSION_SECRET")
            _warned_dev_key = True
        return cls([_derive_dev_key(settings.session_secret)])

    def encrypt(self, plaintext: str, *, connection_id: uuid.UUID, kind: str) -> bytes:
        payload = json.dumps({"c": str(connection_id), "k": kind, "v": plaintext}).encode()
        return self._fernet.encrypt(payload)

    def decrypt(self, ciphertext: bytes, *, connection_id: uuid.UUID, kind: str) -> str:
        try:
            payload = json.loads(self._fernet.decrypt(bytes(ciphertext)))
        except (InvalidToken, ValueError) as exc:
            raise TokenDecryptionError("token could not be decrypted") from exc
        if payload.get("c") != str(connection_id) or payload.get("k") != kind:
            raise TokenDecryptionError("token is bound to a different connection or kind")
        return payload["v"]

    def rotate(self, ciphertext: bytes) -> bytes:
        """Re-encrypt with the current primary key (for key-rotation jobs)."""
        return self._fernet.rotate(bytes(ciphertext))
