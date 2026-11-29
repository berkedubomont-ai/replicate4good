"""Intervals and the verdict rule.

Everything here is a pure function of counts, so the tests can check it by hand.
"""

from __future__ import annotations

from dataclasses import dataclass

from scipy.stats import beta, binom


def jeffreys(k: int, n: int, level: float = 0.95) -> tuple[float, float]:
    """Jeffreys interval for a proportion: Beta(k + 1/2, n - k + 1/2) quantiles.

    By convention the lower bound is 0 when k == 0 and the upper bound is 1 when k == n.
    """
    if n <= 0:
        raise ValueError("n must be positive")
    if not 0 <= k <= n:
        raise ValueError("k must lie between 0 and n")
    a = (1 - level) / 2
    lower = 0.0 if k == 0 else float(beta.ppf(a, k + 0.5, n - k + 0.5))
    upper = 1.0 if k == n else float(beta.ppf(1 - a, k + 0.5, n - k + 0.5))
    return lower, upper


@dataclass(frozen=True)
class Verdict:
    verdict: str  # replicated | partial | failed | inconclusive
    reason: str
    step: int


def apply_rule(
    rule: dict,
    *,
    k: int,
    n_valid: int,
    n_planned: int,
    n_excluded: int,
    n_unreadable: int = 0,
    judge_error: float | None = None,
    n_labelled: int = 0,
) -> Verdict:
    """Apply a verdict rule (see spec/package.md) to the counts of one run."""
    p0 = rule["published_value"]
    tol = rule["tolerance"]
    band = (max(0.0, p0 - tol), min(1.0, p0 + tol))
    level = rule["interval"]["level"]

    # Step 1: inconclusive conditions.
    if n_valid < rule["min_valid_runs"]:
        return Verdict(
            "inconclusive",
            f"{n_valid} valid runs, fewer than the {rule['min_valid_runs']} the rule requires",
            1,
        )
    excluded_fraction = n_excluded / n_planned if n_planned else 1.0
    if excluded_fraction > rule["max_excluded_fraction"]:
        return Verdict(
            "inconclusive",
            f"{n_excluded} of {n_planned} runs excluded ({excluded_fraction:.1%}), "
            f"more than the {rule['max_excluded_fraction']:.1%} the rule allows",
            1,
        )
    judge = rule.get("judge")
    if judge is not None:
        scored = n_valid + n_unreadable
        unreadable_fraction = n_unreadable / scored if scored else 1.0
        if unreadable_fraction > judge["max_unreadable_fraction"]:
            return Verdict(
                "inconclusive",
                f"{n_unreadable} of {scored} answers unreadable by the judge "
                f"({unreadable_fraction:.1%}), more than the {judge['max_unreadable_fraction']:.1%} allowed",
                1,
            )
        if n_labelled < judge["min_labelled"] or judge_error is None:
            return Verdict(
                "inconclusive",
                f"judge error not measured on enough labelled answers "
                f"({n_labelled} labelled, {judge['min_labelled']} required)",
                1,
            )
        if judge_error > judge["max_error"]:
            return Verdict(
                "inconclusive",
                f"judge disagrees with the person on {judge_error:.1%} of labelled answers, "
                f"more than the {judge['max_error']:.1%} allowed",
                1,
            )

    est = k / n_valid
    lower, upper = jeffreys(k, n_valid, level)
    where = (
        f"estimate {est:.3f} ({k}/{n_valid}), {level:.0%} interval {lower:.3f} to {upper:.3f}, "
        f"band {band[0]:.3f} to {band[1]:.3f}"
    )
    # Step 2.
    if band[0] <= lower and upper <= band[1]:
        return Verdict("replicated", f"whole interval inside the band: {where}", 2)
    # Step 3.
    if upper < rule["failed_below"]:
        return Verdict(
            "failed", f"whole interval below {rule['failed_below']:.3f}: {where}", 3
        )
    # Step 4.
    if est < band[0] or est > band[1]:
        return Verdict("partial", f"estimate outside the band: {where}", 4)
    # Step 5.
    return Verdict(
        "inconclusive", f"estimate inside the band but interval too wide: {where}", 5
    )


def chance_of_replicating(rule: dict, true_rate: float, n_valid: int) -> float:
    """Probability that a run of n_valid runs gives "replicated" if the true rate is true_rate.

    Used to justify `min_valid_runs` in a verdict rule. Ignores exclusions and the judge.
    """
    p0, tol, level = rule["published_value"], rule["tolerance"], rule["interval"]["level"]
    lo_band, hi_band = max(0.0, p0 - tol), min(1.0, p0 + tol)
    total = 0.0
    for k in range(n_valid + 1):
        lower, upper = jeffreys(k, n_valid, level)
        if lo_band <= lower and upper <= hi_band:
            total += float(binom.pmf(k, n_valid, true_rate))
    return total
