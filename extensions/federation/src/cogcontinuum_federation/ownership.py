"""A single authoritative local commitment coordinator, not consensus.

No automatic failover, leases, or arbitrary external-effect execution.
Every authoritative commitment must be admitted by this same durable
coordinator. A disconnected writer has no independent commit authority.
"""
from pathlib import Path

from .identity import hex_value
from .ledger import _project, _transaction

MAX_EPOCH = 2**63 - 2


class CommitmentCoordinator:
    def __init__(self, path):
        self.path = str(Path(path).resolve())
        with _transaction(self.path) as c:
            c.execute("""CREATE TABLE IF NOT EXISTS ownership (
                domain TEXT PRIMARY KEY, owner TEXT NOT NULL, epoch INTEGER NOT NULL)""")
            c.execute("""CREATE TABLE IF NOT EXISTS commitments (
                domain TEXT NOT NULL REFERENCES ownership(domain),
                action_id TEXT NOT NULL, owner TEXT NOT NULL, epoch INTEGER NOT NULL,
                payload_digest TEXT NOT NULL, PRIMARY KEY(domain,action_id))""")

    def initialize(self, domain, owner):
        domain, owner = _project(domain), hex_value(owner)
        with _transaction(self.path) as c:
            if c.execute("SELECT 1 FROM ownership WHERE domain=?", (domain,)).fetchone():
                raise ValueError("Ownership already initialized")
            c.execute("INSERT INTO ownership VALUES (?,?,1)", (domain, owner))
        return 1

    @staticmethod
    def _current(c, domain, owner, epoch):
        if type(epoch) is not int or not 1 <= epoch <= MAX_EPOCH:
            raise ValueError("Invalid fencing epoch")
        row = c.execute("SELECT owner,epoch FROM ownership WHERE domain=?",
                        (_project(domain),)).fetchone()
        if row is None or (row["owner"], row["epoch"]) != (hex_value(owner), epoch):
            raise ValueError("Stale execution owner or epoch")

    def handoff(self, domain, *, expected_owner, expected_epoch, successor):
        """Explicit host-reviewed compare-and-swap; no authority from a model."""
        successor = hex_value(successor)
        if successor == expected_owner:
            raise ValueError("Handoff requires a different owner")
        with _transaction(self.path) as c:
            self._current(c, domain, expected_owner, expected_epoch)
            if expected_epoch == MAX_EPOCH:
                raise ValueError("Fencing epoch exhausted")
            epoch = expected_epoch + 1
            c.execute("UPDATE ownership SET owner=?,epoch=? WHERE domain=?",
                      (successor, epoch, domain))
        return epoch

    def commit(self, domain, *, owner, epoch, action_id, payload_digest):
        """Record one commitment, not proof of an external action or its outcome."""
        action_id, payload_digest = hex_value(action_id), hex_value(payload_digest)
        with _transaction(self.path) as c:
            self._current(c, domain, owner, epoch)
            row = c.execute("SELECT * FROM commitments WHERE domain=? AND action_id=?",
                            (domain, action_id)).fetchone()
            if row is not None:
                if row["payload_digest"] != payload_digest:
                    raise ValueError("Conflicting action identity")
                return "already_committed"
            c.execute("INSERT INTO commitments VALUES (?,?,?,?,?)",
                      (domain, action_id, owner, epoch, payload_digest))
            return "committed"
