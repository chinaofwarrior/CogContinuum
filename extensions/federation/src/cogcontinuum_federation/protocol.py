"""Versioned, canonical, recipient-bound signed Passport event wire format."""
import hashlib
import json

from cryptography.exceptions import InvalidSignature

from .identity import hex_value, public_hex, public_key, subject_id

SCHEMA = "cogcontinuum/federation/passport-event/1"
MAX_WIRE_BYTES = 16 * 1024 * 1024
MAX_SEQUENCE = 2**63 - 2
_DOMAIN = b"cogcontinuum/federation/signature/1\0"
_FIELDS = {"schema", "origin", "recipient", "channel", "sequence",
           "previous", "bundle"}


def canonical(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("Invalid canonical JSON") from exc
    if len(raw) > MAX_WIRE_BYTES:
        raise ValueError("Federation wire limit exceeded")
    return raw


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _constant(_):
    raise ValueError("Non-finite JSON value")


def decode(raw):
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_WIRE_BYTES:
        raise ValueError("Invalid federation wire size")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                           parse_constant=_constant)
        if canonical(value) != raw:
            raise ValueError("Noncanonical federation wire")
        return value
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("Invalid federation wire") from exc


def snapshot_bundle(bundle):
    # This envelope check is not the authoritative Passport schema validator.
    bundle = decode(canonical(bundle))
    if (type(bundle) is not dict or set(bundle) != {"payload", "digest"}
            or type(bundle["payload"]) is not dict):
        raise ValueError("Invalid Passport envelope")
    if digest(bundle["payload"]) != hex_value(bundle["digest"]):
        raise ValueError("Passport digest mismatch")
    return bundle


def _validate_payload(p):
    if type(p) is not dict or set(p) != _FIELDS or p["schema"] != SCHEMA:
        raise ValueError("Invalid federation event schema")
    for field in ("origin", "recipient", "channel"):
        hex_value(p[field])
    if p["origin"] == p["recipient"]:
        raise ValueError("Self-addressed federation event")
    seq = p["sequence"]
    if type(seq) is not int or not 1 <= seq <= MAX_SEQUENCE:
        raise ValueError("Invalid event sequence")
    if seq == 1:
        if p["previous"] is not None:
            raise ValueError("Invalid genesis parent")
    else:
        hex_value(p["previous"])
    snapshot_bundle(p["bundle"])


def make_payload(origin, recipient, channel, sequence, previous, bundle):
    p = dict(schema=SCHEMA, origin=origin, recipient=recipient, channel=channel,
             sequence=sequence, previous=previous, bundle=snapshot_bundle(bundle))
    _validate_payload(p)
    return p


def seal(key, payload):
    # Detach once so a mutable caller cannot change the signed snapshot.
    p = decode(canonical(payload))
    _validate_payload(p)
    if subject_id(public_hex(key)) != p["origin"]:
        raise ValueError("Origin key mismatch")
    raw = canonical(p)
    return canonical({"payload": p, "event_id": hashlib.sha256(raw).hexdigest(),
                      "signature": key.sign(_DOMAIN + raw).hex()})


def inspect(raw):
    envelope = decode(raw)
    if type(envelope) is not dict or set(envelope) != {"payload", "event_id", "signature"}:
        raise ValueError("Invalid signed envelope")
    p = envelope["payload"]
    _validate_payload(p)
    if digest(p) != hex_value(envelope["event_id"]):
        raise ValueError("Event digest mismatch")
    hex_value(envelope["signature"], 128)
    return envelope


def verify(raw, pinned_public_key):
    envelope = inspect(raw)
    p = envelope["payload"]
    if subject_id(pinned_public_key) != p["origin"]:
        raise ValueError("Pinned origin mismatch")
    try:
        public_key(pinned_public_key).verify(
            bytes.fromhex(envelope["signature"]), _DOMAIN + canonical(p))
    except InvalidSignature as exc:
        raise ValueError("Invalid event signature") from exc
    return envelope
