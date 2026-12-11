"""Budgeted Proof of Cognitive Contribution (PoCC) test-credit settlement.

All review identities, scores and sponsorship are trusted-host declarations.
No cryptographic reviewer authentication, economic value, trade, cash
redemption, token issuance or external execution authorization is implied.
"""
from contextlib import contextmanager
import hashlib
import json
import re
import sqlite3

KINDS = ("compute", "inference", "memory", "cognition", "verification", "research")
METRICS = ("quality", "novelty", "evidence", "utility")
MAX_POINTS = 10**12
MAX_CLAIMS = 4096


def _hex(value):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("Invalid digest or identity")
    return value


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _pool(spec):
    if type(spec) is not dict or set(spec) != {"task_id", "budgets", "reviewers", "quorum"}:
        raise ValueError("Invalid pool specification")
    task = _hex(spec["task_id"])
    budgets = spec["budgets"]
    if (type(budgets) is not dict or not budgets or set(budgets) - set(KINDS)
            or any(type(n) is not int or not 0 <= n <= MAX_POINTS for n in budgets.values())
            or not 0 < sum(budgets.values()) <= MAX_POINTS):
        raise ValueError("Invalid bounded point budget")
    reviewers = spec["reviewers"]
    if (type(reviewers) not in (tuple, list) or not 2 <= len(reviewers) <= 128
            or any(_hex(v) != v for v in reviewers) or len(set(reviewers)) != len(reviewers)):
        raise ValueError("Invalid reviewer allowlist")
    quorum = spec["quorum"]
    if type(quorum) is not int or not 2 <= quorum <= len(reviewers):
        raise ValueError("Invalid review quorum")
    return {"task_id": task, "budgets": dict(sorted(budgets.items())),
            "reviewers": sorted(reviewers), "quorum": quorum}


def prepare_pool(spec):
    """Review a finite allocation; this digest is not sponsorship or consent."""
    return _digest(["cogcontinuum/test-credit-pool/1", _pool(spec)])


def _contribution(pool, claim):
    fields = {"worker", "kind", "result_digest", "scores"}
    if type(claim) is not dict or set(claim) != fields:
        raise ValueError("Invalid contribution fields")
    worker, result = _hex(claim["worker"]), _hex(claim["result_digest"])
    if claim["kind"] not in pool["budgets"]:
        raise ValueError("Unfunded contribution kind")
    scores = claim["scores"]
    if (type(scores) is not dict or set(scores) != set(METRICS)
            or any(type(n) is not int or not 0 <= n <= 10000 for n in scores.values())):
        raise ValueError("Invalid basis-point scores")
    return {"worker": worker, "kind": claim["kind"], "result_digest": result,
            "scores": dict(scores)}


def prepare_contribution(spec, contribution):
    pool = _pool(spec)
    claim = _contribution(pool, contribution)
    return _digest(["cogcontinuum/test-credit-review/1", prepare_pool(pool), claim])


def _freeze(spec, claims):
    pool = _pool(spec)
    if type(claims) not in (list, tuple) or len(claims) > MAX_CLAIMS:
        raise ValueError("Invalid bounded contribution collection")
    seen_results, frozen = set(), []
    for item in claims:
        if type(item) is not dict or set(item) != {"contribution", "reviews"}:
            raise ValueError("Invalid reviewed contribution")
        claim = _contribution(pool, item["contribution"])
        identity = prepare_contribution(pool, claim)
        if claim["result_digest"] in seen_results:
            raise ValueError("Duplicate result within task")
        seen_results.add(claim["result_digest"])
        reviews = item["reviews"]
        if type(reviews) not in (tuple, list) or not pool["quorum"] <= len(reviews) <= len(pool["reviewers"]):
            raise ValueError("Review quorum not met")
        admitted = set()
        for review in reviews:
            if type(review) is not dict or set(review) != {"reviewer", "approved_digest"}:
                raise ValueError("Invalid review receipt")
            reviewer = _hex(review["reviewer"])
            if (reviewer == claim["worker"] or reviewer not in pool["reviewers"]
                    or reviewer in admitted or _hex(review["approved_digest"]) != identity):
                raise ValueError("Unapproved, duplicate or self review")
            admitted.add(reviewer)
        frozen.append({"contribution": claim, "proof_digest": identity,
                       "reviewers": sorted(admitted)})
    frozen.sort(key=lambda item: item["proof_digest"])
    return pool, frozen


def prepare_settlement(spec, claims):
    pool, frozen = _freeze(spec, claims)
    return _digest(["cogcontinuum/test-credit-settlement/1", prepare_pool(pool), frozen])


