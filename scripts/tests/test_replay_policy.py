import json

from scripts.analysis.replay_policy import drop_error_replies, modelled_cost, switches


def _msg(stop):
    return json.dumps({"type": "message", "message": {"role": "assistant", "stopReason": stop}})


def _dec(n, reason, level="call"):
    return json.dumps({"decisionId": f"d{n}", "reason": reason, "ts": f"t{n}", "level": level})


def test_drop_error_replies_removes_refused_requests_and_carries_reason():
    session = [json.dumps({"type": "session"}), json.dumps({"type": "message", "message": {"role": "user"}}),
               _msg("toolUse"), _msg("error"), _msg("error"), _msg("toolUse")]
    decisions = [_dec(1, "user"), _dec(2, "continuation"), _dec(3, "retry"), _dec(4, "retry"),
                 _dec(9, "subtask", level="subtask")]
    s, d, dropped = drop_error_replies(session, decisions)
    assert dropped == 2
    assert [json.loads(x)["message"]["stopReason"] for x in s if json.loads(x).get("type") == "message"
            and json.loads(x)["message"]["role"] == "assistant"] == ["toolUse", "toolUse"]
    kept = [json.loads(x) for x in d]
    assert [k["decisionId"] for k in kept] == ["d1", "d4", "d9"]
    # the retry that succeeded takes over the reason and time of the first request of its chain
    assert kept[1]["reason"] == "continuation" and kept[1]["ts"] == "t2"


def test_drop_error_replies_keeps_files_without_errors():
    session = [_msg("toolUse"), _msg("stop")]
    decisions = [_dec(1, "user"), _dec(2, "continuation")]
    s, d, dropped = drop_error_replies(session, decisions)
    assert dropped == 0 and s == session and [json.loads(x) for x in d] == [json.loads(x) for x in decisions]


PRICES = {"m/small": {"input": 1.0, "cacheRead": 0.1, "output": 2.0},
          "m/large": {"input": 10.0, "cacheRead": 1.0, "output": 20.0}}
TIERS = {"small": "m/small", "large": "m/large"}


def test_modelled_cost_counts_cache_only_on_the_same_tier():
    u = [{"input": 1_000_000, "cacheRead": 0, "output": 0}, {"input": 0, "cacheRead": 1_000_000, "output": 0}]
    assert modelled_cost(["small", "small"], u, TIERS, PRICES) == 1.0 + 0.1
    # after a switch the cache-read tokens are paid as uncached input on the new tier
    assert modelled_cost(["small", "large"], u, TIERS, PRICES) == 1.0 + 10.0


def test_switches():
    assert switches(["small", "small", "large", "large", "small"]) == 2
