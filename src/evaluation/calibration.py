"""Probability calibration, Bayesian prevalence adjustment, and out-of-distribution (OOD) uncertainty estimation."""

from __future__ import annotations

import joblib
import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler


class ModelCalibrator:
    """Post-hoc probability calibrator supporting Raw (uncalibrated), Platt scaling, and Isotonic regression."""

    def __init__(self, method: str = "isotonic"):
        self.method = method.lower()
        self.model = None

    def fit(self, val_probs: np.ndarray, val_labels: np.ndarray) -> "ModelCalibrator":
        if self.method in ("raw", "none", "uncalibrated"):
            self.model = None
            return self

        probs = np.clip(np.asarray(val_probs, dtype=float), 1e-6, 1.0 - 1e-6)
        labels = np.asarray(val_labels, dtype=int)

        if self.method == "platt":
            # Logistic regression on log-odds
            log_odds = np.log(probs / (1.0 - probs)).reshape(-1, 1)
            self.model = LogisticRegression(solver="lbfgs", C=1.0)
            self.model.fit(log_odds, labels)
        elif self.method == "isotonic":
            self.model = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
            self.model.fit(probs, labels)
        else:
            raise ValueError(f"Unknown calibration method: {self.method}")
        return self

    def calibrate(self, probs: np.ndarray) -> np.ndarray:
        p = np.clip(np.asarray(probs, dtype=float), 1e-6, 1.0 - 1e-6)
        if self.method in ("raw", "none", "uncalibrated") or self.model is None:
            return p

        if self.method == "platt":
            log_odds = np.log(p / (1.0 - p)).reshape(-1, 1)
            return self.model.predict_proba(log_odds)[:, 1]
        elif self.method == "isotonic":
            return self.model.predict(p)
        return p


def adjust_prevalence_odds(
    probs: np.ndarray,
    sample_prevalence: float = 0.5,
    real_world_prevalence: float = 0.005,
    eps: float = 1e-7,
) -> np.ndarray:
    """Adjust posterior probabilities from case-control sampling to true operational prevalence.

    Uses Bayes' theorem odds adjustment:
        odds_real = odds_sample * [pi_real / (1 - pi_real)] / [pi_sample / (1 - pi_sample)]
        P_real = odds_real / (1 + odds_real)

    Parameters
    ----------
    probs : np.ndarray
        Posterior probabilities conditioned on case-control sample distribution.
    sample_prevalence : float, default=0.5
        Empirical positive rate in the training/validation partition (e.g. 0.5 for 1:1 design).
    real_world_prevalence : float, default=0.005
        Operational base rate of wildfire incidence in the target geographic domain.
    eps : float, default=1e-7
        Numerical stability epsilon for probability clipping.

    Returns
    -------
    np.ndarray
        Prevalence-adjusted probabilities reflecting real-world base-rate incidence.
    """
    if not (0.0 < sample_prevalence < 1.0):
        raise ValueError(f"sample_prevalence must be in (0, 1), got {sample_prevalence}")
    if not (0.0 < real_world_prevalence < 1.0):
        raise ValueError(f"real_world_prevalence must be in (0, 1), got {real_world_prevalence}")

    p = np.clip(np.asarray(probs, dtype=float), eps, 1.0 - eps)

    # Logit-space shift: logit(p_real) = logit(p) + logit(pi_real) - logit(pi_sample)
    logit_p = np.log(p / (1.0 - p))
    logit_real = np.log(real_world_prevalence / (1.0 - real_world_prevalence))
    logit_sample = np.log(sample_prevalence / (1.0 - sample_prevalence))

    shifted_logit = logit_p + logit_real - logit_sample
    
    # Numerically stable sigmoid: 1 / (1 + exp(-x))
    p_adjusted = 1.0 / (1.0 + np.exp(-np.clip(shifted_logit, -30.0, 30.0)))
    return np.round(p_adjusted, 6)


class PrevalenceAwareCalibrator:
    """Two-stage probability calibrator: post-hoc shape calibration followed by Bayesian prevalence shift."""

    def __init__(
        self,
        base_method: str = "isotonic",
        sample_prevalence: float = 0.5,
        real_world_prevalence: float = 0.005,
    ):
        self.base_calibrator = ModelCalibrator(method=base_method)
        self.sample_prevalence = sample_prevalence
        self.real_world_prevalence = real_world_prevalence

    def fit(self, val_probs: np.ndarray, val_labels: np.ndarray) -> "PrevalenceAwareCalibrator":
        self.base_calibrator.fit(val_probs, val_labels)
        if val_labels is not None and len(val_labels) > 0:
            emp_prev = float(np.mean(val_labels))
            if 0.01 < emp_prev < 0.99:
                self.sample_prevalence = emp_prev
        return self

    def calibrate(self, probs: np.ndarray) -> np.ndarray:
        p_cal = self.base_calibrator.calibrate(probs)
        return adjust_prevalence_odds(
            p_cal,
            sample_prevalence=self.sample_prevalence,
            real_world_prevalence=self.real_world_prevalence,
        )


