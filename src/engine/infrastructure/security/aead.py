"""Authenticated Encryption with Associated Data (AEAD) for sensitive records (T-07.2).

Covers NFR-006 and TR-05 (e.g. reds_screenings.answers_encrypted).
Uses AES-256-GCM via `cryptography` when installed, and falls back to a standard-library
Encrypt-then-MAC AEAD construction (HKDF-SHA256 + SHA-256 CTR stream + HMAC-SHA256 over AAD)
with constant-time tag verification when running in minimal local runtimes.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import struct
from dataclasses import dataclass

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _AESGCM
except ImportError:  # pragma: no cover - local stdlib fallback
    _AESGCM = None


class DecryptionError(Exception):
    """Raised when ciphertext, nonce, key, or AAD authentication fails."""


_MAGIC_AESGCM = b"AG1"
_MAGIC_ETM256 = b"EM1"
_NONCE_LEN = 12
_TAG_LEN = 32


def _hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int = 32) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm = bytearray()
    t = b""
    counter = 1
    while len(okm) < length:
        t = hmac.new(prk, t + info + bytes([counter]), hashlib.sha256).digest()
        okm.extend(t)
        counter += 1
    return bytes(okm[:length])


def _xor_sha256_ctr(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    offset = 0
    block_idx = 0
    while offset < len(data):
        ks = hashlib.sha256(enc_key + nonce + struct.pack(">I", block_idx)).digest()
        chunk = data[offset : offset + 32]
        for i, b in enumerate(chunk):
            out[offset + i] = b ^ ks[i]
        offset += len(chunk)
        block_idx += 1
    return bytes(out)


@dataclass(frozen=True, slots=True)
class KeyRing:
    """Versioned symmetric key ring (32-byte keys) loaded from secrets/env."""

    active_version: str
    keys: dict[str, bytes]

    def __post_init__(self) -> None:
        if self.active_version not in self.keys:
            raise ValueError(f"active_version {self.active_version!r} not in keys")
        for ver, k in self.keys.items():
            if len(k) != 32:
                raise ValueError(f"key {ver!r} must be exactly 32 bytes (256-bit)")

    def get(self, version: str) -> bytes:
        if version not in self.keys:
            raise DecryptionError(f"Unknown key_version: {version!r}")
        return self.keys[version]


class AEADCipher:
    """Versioned AEAD cipher binding ciphertext to Associated Data (e.g. athlete_id)."""

    def __init__(self, keyring: KeyRing) -> None:
        self._keyring = keyring

    @property
    def active_key_version(self) -> str:
        return self._keyring.active_version

    def encrypt_bytes(self, plaintext: bytes, aad: bytes) -> tuple[bytes, str]:
        """Encrypt bytes with AAD and return (ciphertext_blob, key_version)."""
        ver = self._keyring.active_version
        key = self._keyring.get(ver)
        nonce = os.urandom(_NONCE_LEN)

        if _AESGCM is not None:
            ct = _AESGCM(key).encrypt(nonce, plaintext, aad)
            return _MAGIC_AESGCM + nonce + ct, ver

        enc_key = _hkdf_sha256(key, nonce, b"bi-bot-aead-enc-v1", 32)
        mac_key = _hkdf_sha256(key, nonce, b"bi-bot-aead-mac-v1", 32)
        ct = _xor_sha256_ctr(enc_key, nonce, plaintext)
        mac_input = _MAGIC_ETM256 + nonce + struct.pack(">Q", len(aad)) + aad + ct
        tag = hmac.new(mac_key, mac_input, hashlib.sha256).digest()
        return _MAGIC_ETM256 + nonce + ct + tag, ver

    def decrypt_bytes(self, blob: bytes, aad: bytes, key_version: str) -> bytes:
        """Authenticate and decrypt ciphertext blob using the specified key_version and AAD."""
        key = self._keyring.get(key_version)
        if len(blob) < 3 + _NONCE_LEN + 16:
            raise DecryptionError("Ciphertext blob truncated")

        magic = blob[:3]
        nonce = blob[3 : 3 + _NONCE_LEN]
        body = blob[3 + _NONCE_LEN :]

        if magic == _MAGIC_AESGCM:
            if _AESGCM is None:
                raise DecryptionError("cryptography package required to decrypt AES-GCM payload")
            try:
                return _AESGCM(key).decrypt(nonce, body, aad)
            except Exception as exc:
                raise DecryptionError("AES-GCM authentication failed") from exc

        if magic == _MAGIC_ETM256:
            if len(body) < _TAG_LEN:
                raise DecryptionError("Ciphertext missing authentication tag")
            ct = body[:-_TAG_LEN]
            tag = body[-_TAG_LEN:]
            enc_key = _hkdf_sha256(key, nonce, b"bi-bot-aead-enc-v1", 32)
            mac_key = _hkdf_sha256(key, nonce, b"bi-bot-aead-mac-v1", 32)
            mac_input = _MAGIC_ETM256 + nonce + struct.pack(">Q", len(aad)) + aad + ct
            expected_tag = hmac.new(mac_key, mac_input, hashlib.sha256).digest()
            if not hmac.compare_digest(tag, expected_tag):
                raise DecryptionError("AEAD authentication tag mismatch")
            return _xor_sha256_ctr(enc_key, nonce, ct)

        raise DecryptionError(f"Unsupported ciphertext format: {magic!r}")

    def encrypt_json(self, payload: dict[str, object], aad: str) -> tuple[bytes, str]:
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return self.encrypt_bytes(raw, aad.encode("utf-8"))

    def decrypt_json(self, blob: bytes, aad: str, key_version: str) -> dict[str, object]:
        raw = self.decrypt_bytes(blob, aad.encode("utf-8"), key_version)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise DecryptionError("Decrypted JSON payload is not an object")
        return data


def hash_telegram_user_id(telegram_user_id: int | str, pepper: bytes) -> str:
    """Compute irreversible HMAC-SHA256 pseudonym for Telegram user ID (NFR-006)."""
    if len(pepper) < 16:
        raise ValueError("pepper must be at least 16 bytes")
    msg = str(telegram_user_id).encode("utf-8")
    return hmac.new(pepper, msg, hashlib.sha256).hexdigest()
