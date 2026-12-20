"""
BYOK 凭证 AES-256-GCM 加密工具

- 密文格式：base64(nonce[12B] + ciphertext + tag[16B])
- 密钥优先级：环境变量 CONNECTOR_ENCRYPTION_KEY（base64 编码的 32 字节）
  > 由 JWT_SECRET 经 SHA-256 派生（保证开发环境零配置可用且重启可解密）
- 日志与异常中禁止输出明文凭证
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings

logger = logging.getLogger(__name__)

_NONCE_SIZE = 12


def _get_aes_key() -> bytes:
    env_key = os.getenv("CONNECTOR_ENCRYPTION_KEY", "").strip()
    if env_key:
        try:
            raw = base64.urlsafe_b64decode(env_key.encode("ascii"))
            if len(raw) == 32:
                return raw
            logger.warning("CONNECTOR_ENCRYPTION_KEY 长度非 32 字节，将使用派生密钥")
        except Exception:
            logger.warning("CONNECTOR_ENCRYPTION_KEY 解析失败，将使用派生密钥")
    return hashlib.sha256(settings.JWT_SECRET.encode("utf-8")).digest()


def encrypt_credential(plaintext: str) -> str:
    """使用 AES-256-GCM 加密凭证"""
    aesgcm = AESGCM(_get_aes_key())
    nonce = os.urandom(_NONCE_SIZE)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)
    return base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")


def decrypt_credential(token: str) -> str:
    """解密凭证（仅在服务端内存瞬时使用）"""
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    if len(raw) <= _NONCE_SIZE + 16:
        raise ValueError("密文格式无效")
    nonce, ciphertext = raw[:_NONCE_SIZE], raw[_NONCE_SIZE:]
    aesgcm = AESGCM(_get_aes_key())
    return aesgcm.decrypt(nonce, ciphertext, None).decode("utf-8")


def mask_credential(plaintext: str) -> str:
    """生成脱敏提示（不用于鉴权，仅便于用户识别已保存的密钥）"""
    text = plaintext.strip()
    if len(text) <= 8:
        return "*" * len(text)
    return f"{text[:4]}...{text[-4:]}"
