"""Composite fitness score for strategy evaluation.

Combines Sharpe, Sortino, Profit Factor, MC Prob of Profit, and MC Risk of Ruin
into a single [0, 1] score used for all promotion/retirement/ranking decisions.
"""


def _normalise(value: float, low: float, high: float) -> float:
    """Clamp value to [low, high] then scale to [0, 1]."""
    clamped = max(low, min(high, value))
    return (clamped - low) / (high - low)


def compute_fitness(
    sharpe: float | None = None,
    sortino: float | None = None,
    pf: float | None = None,
    mc_prob_profit: float | None = None,
    mc_risk_of_ruin: float | None = None,
) -> float:
    """Compute weighted composite fitness score in [0, 1].

    Weights: Sharpe 25%, Sortino 20%, PF 20%, MC Prob Profit 20%, MC RoR 15%.
    Missing MC values default to neutral (0.5 prob, 0.5 ruin).
    """
    s_sharpe = _normalise(sharpe or 0.0, -2.0, 4.0)
    s_sortino = _normalise(sortino or 0.0, -2.0, 6.0)
    s_pf = _normalise(pf or 0.0, 0.0, 3.0)
    s_mc_prob = mc_prob_profit if mc_prob_profit is not None else 0.5
    s_mc_ruin = 1.0 - (mc_risk_of_ruin if mc_risk_of_ruin is not None else 0.5)

    score = (
        0.25 * s_sharpe
        + 0.20 * s_sortino
        + 0.20 * s_pf
        + 0.20 * s_mc_prob
        + 0.15 * s_mc_ruin
    )
    return round(max(0.0, min(1.0, score)), 4)
