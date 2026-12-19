"""At-rest encryption for OAuth tokens.

Uses Fernet (AES-128-CBC + HMAC-SHA256) with a key derived from
``SECRET_KEY``. Tokens are encrypted only inside the service layer and are
never returned to callers, logged, or exposed in API responses.
"""
import base64
import hashlib

from cryptography.fernet import Fernet
from django.conf import settings


def _fernet_key() -> bytes:
    material = hashlib.sha256(str(settings.SECRET_KEY).encode("utf-8")).digest()
    return base64.urlsafe_b64encode(material)


def encrypt_token(token: str) -> str:
    if not token:
        return ""
    return Fernet(_fernet_key()).encrypt(token.encode("utf-8")).decode("utf-8")


def decrypt_token(encrypted: str) -> str:
    if not encrypted:
        return ""
    return Fernet(_fernet_key()).decrypt(encrypted.encode("utf-8")).decode("utf-8")
