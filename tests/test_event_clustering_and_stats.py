"""Edge-case unit tests for event clustering and statistical bootstrap guards."""

import math
import numpy as np
import pandas as pd
import pytest

from src.events.event_clustering import (
    cluster_fire_events,
    compute_bearing_deg,
    haversine_km,
    run_threshold_sensitivity_study,
)
from src.evaluation.statistical_testing import (
    compute_block_bootstrap_confidence_interval,
    compute_bootstrap_confidence_interval,
    compute_factorial_interaction_bootstrap,
    compute_precision_recall_at_k,
)


def test_haversine_antipodal_and_zero_distance():
    assert haversine_km(20.0, 78.0, 20.0, 78.0) == 0.0
    antipodal = haversine_km(0.0, 0.0, 0.0, 180.0)
    assert math.isclose(antipodal, math.pi * 6371.0, rel_tol=1e-6)
    assert compute_bearing_deg(20.0, 78.0, 21.0, 78.0) == 0.0


def test_cluster_fire_events_latitude_adjusted_longitude_prefilter():
    # At 30N, 0.25 deg lon is ~24.06 km (< 25 km), even though 0.25 * 111 = 27.75 km.
    df = pd.DataFrame({
        "grid_lat": [30.0, 30.0],
        "grid_lon": [78.0, 78.25],
        "acq_date": ["2024-03-01", "2024-03-01"],
        "max_frp": [12.0, 18.0],
        "fire_detections": [1, 1],
    })
    assert haversine_km(30.0, 78.0, 30.0, 78.25) < 25.0
    clustered, summary = cluster_fire_events(df, spatial_radius_km=25.0, temporal_gap_days=2)
    assert len(summary) == 1
    assert clustered["event_id"].nunique() == 1


def test_cluster_fire_events_empty_and_missing_columns():
    empty = pd.DataFrame(columns=["grid_lat", "grid_lon", "acq_date", "max_frp", "fire_detections"])
    clustered, summary = cluster_fire_events(empty)
    assert len(clustered) == 0
    assert "event_id" in clustered.columns
    assert "duration_days" in summary.columns

    sens = run_threshold_sensitivity_study(empty, radii_km=[25.0], temporal_gaps=[1])
    assert len(sens) == 1
    assert sens.loc[0, "total_events"] == 0

    with pytest.raises(ValueError, match="grid_lat"):
        cluster_fire_events(pd.DataFrame({"acq_date": ["2024-03-01"], "grid_lon": [78.0]}))


def test_precision_recall_at_k_edge_cases():
    df_empty = compute_precision_recall_at_k(np.array([]), np.array([]), k_list=[0, 5])
    assert (df_empty["precision_at_k"] == 0.0).all()
    assert (df_empty["recall_at_k"] == 0.0).all()

    with pytest.raises(ValueError, match="non-negative"):
        compute_precision_recall_at_k(np.array([0, 1]), np.array([0.1, 0.9]), k_list=[-1])


def test_bootstrap_functions_reject_single_class_and_support_brier():
    single = np.zeros(10, dtype=int)
    p = np.linspace(0.1, 0.9, 10)
    blocks = np.repeat([0, 1], 5)

    with pytest.raises(ValueError, match="two-class"):
        compute_bootstrap_confidence_interval(single, p, p, metric_name="roc_auc", n_bootstraps=10)
    with pytest.raises(ValueError, match="two-class"):
        compute_factorial_interaction_bootstrap(single, p, p, p, p, metric_name="roc_auc", n_bootstraps=10)
    with pytest.raises(ValueError, match="two-class"):
        compute_block_bootstrap_confidence_interval(single, p, p, blocks, metric_name="roc_auc", n_bootstraps=10)

    y = np.array([0, 0, 0, 0, 1, 1, 1, 1])
    good = np.array([0.1, 0.1, 0.2, 0.2, 0.8, 0.8, 0.9, 0.9])
    bad = np.array([0.5] * 8)
    res = compute_bootstrap_confidence_interval(y, good, bad, metric_name="brier", n_bootstraps=50, seed=7)
    assert res["observed_delta"] < 0.0
    assert res["ci_excludes_zero"] is True
