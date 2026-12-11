from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest

from cogcontinuum_economy.rewards import (
    TestCreditLedger, prepare_pool, prepare_contribution, prepare_settlement,
)


def pool(budget=11):
    return {"task_id": "a"*64, "budgets": {"cognition": budget, "verification": 5},
            "reviewers": ["1"*64, "2"*64, "3"*64], "quorum": 2}


def claim(spec, worker, result, utility=10000, kind="cognition"):
    contribution = {"worker": worker*64, "kind": kind, "result_digest": result*64,
                    "scores": {"quality": 10000, "novelty": 10000,
                               "evidence": 10000, "utility": utility}}
    pin = prepare_contribution(spec, contribution)
    return {"contribution": contribution, "reviews": [
        {"reviewer": "1"*64, "approved_digest": pin},
        {"reviewer": "2"*64, "approved_digest": pin}]}


def settle(ledger, spec, claims):
    return ledger.settle(spec, claims, approved_plan_digest=prepare_settlement(spec, claims))


def test_exact_budget_rounding_and_restart_idempotence(tmp_path):
    spec = pool()
    claims = [claim(spec, "b", "4"), claim(spec, "c", "5"), claim(spec, "d", "6", utility=0)]
    path = tmp_path / "credits.db"
    ledger = TestCreditLedger(path)
    ledger.fund(spec, approved_pool_digest=prepare_pool(spec))
    result = settle(ledger, spec, claims)
    assert result["budget"] == 16
    assert result["awarded"] == 11
    assert result["unallocated"] == {"cognition": 0, "verification": 5}
    assert sorted(row["points"] for row in result["allocations"]) == [5, 6]
    assert ledger.earned("d"*64) == 0
    ledger = TestCreditLedger(path)
    assert settle(ledger, spec, list(reversed(claims))) == result
    assert ledger.earned("b"*64) + ledger.earned("c"*64) == 11
    with pytest.raises(ValueError, match="already settled"):
        settle(ledger, spec, claims[:1])


@pytest.mark.parametrize("defect", ["self", "duplicate_reviewer", "wrong_pin", "unlisted", "score"])
def test_review_scope_rejects_unapproved_claims(defect):
    spec = pool()
    item = claim(spec, "b", "4")
    if defect == "self":
        item["reviews"][0]["reviewer"] = "b"*64
    elif defect == "duplicate_reviewer":
        item["reviews"][1] = dict(item["reviews"][0])
    elif defect == "wrong_pin":
        item["reviews"][0]["approved_digest"] = "0"*64
    elif defect == "unlisted":
        item["reviews"][0]["reviewer"] = "f"*64
    else:
        item["contribution"]["scores"]["quality"] = 10001
    with pytest.raises(ValueError):
        prepare_settlement(spec, [item])


def test_duplicate_result_and_pool_tamper(tmp_path):
    spec = pool()
    a, b = claim(spec, "b", "4"), claim(spec, "c", "4", kind="verification")
    with pytest.raises(ValueError, match="Duplicate result"):
        prepare_settlement(spec, [a, b])
    ledger = TestCreditLedger(tmp_path / "credits.db")
    with pytest.raises(ValueError, match="Unapproved"):
        ledger.fund(spec, approved_pool_digest="0"*64)
    ledger.fund(spec, approved_pool_digest=prepare_pool(spec))
    changed = pool(100)
    with pytest.raises(ValueError, match="changed"):
        settle(ledger, changed, [claim(changed, "b", "4")])
    with pytest.raises(ValueError, match="Unapproved"):
        ledger.settle(spec, [a], approved_plan_digest="0"*64)
    assert ledger.earned("b"*64) == 0


def test_empty_or_zero_value_does_not_issue_points(tmp_path):
    spec = pool()
    ledger = TestCreditLedger(tmp_path / "credits.db")
    ledger.fund(spec, approved_pool_digest=prepare_pool(spec))
    result = settle(ledger, spec, [claim(spec, "b", "4", utility=0)])
    assert result["awarded"] == 0 and sum(result["unallocated"].values()) == 16


def test_concurrent_settlement_never_double_awards(tmp_path):
    spec = pool()
    ledger = TestCreditLedger(tmp_path / "credits.db")
    ledger.fund(spec, approved_pool_digest=prepare_pool(spec))
    claims = [claim(spec, "b", "4"), claim(spec, "c", "5")]
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: settle(ledger, spec, claims), range(2)))
    assert results[0] == results[1]
    assert ledger.earned("b"*64) + ledger.earned("c"*64) == 11
