"""凭据加密（决策 D19：AES-256-GCM）。

存储格式：`base64(nonce(12 字节) ‖ ciphertext ‖ tag(16 字节))`，全部塞进 `user_credentials.cipher`。
主密钥来自 `SECRET_ENCRYPTION_KEY`（32 字节 base64），缺失时进程根本起不来（V-06）。

**AAD 绑定 `user_id` + `key_version`**：
密文与"谁的数据、哪一代密钥"绑死——把 A 用户的密文拷到 B 用户行上会直接校验失败，
而不是悄悄解出一个别人的 key。`key_version` 是 D26 预留（V1 只写 1，不做轮换）。

注意：这个模块**只做加解密**，绝不打印明文；调用方也不得把明文放进日志或响应。
"""

from __future__ import annotations

import base64
import binascii
import os
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from wenmo.core.config import settings

NONCE_SIZE = 12
KEY_VERSION = 1


class SecretDecryptionError(Exception):
    """密文无法解密：主密钥换过、数据被改动，或 AAD 不匹配。"""


@lru_cache(maxsize=1)
def master_key() -> bytes:
    """主密钥（32 字节）。`Settings` 已在启动时校验过 base64 与长度。"""
    return base64.b64decode(settings.secret_encryption_key, validate=True)


def build_aad(*, user_id: str, key_version: int = KEY_VERSION) -> bytes:
    return f"novel-agent|{user_id}|v{key_version}".encode()


def encrypt_secret(plaintext: str, *, user_id: str, key_version: int = KEY_VERSION) -> str:
    """明文 → 可入库的密文（每次调用 nonce 都不同）。"""
    nonce = os.urandom(NONCE_SIZE)
    aad = build_aad(user_id=user_id, key_version=key_version)
    ciphertext = AESGCM(master_key()).encrypt(nonce, plaintext.encode("utf-8"), aad)
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def decrypt_secret(token: str, *, user_id: str, key_version: int = KEY_VERSION) -> str:
    """密文 → 明文。失败一律抛 `SecretDecryptionError`，不携带任何密文片段。"""
    try:
        raw = base64.b64decode(token, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SecretDecryptionError("密文不是合法的 base64") from exc
    if len(raw) <= NONCE_SIZE:
        raise SecretDecryptionError("密文长度异常")

    nonce, ciphertext = raw[:NONCE_SIZE], raw[NONCE_SIZE:]
    aad = build_aad(user_id=user_id, key_version=key_version)
    try:
        return AESGCM(master_key()).decrypt(nonce, ciphertext, aad).decode("utf-8")
    except (InvalidTag, UnicodeDecodeError) as exc:
        raise SecretDecryptionError("密文校验失败（主密钥可能已更换，或被改动过）") from exc


def key_hint(plaintext: str) -> str:
    """D20：只允许回显末 4 位。"""
    return plaintext[-4:] if len(plaintext) >= 4 else plaintext


__all__ = [
    "KEY_VERSION",
    "NONCE_SIZE",
    "SecretDecryptionError",
    "build_aad",
    "decrypt_secret",
    "encrypt_secret",
    "key_hint",
    "master_key",
]
