"""Ed25519 key identity, not proof of personhood or independent judgment.

A trusted operator must protect, pin and authenticate keys out of band.
No key storage, external transfer or implicit enrollment is performed here.
"""
import hashlib
import re

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)


def hex_value(value, size=64):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{%d}" % size, value) is None:
        raise ValueError("Invalid hexadecimal identity")
    return value


def new_key():
    return Ed25519PrivateKey.generate()


def private_bytes(key):
    """Explicit export for a trusted local key custodian. Never log this."""
    return key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())


def load_private(raw):
    if type(raw) is not bytes or len(raw) != 32:
        raise ValueError("Invalid Ed25519 private key")
    return Ed25519PrivateKey.from_private_bytes(raw)


def public_hex(key):
    return key.public_key().public_bytes(serialization.Encoding.Raw,
                                         serialization.PublicFormat.Raw).hex()


def public_key(value):
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(hex_value(value)))


def subject_id(value):
    return hashlib.sha256(b"cogcontinuum/subject/1\0" +
                          bytes.fromhex(hex_value(value))).hexdigest()
