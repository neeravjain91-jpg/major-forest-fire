"""
Unit tests for Bayesian Prevalence-Aware Calibration and Operational Top-K Evaluation
in India Wildfire Intelligence (major-forest-fire).
"""

import numpy as np
import pytest
from src.evaluation.calibration import (
    ModelCalibrator,
    adjust_prevalence_odds,
    PrevalenceAwareCalibrator,
)
from src.evaluation.metrics import (
    compute_operational_top_k,
    compute_expected_calibration_error,
    compute_classification_metrics,
)

def test_adjust_prevalence_odds_direction_and_bounds():
    """Verify that shifting from sample prevalence (0.50) to rare incidence (0.005) reduces probabilities and preserves bounds."""
    sample_probs = np.array([0.1, 0.3, 0.5, 0.7, 0.9])
    adjusted = adjust_prevalence_odds(
        sample_probs,
        sample_prevalence=0.50,
        real_world_prevalence=0.005,
    )
    # Output must remain valid probabilities
    assert np.all(adjusted >= 0.0)
    assert np.all(adjusted <= 1.0)
    # Shifting to rare prevalence must decrease all probability levels
    assert np.all(adjusted < sample_probs)
    # 0.5 in balanced sample becomes exactly 0.005 in real prevalence
    assert adjusted[2] == pytest.approx(0.005, abs=1e-4)

def test_adjust_prevalence_odds_monotonicity():
    """Verify that Bayesian odds adjustment is strictly strictly monotonic (rank-preserving)."""
    p = np.linspace(0.01, 0.99, 100)
    adjusted = adjust_prevalence_odds(p, sample_prevalence=0.50, real_world_prevalence=0.01)
    diffs = np.diff(adjusted)
    assert np.all(diffs > 0), "Prevalence adjustment must preserve strict monotonic ranking"

def test_prevalence_aware_calibrator():
    """Verify two-stage PrevalenceAwareCalibrator fits on validation split and calibrates test probabilities."""
    np.random.seed(42)
    n_val = 500
    y_val = np.random.binomial(1, 0.50, size=n_val)
    # Generate synthetic uncalibrated logit scores
    raw_val_probs = 1.0 / (1.0 + np.exp(- (2.5 * y_val - 1.25 + np.random.normal(0, 0.5, n_val))))

    calibrator = PrevalenceAwareCalibrator(
        base_method="platt",
        sample_prevalence=0.50,
        real_world_prevalence=0.002,
    )
    calibrator.fit(raw_val_probs, y_val)

    test_probs = np.array([0.2, 0.5, 0.8])
    cal_test = calibrator.calibrate(test_probs)

    assert len(cal_test) == 3
    assert cal_test[0] < cal_test[1] < cal_test[2]
    # At real-world prevalence of 0.002, 0.5 probability should be mapped near 0.002
    assert cal_test[1] < 0.05

def test_compute_operational_top_k():
    """Verify operational Top-K alert dispatch metrics calculation."""
    # 100 samples with 10 true fires placed at highest predicted probabilities
    y_true = np.zeros(100, dtype=int)
    y_true[90:] = 1  # Top 10 samples (indices 90-99) are true fires
    # Monotonically increasing predicted risk
    y_prob = np.linspace(0.01, 0.99, 100)

    res = compute_operational_top_k(y_true, y_prob, k_list=[5, 10, 20, 50])
    
    # Top 5 should have precision 1.0 (all 5 are fires) and recall 0.5 (5/10)
    assert res["top_5"]["precision"] == 1.0
    assert res["top_5"]["recall"] == 0.5
    assert res["top_5"]["enrichment"] == pytest.approx(10.0, rel=1e-2)

    # Top 10 should capture all 10 fires
    assert res["top_10"]["precision"] == 1.0
    assert res["top_10"]["recall"] == 1.0

    # Top 20 has precision 10/20 = 0.5 and recall 10/10 = 1.0
    assert res["top_20"]["precision"] == 0.5
    assert res["top_20"]["recall"] == 1.0

def test_extreme_and_invalid_inputs():
    """Verify graceful handling of invalid prevalence parameters and extreme probability values."""
    with pytest.raises(ValueError):
        adjust_prevalence_odds(np.array([0.5]), sample_prevalence=0.0)

    with pytest.raises(ValueError):
        adjust_prevalence_odds(np.array([0.5]), real_world_prevalence=1.0)

    # Extreme probabilities (0.0 and 1.0) are clipped safely without NaN or inf
    extreme_p = np.array([0.0, 1.0])
    adjusted = adjust_prevalence_odds(extreme_p, sample_prevalence=0.5, real_world_prevalence=0.01)
    assert not np.any(np.isnan(adjusted))
    assert not np.any(np.isinf(adjusted))