def _allocate(pool, claims):
    """Largest-remainder allocation using exact integer arithmetic."""
    rows = []
    remaining = {}
    for kind, budget in pool["budgets"].items():
        eligible = []
        for item in claims:
            claim = item["contribution"]
            if claim["kind"] != kind:
                continue
            value = 1
            for factor in METRICS:
                value *= claim["scores"][factor]
            eligible.append((item, value))
        total = sum(value for _, value in eligible)
        if total == 0 or budget == 0:
            remaining[kind] = budget
            continue
        assigned, paid = [], 0
        for item, value in eligible:
            if not value:
                continue
            points, remainder = divmod(budget * value, total)
            paid += points
            assigned.append([item, points, remainder])
        # Largest remainder, ties deterministically broken by the frozen proof.
        assigned.sort(key=lambda row: (-row[2], row[0]["proof_digest"]))
        for index in range(budget - paid):
            assigned[index][1] += 1
        for item, points, _ in assigned:
            if points:
                claim = item["contribution"]
                rows.append({"worker": claim["worker"], "kind": kind,
                             "proof_digest": item["proof_digest"],
                             "result_digest": claim["result_digest"], "points": points})
        remaining[kind] = 0
    rows.sort(key=lambda row: row["proof_digest"])
    awarded = sum(row["points"] for row in rows)
    budget = sum(pool["budgets"].values())
    if awarded + sum(remaining.values()) != budget:
        raise RuntimeError("Point conservation violation")
    return {"schema": "cogcontinuum/test-credit-result/1", "task_id": pool["task_id"],
            "budget": budget, "awarded": awarded, "unallocated": remaining,
            "allocations": rows, "review_trust": "host_attested_not_authenticated",
            "unit": "nontransferable_test_points"}


@contextmanager
def _txn(path):
    db = sqlite3.connect(path, isolation_level=None, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    finally:
        db.close()


class TestCreditLedger:
    """Private operator-controlled test ledger; no wallet, transfers or mint API."""
    __test__ = False

    def __init__(self, path):
        self.path = str(path)
        with _txn(self.path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS pools (
                task_id TEXT PRIMARY KEY, spec TEXT NOT NULL, pool_digest TEXT NOT NULL,
                plan_digest TEXT, result TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS awards (
                task_id TEXT NOT NULL REFERENCES pools(task_id),
                proof_digest TEXT NOT NULL, worker TEXT NOT NULL,
                points INTEGER NOT NULL CHECK(points>0), PRIMARY KEY(task_id,proof_digest))""")

    def fund(self, spec, *, approved_pool_digest):
        """Declare a capped experimental budget once for this task."""
        pool = _pool(spec)
        identity = prepare_pool(pool)
        if _hex(approved_pool_digest) != identity:
            raise ValueError("Unapproved test point pool")
        with _txn(self.path) as db:
            if db.execute("SELECT 1 FROM pools WHERE task_id=?", (pool["task_id"],)).fetchone():
                raise ValueError("Task pool already exists")
            db.execute("INSERT INTO pools(task_id,spec,pool_digest) VALUES (?,?,?)",
                       (pool["task_id"], _json(pool), identity))
        return identity

    def settle(self, spec, claims, *, approved_plan_digest):
        """Freeze once, independently approve, settle atomically and idempotently."""
        pool, frozen = _freeze(spec, claims)
        pool_digest = prepare_pool(pool)
        plan = _digest(["cogcontinuum/test-credit-settlement/1", pool_digest, frozen])
        if _hex(approved_plan_digest) != plan:
            raise ValueError("Unapproved settlement plan")
        result = _allocate(pool, frozen)
        raw = _json(result)
        with _txn(self.path) as db:
            row = db.execute("SELECT * FROM pools WHERE task_id=?", (pool["task_id"],)).fetchone()
            if row is None or row["spec"] != _json(pool) or row["pool_digest"] != pool_digest:
                raise ValueError("Unknown or changed test point pool")
            if row["plan_digest"] is not None:
                if row["plan_digest"] != plan or row["result"] != raw:
                    raise ValueError("Task already settled with another plan")
                return result
            for award in result["allocations"]:
                db.execute("INSERT INTO awards VALUES (?,?,?,?)",
                           (pool["task_id"], award["proof_digest"], award["worker"], award["points"]))
            db.execute("UPDATE pools SET plan_digest=?,result=? WHERE task_id=?",
                       (plan, raw, pool["task_id"]))
            return result

    def earned(self, worker):
        """Cumulative experimental points, not a spendable monetary balance."""
        worker = _hex(worker)
        with _txn(self.path) as db:
            return sum(row[0] for row in db.execute("SELECT points FROM awards WHERE worker=?", (worker,)))
