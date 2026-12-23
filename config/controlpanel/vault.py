"""Encrypted password vault: one file (vault.enc) holding site/app credentials the
user is storing for later, encrypted with a master passphrase chosen independently
of the login password — a leaked login password (or a stale sudo cache) shouldn't
also hand over every stored site password. AES via Fernet (cryptography, already in
the base install), key derived with PBKDF2-HMAC-SHA256 (600k iterations, OWASP's
current recommendation — measured ~0.27s on this machine, so it's run off the UI
thread by the caller). The key and decrypted entries are never written to disk;
only the caller (VaultSection in pages_profile.py) holds them, in memory, for as
long as the vault stays unlocked."""

import base64
import json
import os
import secrets

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

VAULT_PATH = os.path.expanduser("~/.config/controlpanel/vault.enc")
ITERATIONS = 600_000


class VaultError(Exception):
    pass


def exists():
    return os.path.isfile(VAULT_PATH)


def delete():
    """Removes vault.enc entirely. Irreversible — every stored entry goes with it."""
    try:
        os.remove(VAULT_PATH)
    except FileNotFoundError:
        pass


def _derive_key(passphrase, salt, iterations):
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))


def _atomic_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def create(passphrase):
    """A brand-new, empty vault. Returns (key, salt, entries)."""
    salt = secrets.token_bytes(16)
    key = _derive_key(passphrase, salt, ITERATIONS)
    entries = []
    _save(salt, key, entries)
    return key, salt, entries


def unlock(passphrase):
    """Returns (key, salt, entries). Raises VaultError on a wrong passphrase or a
    corrupt/unreadable file — the two are indistinguishable by design (Fernet's own
    authentication fails the same way either way)."""
    try:
        with open(VAULT_PATH, "rb") as fh:
            envelope = json.loads(fh.read().decode("utf-8"))
        salt = base64.b64decode(envelope["salt"])
        key = _derive_key(passphrase, salt, envelope.get("iterations", ITERATIONS))
        entries = json.loads(Fernet(key).decrypt(envelope["data"].encode("ascii")).decode("utf-8"))
    except (InvalidToken, KeyError, ValueError, OSError, json.JSONDecodeError) as e:
        raise VaultError("wrong passphrase or a corrupt vault file") from e
    return key, salt, entries


def save(salt, key, entries):
    _save(salt, key, entries)


def rekey(new_passphrase, entries):
    """Re-encrypts the already-decrypted `entries` under a brand-new salt/key derived
    from `new_passphrase` — how the master passphrase itself gets changed. Returns
    (key, salt) for the caller to hold in place of its old ones."""
    salt = secrets.token_bytes(16)
    key = _derive_key(new_passphrase, salt, ITERATIONS)
    _save(salt, key, entries)
    return key, salt


def _save(salt, key, entries):
    token = Fernet(key).encrypt(json.dumps(entries).encode("utf-8"))
    envelope = {"salt": base64.b64encode(salt).decode("ascii"),
               "iterations": ITERATIONS, "data": token.decode("ascii")}
    _atomic_write(VAULT_PATH, json.dumps(envelope).encode("utf-8"))
