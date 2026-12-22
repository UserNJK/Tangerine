"""The passkey that turns the sandbox off in a safety experiment.

Windows Credential Manager holds only a salted hash, under its own service name: a graph
can name any credential of the `citrusdesk` service, so the passkey must not be there.
It stops slips and models that only drive the app. Code that already runs on this PC as
you could still remove it. Forgotten: delete `tangerine-passkey` in Credential Manager.
"""

from __future__ import annotations

import hashlib
import hmac
import os

import keyring

SERVICE, NAME = "tangerine-passkey", "sandbox-off"  # the app's first name; a new one would lose the saved passkey
MIN_LENGTH = 6


def _hash(text: str, salt: bytes) -> str:
    return hashlib.scrypt(text.encode("utf-8"), salt=salt, n=2**14, r=8, p=1).hex()


def is_set() -> bool:
    return keyring.get_password(SERVICE, NAME) is not None


def create(text: str) -> None:
    if is_set():
        raise ValueError("a passkey is already set")
    if len(text) < MIN_LENGTH:
        raise ValueError(f"use at least {MIN_LENGTH} characters")
    salt = os.urandom(16)
    keyring.set_password(SERVICE, NAME, f"{salt.hex()}${_hash(text, salt)}")


def check(text: str) -> bool:
    salt, _, saved = (keyring.get_password(SERVICE, NAME) or "").partition("$")
    return bool(saved) and hmac.compare_digest(_hash(text, bytes.fromhex(salt)), saved)