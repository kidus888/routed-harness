import pytest

from scripts.analysis.stats import (cost_ratio_ci, discordance, latency_stats, mde_paired, paired_diff_ci,
                                    percentile)


def test_mde_paired_n20_p20():
    assert mde_paired(0.2, 20) == pytest.approx(0.28, abs=0.01)


def test_mde_paired_n5_is_twice_n20():
    assert mde_paired(0.2, 5) == pytest.approx(2 * mde_paired(0.2, 20))


def test_paired_diff_identical_is_zero():
    d = {"t1": 1.0, "t2": 0.0, "t3": 1.0}
    assert paired_diff_ci(d, d) == (0.0, 0.0, 0.0)


def test_paired_diff_uses_shared_tasks_only():
    base = {"t1": 1.0, "t2": 1.0, "only_base": 0.0}
    other = {"t1": 0.0, "t2": 1.0, "only_other": 1.0}
    mean, lo, hi = paired_diff_ci(base, other)
    assert mean == pytest.approx(-0.5)
    assert -1.0 <= lo <= mean <= hi <= 0.0


def test_latency_p90():
    assert latency_stats(list(range(1, 11)))[1] == pytest.approx(9.1)
    assert percentile([4.0], 90) == 4.0


def test_discordance_counts_differing_tasks():
    assert discordance({"a": 1, "b": 0, "c": 1}, {"a": 1, "b": 1, "c": 0}) == (2, 3)


def _task(passes, trials, cost):
    return {"passes": passes, "trials": trials, "cost": cost, "cost_ref": cost}


def test_cost_ratio_half_when_other_costs_half():
    base = {"t1": _task(1, 1, 0.4), "t2": _task(1, 1, 0.2)}
    other = {"t1": _task(1, 1, 0.2), "t2": _task(1, 1, 0.1)}
    point, lo, hi = cost_ratio_ci(base, other)
    assert point == pytest.approx(0.5)
    assert lo == pytest.approx(0.5) and hi == pytest.approx(0.5)


def test_cost_ratio_nan_without_passes():
    base = {"t1": _task(0, 1, 0.4)}
    point, _, _ = cost_ratio_ci(base, base)
    assert point != point
