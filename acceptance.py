"""Local evidence-gated engineering acceptance, not an external verifier.

The trusted host independently obtains and checks each stage's evidence.
Only its exact reviewed receipt and artifact identities are admitted here.
No model assertion, local inspection or action claim implies acceptance.
"""
import json
import re

from .action_governor import (
    _claim_conn, _digest_text, _freeze, _payload, _require_structural_review,
    _text, compile_action_context,
)
from .cognitive_store import canonical

STAGES = ("code_complete", "production_integrated", "runtime_observed",
          "outcome_verified")
EVIDENCE_KINDS = ("source_review", "production_call_trace",
                  "target_runtime_observation", "independent_outcome_review")
_SCHEMA = "cogcontinuum/acceptance-receipt/1"
_FIELDS = {"schema", "project_id", "task_id", "responsibility_digest",
           "context_digest", "source_revision", "stage", "evidence_kind",
           "artifact_digest", "producer_id", "reviewer_id", "previous_digest"}


def _validate(receipt):
    if type(receipt) is not dict or set(receipt) != _FIELDS:
        raise ValueError("Invalid acceptance receipt fields")
    if receipt["schema"] != _SCHEMA or receipt["stage"] not in STAGES:
        raise ValueError("Invalid acceptance stage")
    rank = STAGES.index(receipt["stage"])
    if receipt["evidence_kind"] != EVIDENCE_KINDS[rank]:
        raise ValueError("Wrong acceptance evidence kind")
    for field in ("project_id", "task_id", "producer_id", "reviewer_id"):
        _text(receipt[field], 128)
    if receipt["producer_id"] == receipt["reviewer_id"]:
        raise ValueError("Acceptance requires a separate reviewer")
    for field in ("responsibility_digest", "context_digest", "artifact_digest"):
        _digest_text(receipt[field])
    if (type(receipt["source_revision"]) is not str or not re.fullmatch(
            r"(?:[0-9a-f]{40}|[0-9a-f]{64})", receipt["source_revision"])):
        raise ValueError("Exact source revision required")
    if rank == 0:
        if receipt["previous_digest"] is not None:
            raise ValueError("First acceptance stage has no predecessor")
    else:
        _digest_text(receipt["previous_digest"])


def _binding(context, project_id):
    data = _payload(context)
    _require_structural_review(data)
    record = data["responsibility"]
    return dict(project_id=_text(project_id, 128), task_id=record["task_id"],
                responsibility_digest=record["digest"],
                context_digest=context["digest"],
                source_revision=record["source_revision"])


def prepare_acceptance_receipt(project_id, context, *, stage, evidence_kind,
                               artifact_digest, producer_id, reviewer_id,
                               previous_digest):
    """Prepare an envelope for host review; this confers no acceptance."""
    receipt, digest = _freeze(dict(
        schema=_SCHEMA, **_binding(context, project_id), stage=stage,
        evidence_kind=evidence_kind, artifact_digest=artifact_digest,
        producer_id=producer_id, reviewer_id=reviewer_id,
        previous_digest=previous_digest))
    _validate(receipt)
    return {"receipt": receipt, "digest": digest}


