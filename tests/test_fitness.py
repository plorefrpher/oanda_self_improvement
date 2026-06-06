"""Tests for composite fitness score."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analysis.fitness import compute_fitness


class TestComputeFitness:
    def test_perfect_metrics(self):
        score = compute_fitness(
            sharpe=3.0, sortino=4.0, pf=2.5,
            mc_prob_profit=0.95, mc_risk_of_ruin=0.02,
        )
        assert 0.8 < score <= 1.0

    def test_terrible_metrics(self):
        score = compute_fitness(
            sharpe=-1.0, sortino=-1.0, pf=0.3,
            mc_prob_profit=0.2, mc_risk_of_ruin=0.8,
        )
        assert 0.0 <= score < 0.2

    def test_mediocre_metrics(self):
        score = compute_fitness(
            sharpe=0.5, sortino=0.5, pf=1.0,
            mc_prob_profit=0.55, mc_risk_of_ruin=0.15,
        )
        assert 0.3 < score < 0.6

    def test_missing_mc_uses_defaults(self):
        score = compute_fitness(
            sharpe=1.0, sortino=1.0, pf=1.5,
            mc_prob_profit=None, mc_risk_of_ruin=None,
        )
        assert 0.3 < score < 0.7

    def test_clamps_extreme_values(self):
        score = compute_fitness(
            sharpe=100.0, sortino=100.0, pf=100.0,
            mc_prob_profit=1.0, mc_risk_of_ruin=0.0,
        )
        assert score == 1.0

    def test_returns_float(self):
        score = compute_fitness(0.5, 0.5, 1.0, 0.5, 0.1)
        assert isinstance(score, float)
