"""Encryption at rest for Gmail OAuth tokens (Fernet: AES-128-CBC + HMAC).

TOKEN_ENCRYPTION_KEY may be any long random string; the actual Fernet key is derived from it.
Several comma-separated values enable rotation: the first encrypts, all of them can decrypt."""
import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from backend.app import config

log = logging.getLogger("daywell.crypto")
PREFIX = "enc:v1:"


class DecryptionError(Exception):
    pass


def _fernet() -> MultiFernet | None:
    secrets_ = [k.strip() for k in config.TOKEN_ENCRYPTION_KEY.split(",") if k.strip()]
    if not secrets_:
        return None
    keys = [Fernet(base64.urlsafe_b64encode(hashlib.sha256(k.encode()).digest())) for k in secrets_]
    return MultiFernet(keys)


def enabled() -> bool:
    return _fernet() is not None


def encrypt(plaintext: str) -> str:
    f = _fernet()
    if f is None:  # local development without a key: stored as-is (main.py refuses this in production)
        return plaintext
    return PREFIX + f.encrypt(plaintext.encode()).decode()


def is_encrypted(value: str) -> bool:
    return value.startswith(PREFIX)


def decrypt(stored: str) -> str:
    """Returns plaintext. Values written before encryption was enabled are returned unchanged."""
    if not is_encrypted(stored):
        return stored
    f = _fernet()
    if f is None:
        raise DecryptionError("Stored tokens are encrypted but TOKEN_ENCRYPTION_KEY is not set.")
    try:
        return f.decrypt(stored[len(PREFIX):].encode()).decode()
    except InvalidToken as exc:
        raise DecryptionError("Stored tokens can't be decrypted with TOKEN_ENCRYPTION_KEY. "
                              "Reconnect this account, or restore the previous key.") from exc


def encrypt_existing(db) -> int:
    """Encrypt plaintext tokens, and re-encrypt ones written under an older key with the newest key."""
    from backend.app import models

    if not enabled():
        return 0
    changed = 0
    for account in db.query(models.EmailAccount).all():
        try:
            plain = decrypt(account.credentials_json)
        except DecryptionError:
            log.warning("Could not decrypt tokens for account %s; leaving as is", account.id)
            continue
        fresh = encrypt(plain)
        # Fernet output is randomised, so only rewrite when something actually needs to change.
        if not is_encrypted(account.credentials_json) or _needs_rotation(account.credentials_json):
            account.credentials_json = fresh
            changed += 1
    db.commit()
    return changed


def _needs_rotation(stored: str) -> bool:
    keys = [k.strip() for k in config.TOKEN_ENCRYPTION_KEY.split(",") if k.strip()]
    if len(keys) < 2:
        return False
    newest = Fernet(base64.urlsafe_b64encode(hashlib.sha256(keys[0].encode()).digest()))
    try:
        newest.decrypt(stored[len(PREFIX):].encode())
        return False
    except InvalidToken:
        return True
