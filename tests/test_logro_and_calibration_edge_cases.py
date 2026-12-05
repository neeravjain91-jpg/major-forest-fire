"""Edge-case unit tests for LOGRO spatial partitioning, regional metrics, and calibration."""

import math
import numpy as np
import pandas as pd
import pytest

from src.data.environmental import assign_geographic_regime
from src.evaluation.calibration import (
    ModelCalibrator,
    UncertaintyEstimator,
    select_validation_locked_calibrator,
)
from src.evaluation.metrics import (
    compute_classification_metrics,
    compute_expected_calibration_error,
    compute_maximum_calibration_error,
    evaluate_regional_breakdown,
)


EXPECTED_REGIMES = {
    "CENTRAL",
    "WESTERN_GHATS",
    "NORTHEAST",
    "NORTH",
    "EAST",
    "NORTHWEST",
}


def test_assign_geographic_regime_boundary_conditions():
    """Verify exact boundary coordinates and partition precedence across all 6 LOGRO regimes."""
    lats = np.array([21.0, 28.0, 21.0, 21.0, 16.0, 12.0])
    lons = np.array([88.0, 87.99, 77.0, 76.99, 82.5, 79.0])

    regimes = assign_geographic_regime(lats, lons)
    assert list(regimes) == [
        "NORTHEAST",      # lon >= 88.0 and lat >= 21.0
        "NORTH",          # lat >= 28.0 and lon < 88.0
        "WESTERN_GHATS",  # lat <= 21.0 and lon <= 77.0 (strict < 77.0 excludes from NORTHWEST)
        "NORTHWEST",      # 21.0 <= lat < 28.0 and lon < 77.0 overrides WESTERN_GHATS
        "EAST",           # 16.0 <= lat < 28.0 and 82.5 <= lon < 88.0
        "CENTRAL",        # interior/southern fallback
    ]


def test_assign_geographic_regime_empty_and_list_inputs():
    """Handle empty coordinate arrays and plain Python lists cleanly."""
    empty_out = assign_geographic_regime(np.array([]), np.array([]))
    assert len(empty_out) == 0

    list_out = assign_geographic_regime([26.0, 19.5], [91.5, 78.5])
    assert len(list_out) == 2
    assert set(list_out).issubset(EXPECTED_REGIMES)
    assert list(list_out) == ["NORTHEAST", "CENTRAL"]


def test_evaluate_regional_breakdown_filters_small_and_single_class_regimes():
    """Regions with <10 rows are skipped; >=10 single-class regions yield NaN AUCs without failing."""
    rows = []
    # CENTRAL: 12 rows, mixed classes
    for i in range(12):
        rows.append({"ecological_regime": "CENTRAL", "y": i % 2, "p": 0.8 if i % 2 else 0.2})
    # EAST: 10 rows, single class (all zeros)
    for _ in range(10):
        rows.append({"ecological_regime": "EAST", "y": 0, "p": 0.1})
    # NORTH: 9 rows (below minimum threshold of 10)
    for i in range(9):
        rows.append({"ecological_regime": "NORTH", "y": i % 2, "p": 0.5})

    df = pd.DataFrame(rows)
    breakdown = evaluate_regional_breakdown(df, y_true_col="y", y_prob_col="p")

    assert list(breakdown["regime"]) == ["CENTRAL", "EAST"]
    assert list(breakdown["sample_count"]) == [12, 10]

    east_row = breakdown[breakdown["regime"] == "EAST"].iloc[0]
    assert east_row["fire_count"] == 0
    assert math.isnan(east_row["roc_auc"])
    assert math.isnan(east_row["pr_auc"])
    assert 0.0 <= east_row["brier_score"] <= 1.0


def test_calibration_error_and_metrics_edge_cases():
    """Empty inputs return 0.0 for ECE/MCE and single-class inputs return finite Brier/accuracy."""
    assert compute_expected_calibration_error(np.array([]), np.array([])) == 0.0
    assert compute_maximum_calibration_error(np.array([]), np.array([])) == 0.0

    m = compute_classification_metrics(np.ones(6, dtype=int), np.full(6, 0.9))
    assert m["accuracy"] == 1.0
    assert math.isnan(m["roc_auc"])
    assert math.isnan(m["pr_auc"])
    assert 0.0 <= m["ece"] <= 1.0
    assert 0.0 <= m["mce"] <= 1.0


def test_model_calibrator_raw_clipping_and_invalid_method():
    """Raw calibrator clips boundary extremes; invalid calibration methods raise ValueError."""
    raw = ModelCalibrator(method="raw").fit(np.array([0.2, 0.8]), np.array([0, 1]))
    calibrated = raw.calibrate(np.array([0.0, 0.5, 1.0]))
    assert np.allclose(calibrated, [1e-6, 0.5, 1.0 - 1e-6])

    with pytest.raises(ValueError, match="Unknown calibration method"):
        ModelCalibrator(method="unknown_method").fit(np.array([0.3, 0.7]), np.array([0, 1]))


def test_validation_locked_calibrator_and_ood_uncertainty():
    """Validation-locked selection picks min Brier; OOD uncertainty scores rise far from support."""
    rng = np.random.default_rng(7)
    val_probs = rng.uniform(0.05, 0.95, size=120)
    val_labels = (val_probs > 0.5).astype(int)

    selected, calibrator, val_briers, all_cals = select_validation_locked_calibrator(
        val_probs, val_labels
    )
    assert selected in {"raw", "platt", "isotonic"}
    assert set(val_briers.keys()) == {"raw", "platt", "isotonic"}
    assert val_briers[selected] == min(val_briers.values())
    assert calibrator is all_cals[selected]

    X_train = rng.normal(loc=0.0, scale=1.0, size=(100, 6))
    est = UncertaintyEstimator().fit(X_train)
    in_dist = np.zeros((1, 6))
    far_ood = np.full((1, 6), 10.0)
    scores = est.compute_ood_distance(np.vstack([in_dist, far_ood]))

    assert scores.shape == (2,)
    assert 0.0 < scores[0] < scores[1] <= 1.0
