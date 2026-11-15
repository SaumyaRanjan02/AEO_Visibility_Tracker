"""Envelope-style AES-256-GCM encryption for BYOK secrets.

* Ciphertext format: "<key_version>.<nonce_b64>.<ct_b64>"
* AAD binds each ciphertext to (tenant_id, provider): a blob copied to another tenant's
  row or another provider fails authentication.
* Rotation: put a new key first in AEO_ENCRYPTION_KEYS; old keys still decrypt;
  `reencrypt()` upgrades blobs lazily.
"""
from __future__ import annotations

import base64
import os
from typing import Dict, Tuple

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import get_settings


class CryptoError(Exception):
    pass


def _keys() -> Tuple[str, Dict[str, bytes]]:
    keys = get_settings().parsed_encryption_keys()
    if not keys:
        if get_settings().is_prod:
            raise CryptoError("no encryption keys configured")
        # dev fallback derived from the (dev) secret so local runs work with zero setup
        import hashlib
        k = hashlib.sha256(("dev-enc:" + get_settings().secret_key).encode()).digest()
        return "dev", {"dev": k}
    return keys[0][0], {v: k for v, k in keys}


def _aad(tenant_id: int, provider: str) -> bytes:
    return ("t=%d;p=%s" % (tenant_id, provider)).encode()


def encrypt_secret(plaintext: str, tenant_id: int, provider: str) -> str:
    ver, keys = _keys()
    nonce = os.urandom(12)
    ct = AESGCM(keys[ver]).encrypt(nonce, plaintext.encode(), _aad(tenant_id, provider))
    b64 = lambda b: base64.urlsafe_b64encode(b).decode()  # noqa: E731
    return "%s.%s.%s" % (ver, b64(nonce), b64(ct))


def decrypt_secret(blob: str, tenant_id: int, provider: str) -> str:
    try:
        ver, n, c = blob.split(".")
        _, keys = _keys()
        key = keys[ver]
        pt = AESGCM(key).decrypt(base64.urlsafe_b64decode(n), base64.urlsafe_b64decode(c),
                                 _aad(tenant_id, provider))
        return pt.decode()
    except (KeyError, ValueError, InvalidTag) as e:
        raise CryptoError("cannot decrypt secret") from e


def needs_reencrypt(blob: str) -> bool:
    return blob.split(".", 1)[0] != _keys()[0]
