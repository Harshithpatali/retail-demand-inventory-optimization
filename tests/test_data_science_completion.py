import numpy as np
import pandas as pd

from scripts.run_data_science_completion import (
    adida, croston, make_features, tsb, wape,
)

def test_intermittent_baselines_return_nonnegative_forecasts():
    history = np.array([0, 0, 4, 0, 0, 6, 0, 0, 0, 3], dtype=float)
    assert croston(history) > 0
    assert croston(history, sba=True) > 0
    assert tsb(history) > 0
    assert len(adida(history, 7)) == 7
    assert np.all(adida(history, 7) >= 0)

def test_zero_history_baselines_are_zero():
    history = np.zeros(30)
    assert croston(history) == 0
    assert tsb(history) == 0
    assert np.all(adida(history, 5) == 0)

def test_recursive_feature_builder_uses_only_supplied_history():
    history = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
    static = {"store_code": 1, "item_code": 2, "event_flag": 1, "snap_flag": 1}
    row = make_features(history, static, pd.Timestamp("2016-06-01"))
    assert row["lag_1"] == 7.0
    assert row["lag_7"] == 1.0
    assert row["event_flag"] == 0
    assert row["snap_flag"] == 0
    assert row["rolling_mean_7"] == 4.0

def test_wape_is_zero_for_exact_predictions():
    assert wape([0, 1, 3], [0, 1, 3]) == 0.0


def test_demand_pattern_uses_history_only():
    from scripts.run_research_quality_diagnostics import demand_pattern
    assert demand_pattern({
        "history_zero_fraction": 0.0, "history_adi": 1.0, "history_cv2": 0.2
    }) == "smooth"
    assert demand_pattern({
        "history_zero_fraction": 0.7, "history_adi": 2.0, "history_cv2": 0.2
    }) == "intermittent"
    assert demand_pattern({
        "history_zero_fraction": 0.1, "history_adi": 1.1, "history_cv2": 1.2
    }) == "erratic"
    assert demand_pattern({
        "history_zero_fraction": 0.8, "history_adi": 2.5, "history_cv2": 1.0
    }) == "lumpy"
    assert demand_pattern({
        "history_zero_fraction": 1.0, "history_adi": 999, "history_cv2": 0.0
    }) == "all_zero_history"


def test_cumulative_error_matches_leaderboard_estimand():
    from scripts.run_research_quality_diagnostics import cumulative_error
    series = {"actual": [2, 3, 4], "predictions": {"m": [1, 4, 5]}}
    actual, predicted = cumulative_error(series, "m", 3)
    assert actual == 9
    assert predicted == 10


def test_bootstrap_delta_is_finite_for_paired_series():
    from scripts.run_research_quality_diagnostics import bootstrap_delta
    mean, low, high, p = bootstrap_delta([-0.2, -0.1, 0.0, 0.1], draws=500)
    assert low <= mean <= high
    assert 0 <= p <= 1
