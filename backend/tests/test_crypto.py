"""Token encryption: authenticated, bound to connection+kind, rotatable (spec §10.4)."""

import uuid

import pytest
from cryptography.fernet import Fernet

from app.config import Settings
from app.crypto import TokenCipher, TokenDecryptionError

CID = uuid.uuid4()


def _cipher(*keys: bytes) -> TokenCipher:
    return TokenCipher(list(keys) or [Fernet.generate_key()])


def test_roundtrip():
    c = _cipher()
    blob = c.encrypt("ya29.secret", connection_id=CID, kind="access")
    assert b"ya29.secret" not in blob
    assert c.decrypt(blob, connection_id=CID, kind="access") == "ya29.secret"


def test_ciphertext_is_randomised():
    c = _cipher()
    assert c.encrypt("t", connection_id=CID, kind="access") != c.encrypt(
        "t", connection_id=CID, kind="access"
    )


def test_bound_to_connection():
    c = _cipher()
    blob = c.encrypt("t", connection_id=CID, kind="access")
    with pytest.raises(TokenDecryptionError):
        c.decrypt(blob, connection_id=uuid.uuid4(), kind="access")


def test_bound_to_kind():
    c = _cipher()
    blob = c.encrypt("t", connection_id=CID, kind="refresh")
    with pytest.raises(TokenDecryptionError):
        c.decrypt(blob, connection_id=CID, kind="access")


def test_wrong_key_fails():
    blob = _cipher().encrypt("t", connection_id=CID, kind="access")
    with pytest.raises(TokenDecryptionError):
        _cipher().decrypt(blob, connection_id=CID, kind="access")


def test_tampering_detected():
    c = _cipher()
    blob = bytearray(c.encrypt("t", connection_id=CID, kind="access"))
    blob[-5] ^= 1
    with pytest.raises(TokenDecryptionError):
        c.decrypt(bytes(blob), connection_id=CID, kind="access")


def test_key_rotation():
    old, new = Fernet.generate_key(), Fernet.generate_key()
    blob = _cipher(old).encrypt("t", connection_id=CID, kind="access")
    rotated_cipher = _cipher(new, old)  # new primary, old still accepted
    assert rotated_cipher.decrypt(blob, connection_id=CID, kind="access") == "t"
    reencrypted = rotated_cipher.rotate(blob)
    assert _cipher(new).decrypt(reencrypted, connection_id=CID, kind="access") == "t"


def test_from_settings_uses_configured_keys():
    k1, k2 = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    blob = TokenCipher([k2.encode()]).encrypt("t", connection_id=CID, kind="access")
    c = TokenCipher.from_settings(Settings(_env_file=None, token_encryption_key=f"{k1}, {k2}"))
    assert c.decrypt(blob, connection_id=CID, kind="access") == "t"


def test_dev_key_derived_deterministically_from_session_secret():
    s = Settings(_env_file=None, token_encryption_key="", session_secret="dev-secret-" + "y" * 30)
    blob = TokenCipher.from_settings(s).encrypt("t", connection_id=CID, kind="access")
    assert TokenCipher.from_settings(s).decrypt(blob, connection_id=CID, kind="access") == "t"