def select_validation_locked_calibrator(
    val_probs: np.ndarray,
    val_labels: np.ndarray,
    criterion: str = "brier",
) -> tuple[str, ModelCalibrator, dict[str, float], dict[str, ModelCalibrator]]:
    """Select calibration method (raw, platt, isotonic) exclusively on validation data.

    Evaluation criterion:
    - 'brier': Mean squared error between calibrated validation probabilities and validation ground-truth.
    Selection is locked purely on validation data before touching the test set.

    Returns:
    -------
    selected_method : str
        Winning calibration method ('raw', 'platt', or 'isotonic').
    locked_calibrator : ModelCalibrator
        Fitted calibrator corresponding to the selected method.
    val_briers : dict[str, float]
        Validation Brier scores for 'raw', 'platt', and 'isotonic'.
    fitted_calibrators : dict[str, ModelCalibrator]
        All candidate calibrators fitted on validation data.
    """
    methods = ["raw", "platt", "isotonic"]
    calibrators = {}
    val_briers = {}

    y_val = np.asarray(val_labels, dtype=float)
    p_val_raw = np.clip(np.asarray(val_probs, dtype=float), 1e-6, 1.0 - 1e-6)

    for m in methods:
        cal = ModelCalibrator(method=m).fit(p_val_raw, y_val)
        calibrators[m] = cal
        p_val_cal = cal.calibrate(p_val_raw)
        brier = float(np.mean((p_val_cal - y_val) ** 2))
        val_briers[m] = round(brier, 6)

    selected_method = min(val_briers, key=val_briers.get)
    return selected_method, calibrators[selected_method], val_briers, calibrators


def evaluate_calibration_methods(
    val_probs: np.ndarray,
    val_labels: np.ndarray,
    test_probs: np.ndarray,
    test_labels: np.ndarray,
) -> dict[str, dict[str, float]]:
    """Compare Raw, Platt (Sigmoid), and Isotonic calibration protocols.
    
    Fits calibrators exclusively on validation data, and evaluates ECE, MCE,
    and Brier score loss on untouched test data.
    """
    from src.evaluation.metrics import compute_classification_metrics

    methods = ["raw", "platt", "isotonic"]
    results = {}

    for m in methods:
        calibrator = ModelCalibrator(method=m).fit(val_probs, val_labels)
        cal_test_p = calibrator.calibrate(test_probs)
        metrics = compute_classification_metrics(test_labels, cal_test_p)
        results[m] = metrics

    return results


class UncertaintyEstimator:
    """Epistemic uncertainty and distance-to-support Out-Of-Distribution (OOD) calculator."""

    def __init__(self):
        self.scaler = StandardScaler()
        self.train_centroid = None
        self.train_std = None

    def fit(self, X_train: np.ndarray) -> "UncertaintyEstimator":
        X_scaled = self.scaler.fit_transform(X_train)
        self.train_centroid = np.mean(X_scaled, axis=0)
        self.train_std = np.std(X_scaled, axis=0) + 1e-6
        return self

    def compute_ood_distance(self, X: np.ndarray) -> np.ndarray:
        """Compute normalized distance-to-support OOD score in feature space."""
        X_scaled = self.scaler.transform(X)
        diff = (X_scaled - self.train_centroid) / self.train_std
        distances = np.sqrt(np.sum(diff ** 2, axis=1)) / np.sqrt(X.shape[1])
        # Scale to [0, 1] range via sigmoid mapping
        ood_score = 1.0 / (1.0 + np.exp(-(distances - 2.5)))
        return np.round(ood_score, 4)

    def evaluate_uncertainty_error_correlation(
        self,
        y_true: np.ndarray,
        y_prob: np.ndarray,
        ood_scores: np.ndarray,
        n_deciles: int = 5,
    ) -> pd.DataFrame:
        """Verify whether prediction errors monotonically correlate with higher uncertainty."""
        y_t = np.asarray(y_true, dtype=int)
        y_pred = (np.asarray(y_prob, dtype=float) >= 0.5).astype(int)
        errors = (y_t != y_pred).astype(float)
        
        df = pd.DataFrame({"error": errors, "ood_score": ood_scores})
        df["uncertainty_bin"] = pd.qcut(df["ood_score"], q=n_deciles, duplicates="drop")
        
        summary = df.groupby("uncertainty_bin", observed=False).agg(
            sample_count=("error", "count"),
            mean_uncertainty=("ood_score", "mean"),
            error_rate=("error", "mean"),
        ).reset_index()
        summary["error_rate"] = summary["error_rate"].round(4)
        summary["mean_uncertainty"] = summary["mean_uncertainty"].round(4)
        return summary
