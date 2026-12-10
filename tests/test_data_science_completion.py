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
