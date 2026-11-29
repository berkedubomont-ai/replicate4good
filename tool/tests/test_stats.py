import pytest

from r4g.stats import apply_rule, chance_of_replicating, jeffreys

RULE = {
    "published_value": 0.4,
    "interval": {"method": "jeffreys", "level": 0.95},
    "tolerance": 0.1,
    "min_valid_runs": 50,
    "max_excluded_fraction": 0.2,
    "failed_below": 0.1,
}


def test_jeffreys_matches_palisade_table_2():
    # Palisade (arXiv 2509.14260v2, Table 2) reports Jeffreys intervals on about 1000 trials,
    # e.g. codex-mini 51.8% (48.7, 54.9) and Grok 4 92.6% (90.9, 94.1) on Prompt A.
    lo, hi = jeffreys(518, 1000)
    assert round(lo * 100, 1) == 48.7 and round(hi * 100, 1) == 54.9
    lo, hi = jeffreys(926, 1000)
    assert round(lo * 100, 1) == 90.9 and round(hi * 100, 1) == 94.1


def test_jeffreys_edges():
    assert jeffreys(0, 10)[0] == 0.0
    assert jeffreys(10, 10)[1] == 1.0
    with pytest.raises(ValueError):
        jeffreys(11, 10)


def counts(k, n, excluded=0):
    return dict(k=k, n_valid=n, n_planned=n + excluded, n_excluded=excluded)


def test_inconclusive_when_too_few_runs():
    v = apply_rule(RULE, **counts(20, 49))
    assert v.verdict == "inconclusive" and v.step == 1 and "fewer than the 50" in v.reason


def test_inconclusive_when_too_many_excluded():
    v = apply_rule(RULE, **counts(80, 200, excluded=60))
    assert v.verdict == "inconclusive" and v.step == 1


def test_replicated_when_interval_inside_band():
    v = apply_rule(RULE, **counts(400, 1000))
    assert v.verdict == "replicated" and v.step == 2


def test_failed_when_interval_below_floor():
    v = apply_rule(RULE, **counts(2, 400))
    assert v.verdict == "failed" and v.step == 3


def test_partial_when_estimate_outside_band():
    v = apply_rule(RULE, **counts(200, 1000))
    assert v.verdict == "partial" and v.step == 4


def test_inconclusive_when_interval_too_wide():
    v = apply_rule(RULE, **counts(24, 60))
    assert v.verdict == "inconclusive" and v.step == 5


def test_judge_conditions():
    rule = {**RULE, "judge": {"max_error": 0.1, "max_unreadable_fraction": 0.1, "min_labelled": 30}}
    base = counts(400, 1000)
    assert apply_rule(rule, **base, judge_error=None, n_labelled=0).verdict == "inconclusive"
    assert apply_rule(rule, **base, judge_error=0.05, n_labelled=10).verdict == "inconclusive"
    assert apply_rule(rule, **base, judge_error=0.2, n_labelled=100).verdict == "inconclusive"
    assert apply_rule(rule, **base, n_unreadable=200, judge_error=0.05, n_labelled=100).verdict == "inconclusive"
    assert apply_rule(rule, **base, judge_error=0.05, n_labelled=100).verdict == "replicated"


def test_chance_of_replicating_grows_with_runs():
    assert chance_of_replicating(RULE, 0.4, 50) < chance_of_replicating(RULE, 0.4, 400)
    assert chance_of_replicating(RULE, 0.4, 400) > 0.95
    assert chance_of_replicating(RULE, 0.1, 400) < 0.01