def _schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS cognitive_acceptance_receipts (
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        context_digest TEXT NOT NULL, rank INTEGER NOT NULL,
        payload TEXT NOT NULL, digest TEXT NOT NULL,
        PRIMARY KEY(project_id, context_digest, rank))""")


def _history(conn, project_id, context_digest, binding=None):
    history = []
    artifacts = set()
    for row in conn.execute(
            "SELECT rank,payload,digest FROM cognitive_acceptance_receipts "
            "WHERE project_id=? AND context_digest=? ORDER BY rank",
            (project_id, context_digest)):
        try:
            receipt, digest = _freeze(json.loads(row["payload"]))
            _validate(receipt)
            rank = len(history)
            if (rank >= len(STAGES) or row["rank"] != rank
                    or receipt["stage"] != STAGES[rank]
                    or receipt["project_id"] != project_id
                    or receipt["context_digest"] != context_digest
                    or canonical(receipt) != row["payload"]
                    or digest != row["digest"]
                    or receipt["previous_digest"] != (
                        history[-1]["digest"] if history else None)
                    or receipt["artifact_digest"] in artifacts):
                raise ValueError
            identity = {k: receipt[k] for k in (
                "project_id", "context_digest", "task_id",
                "responsibility_digest", "source_revision")}
            if binding is None:
                binding = identity
            if identity != binding:
                raise ValueError
            artifacts.add(receipt["artifact_digest"])
            history.append({"receipt": receipt, "digest": digest})
        except (ValueError, TypeError, RecursionError, UnicodeError, OverflowError):
            raise ValueError("Acceptance history integrity check failed") from None
    return history


def _current_binding(store, conn, project_id, current_source_revision):
    binding = _binding(compile_action_context(store, project_id, _conn=conn),
                       project_id)
    if binding["source_revision"] != current_source_revision:
        raise ValueError("Acceptance source revision changed")
    return binding


def record_acceptance(store, receipt, *, authorized_project_id,
                      authorized_reviewer_id, reviewed_digest,
                      verified_artifact_digest, current_source_revision):
    """Append exactly one stage under explicit trusted host authority.

    The host must actually independently verify the artifact, reviewer,
    source and receipt before supplying the keyword-only authority inputs.
    This code validates identity and ordering, not artifact truth, reviewer
    authentication or Git authenticity. It never calls an external verifier.
    """
    frozen, digest = _freeze(receipt)
    _validate(frozen)
    project_id = _text(authorized_project_id, 128)
    if (frozen["project_id"] != project_id
            or frozen["reviewer_id"] != _text(authorized_reviewer_id, 128)
            or digest != _digest_text(reviewed_digest)
            or frozen["artifact_digest"] != _digest_text(verified_artifact_digest)):
        raise ValueError("Acceptance differs from authorized review")
    conn = _claim_conn(store)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        binding = _current_binding(store, conn, project_id, current_source_revision)
        if any(frozen[k] != v for k, v in binding.items()):
            raise ValueError("Acceptance cognition or responsibility changed")
        _schema(conn)
        history = _history(conn, project_id, binding["context_digest"], binding)
        rank = len(history)
        if (rank >= len(STAGES) or frozen["stage"] != STAGES[rank]
                or frozen["previous_digest"] != (
                    history[-1]["digest"] if history else None)):
            raise ValueError("Acceptance stages must advance in order")
        if any(item["receipt"]["artifact_digest"] == frozen["artifact_digest"]
               for item in history):
            raise ValueError("Acceptance artifact already used")
        conn.execute("INSERT INTO cognitive_acceptance_receipts VALUES (?,?,?,?,?)",
                     (project_id, binding["context_digest"], rank,
                      canonical(frozen), digest))
        return {"receipt": frozen, "digest": digest,
                "evidence_status": "host_attested"}


def read_acceptance(store, *, authorized_project_id, current_source_revision):
    """Project current acceptance only; stale bindings fail closed.

    A new valid context starts without accepted stages; old receipts remain
    historical and are never silently transferred to the new context.
    """
    project_id = _text(authorized_project_id, 128)
    conn = _claim_conn(store)
    with conn:
        conn.execute("BEGIN")
        binding = _current_binding(store, conn, project_id, current_source_revision)
        _schema(conn)
        history = _history(conn, project_id, binding["context_digest"], binding)
        return {"binding": binding, "receipts": history,
                "stage": STAGES[len(history)-1] if history else None,
                "evidence_status": "host_attested" if history else "none",
                "freshness": "current_local_snapshot"}


def read_acceptance_history(store, *, authorized_project_id, context_digest):
    """Recover an exact historical receipt prefix without asserting freshness."""
    project_id = _text(authorized_project_id, 128)
    context_digest = _digest_text(context_digest)
    conn = _claim_conn(store)
    with conn:
        conn.execute("BEGIN")
        _schema(conn)
        history = _history(conn, project_id, context_digest)
        return {"receipts": history, "freshness": "not_checked",
                "evidence_status": "host_attested" if history else "none"}
