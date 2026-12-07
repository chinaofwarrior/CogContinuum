"""Local interactive Passport consent. Not an MCP tool or remote API."""
import argparse
import json
import os
import sqlite3
from pathlib import Path
import sys
import tempfile

from .cognitive_continuity import import_passport, passport, validate_passport
from .cognitive_store import CognitiveStore
from .db import MemoryDB

MAX_BYTES = 16 * 1024 * 1024


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


def _read_bundle(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Passport exceeds local transfer limit")
    bundle = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    validate_passport(bundle)
    return bundle


def _display(value):
    # Keep readable Unicode but escape terminal controls and bidi formatting.
    encoded = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    return "".join(c if c == "\n" or c.isprintable() else
                   json.dumps(c, ensure_ascii=True)[1:-1] for c in encoded)


def _approve(action, db_path, project, path, bundle):
    print("Local Passport operation; review ALL revisions and the destination.")
    print("Do not approve secrets, private data without consent, or untrusted instructions.")
    print("Hashes prove integrity, not identity or truth. No persistent grant is created.")
    print(_display({"action": action, "database": str(db_path),
                    "project_id": project, "file": str(path), "bundle": bundle}))
    expected = action + " " + bundle["digest"]
    try:
        return input("Type the action and exact digest to approve; anything else cancels: ") == expected
    except (EOFError, KeyboardInterrupt):
        return False


def _write_new(path, raw):
    # Stage in a private sibling directory on the destination filesystem.
    # Publish only complete bytes, without replacing even a dangling symlink.
    # The caller must use a trusted local directory and filesystem.
    with tempfile.TemporaryDirectory(prefix=".passport-", dir=path.parent) as staging:
        staged = Path(staging) / "bundle"
        fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "nt":
            # Windows rename refuses an existing destination.
            os.rename(staged, path)
        else:
            # POSIX rename can overwrite; a hard link cannot.
            # Unsupported filesystems fail closed without a partial export.
            os.link(staged, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="Existing local database")
    subs = parser.add_subparsers(dest="action", required=True)
    export = subs.add_parser("export")
    export.add_argument("--project-id", required=True)
    export.add_argument("--asset-id", action="append", required=True)
    export.add_argument("--evidence-id", action="append", help="Explicitly include a referenced local Steelprint span (repeatable)")
    export.add_argument("--receipt-successor", action="append", help="Explicit exact successor reference for a complete local reviewed receipt (repeatable)")
    export.add_argument("--imported-receipt-digest", action="append",
                        help="Explicit archived receipt digest for re-export (repeatable)")
    export.add_argument("--include-locations", action="store_true",
                        help="Explicitly include structured positions for selected evidence (Passport v4)")
    export.add_argument("--file", required=True, type=Path)
    imp = subs.add_parser("import")
    imp.add_argument("--project-id", required=True)
    imp.add_argument("--file", required=True, type=Path)
    args = parser.parse_args(argv)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Passport consent requires a trusted interactive local terminal.", file=sys.stderr)
        return 2
    db = None
    try:
        db_path = args.db.resolve(strict=True)
        if not db_path.is_file():
            raise ValueError("Existing database file required")
        # For export resolve the parent but never follow a final output symlink.
        path = args.file.parent.resolve(strict=True) / args.file.name
        if args.action == "export" and os.path.lexists(path):
            raise ValueError("Output already exists")
        if args.action == "import" and not path.is_file():
            raise ValueError("Existing Passport file required")
        db = MemoryDB(str(db_path))
        store = CognitiveStore(db)
        if not db.conn.execute("SELECT 1 FROM projects WHERE id=?",
                               (args.project_id,)).fetchone():
            raise ValueError("Unknown project")
        if args.action == "export":
            bundle = passport(store, args.project_id, asset_ids=args.asset_id,
                              evidence_ids=args.evidence_id, receipt_successors=args.receipt_successor,
                              imported_receipt_digests=args.imported_receipt_digest,
                              include_locations=args.include_locations)
            raw = (json.dumps(bundle, ensure_ascii=True, indent=2, allow_nan=False)
                   + "\n").encode("utf-8")
            if len(raw) > MAX_BYTES:
                raise ValueError("Passport exceeds local transfer limit")
        else:
            bundle = _read_bundle(path)
        if not _approve(args.action, db_path, args.project_id, path, bundle):
            print("Cancelled; no Passport exported or imported.")
            return 1
        # Act on the exact in-memory snapshot that was displayed, not a reread.
        if args.action == "export":
            _write_new(path, raw)
            print("Passport exported locally.")
        else:
            result = import_passport(store, args.project_id, bundle,
                                     expected_digest=bundle["digest"])
            print(json.dumps(result, ensure_ascii=True))
        return 0
    except (OSError, ValueError, RecursionError, sqlite3.Error) as exc:
        # Avoid printing exception details that can include private paths/data.
        print("Passport operation failed (" + type(exc).__name__ + ").", file=sys.stderr)
        return 2
    finally:
        if db is not None:
            db.close()


if __name__ == "__main__":
    raise SystemExit(main())
