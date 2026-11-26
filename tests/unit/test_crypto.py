"""凭据加密（AES-256-GCM）单测，不需要数据库。"""

from __future__ import annotations

import base64

import pytest

from wenmo.core.crypto import SecretDecryptionError, decrypt_secret, encrypt_secret, key_hint

USER = "local"
SECRET = "sk-test-abcdef-1234"


def test_roundtrip() -> None:
    token = encrypt_secret(SECRET, user_id=USER)
    assert token != SECRET
    assert SECRET not in token
    assert decrypt_secret(token, user_id=USER) == SECRET


def test_nonce_is_random_so_ciphertext_differs() -> None:
    first = encrypt_secret(SECRET, user_id=USER)
    second = encrypt_secret(SECRET, user_id=USER)
    assert first != second
    assert decrypt_secret(first, user_id=USER) == decrypt_secret(second, user_id=USER) == SECRET


def test_ciphertext_is_bound_to_user() -> None:
    """AAD 绑定 user_id：把 A 的密文贴到 B 上解不开。"""
    token = encrypt_secret(SECRET, user_id=USER)
    with pytest.raises(SecretDecryptionError):
        decrypt_secret(token, user_id="someone-else")


def test_ciphertext_is_bound_to_key_version() -> None:
    token = encrypt_secret(SECRET, user_id=USER, key_version=1)
    with pytest.raises(SecretDecryptionError):
        decrypt_secret(token, user_id=USER, key_version=2)


def test_tampered_ciphertext_rejected() -> None:
    raw = bytearray(base64.b64decode(encrypt_secret(SECRET, user_id=USER)))
    raw[-1] ^= 0xFF
    tampered = base64.b64encode(bytes(raw)).decode("ascii")
    with pytest.raises(SecretDecryptionError):
        decrypt_secret(tampered, user_id=USER)


@pytest.mark.parametrize("bad", ["", "not-base64!!", "AAAA", base64.b64encode(b"short").decode("ascii")])
def test_garbage_rejected(bad: str) -> None:
    with pytest.raises(SecretDecryptionError):
        decrypt_secret(bad, user_id=USER)


def test_key_hint_keeps_last_four_only() -> None:
    assert key_hint(SECRET) == "1234"
    assert key_hint("abc") == "abc"
    assert key_hint("") == ""
