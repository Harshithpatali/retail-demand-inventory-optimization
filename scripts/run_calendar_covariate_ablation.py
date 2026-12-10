"""Rolling-origin calendar-covariate ablation and leakage audit on the curated panel.

The curated panel is currently 200 item-store series. This experiment uses
one-step-ahead daily forecasts with observed history updated after each day.
Calendar event/SNAP fields are treated as future-known; future sell prices are
excluded because the dataset does not establish that they were published at
each forecast origin.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor

from src.features.feature_pipeline import MODEL_FEATURES
from src.utils.config import ROOT, load_yaml

DATA = ROOT / "data/processed/forecast_features.parquet"
OUT = ROOT / "reports/research_expansion"
SEED = 42
HISTORY_ONLY = [c for c in MODEL_FEATURES if c not in {
    "event_flag", "snap_flag", "sell_price", "price_change_pct"
}]
CALENDAR_KNOWN = [c for c in MODEL_FEATURES if c not in {
    "sell_price", "price_change_pct"
}]


def wape(actual: np.ndarray, predicted: np.ndarray) -> float:
    denominator = float(np.abs(actual).sum())
    return float(np.abs(actual - predicted).sum() / denominator) if denominator else float("nan")


def verify_lag_lineage(frame: pd.DataFrame) -> dict:
    ordered = frame.sort_values(["id", "date"]).copy()
    checks = {}
    for lag in (1, 7, 14, 28):
        col = f"lag_{lag}"
        if col not in ordered:
            continue
        expected = ordered.groupby("id", observed=True)["demand"].shift(lag).fillna(0)
        actual = pd.to_numeric(ordered[col], errors="coerce").fillna(0)
        mismatch = ~np.isclose(actual.to_numpy(float), expected.to_numpy(float), atol=1e-8)
        checks[col] = {"mismatches": int(mismatch.sum()), "rows": int(len(ordered))}
        if mismatch.any():
            raise RuntimeError(f"Leakage/lineage check failed for {col}: {int(mismatch.sum())} mismatches")
    return checks


def fit_predict(train: pd.DataFrame, test: pd.DataFrame, features: list[str]) -> np.ndarray:
    model = LGBMRegressor(
        objective="poisson", n_estimators=250, learning_rate=0.04,
        num_leaves=31, min_child_samples=30, reg_lambda=3.0,
        subsample=0.85, colsample_bytree=0.85, random_state=SEED,
        n_jobs=2, verbosity=-1,
    )
    x_train = train[features].replace([np.inf, -np.inf], np.nan).fillna(0)
    x_test = test[features].replace([np.inf, -np.inf], np.nan).fillna(0)
    model.fit(x_train, train["demand"].clip(lower=0))
    return np.maximum(0, model.predict(x_test))


def main() -> None:
    if not DATA.is_file():
        raise FileNotFoundError("Missing curated feature panel; build it before this experiment.")
    OUT.mkdir(parents=True, exist_ok=True)
    frame = pd.read_parquet(DATA)
    required = {"id", "date", "demand", *CALENDAR_KNOWN, "lag_1", "lag_7"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"Feature panel is missing columns: {missing}")
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame.sort_values(["id", "date"]).reset_index(drop=True)
    lineage = verify_lag_lineage(frame)

    cfg = load_yaml("model_config.yaml")
    horizon = int(cfg.get("test_days", 28))
    origins = int(cfg.get("rolling_origins", 8))
    dates = pd.DatetimeIndex(sorted(frame["date"].unique()))
    first = len(dates) - origins * horizon
    if first < 365:
        raise RuntimeError(f"Need at least 365 training dates plus {origins} evaluation windows; found {len(dates)}.")
    rows = []
    per_series = []
    for fold in range(origins):
        start = first + fold * horizon
        origin = dates[start]
        end = start + horizon
        test_dates = dates[start:end]
        train = frame.loc[frame.date < origin]
        test = frame.loc[frame.date.isin(test_dates)].copy()
        if len(test_dates) != horizon or train.empty or test.empty:
            raise RuntimeError(f"Invalid chronological fold {fold + 1}.")
        # Both models see the same training rows and evaluation observations.
        pred_history = fit_predict(train, test, HISTORY_ONLY)
        pred_calendar = fit_predict(train, test, CALENDAR_KNOWN)
        actual = test["demand"].to_numpy(float)
        rows.extend([
            {"fold": fold + 1, "origin": str(origin.date()), "model": "history_only",
             "series_count": int(test.id.nunique()), "rows": len(test),
             "WAPE": wape(actual, pred_history),
             "MAE": float(np.abs(actual - pred_history).mean()),
             "bias": float((pred_history - actual).sum() / max(np.abs(actual).sum(), 1e-9))},
            {"fold": fold + 1, "origin": str(origin.date()), "model": "history_plus_known_calendar",
             "series_count": int(test.id.nunique()), "rows": len(test),
             "WAPE": wape(actual, pred_calendar),
             "MAE": float(np.abs(actual - pred_calendar).mean()),
             "bias": float((pred_calendar - actual).sum() / max(np.abs(actual).sum(), 1e-9))},
        ])
        scored = test[["id", "date", "demand"]].copy()
        scored["history_only_abs_error"] = np.abs(actual - pred_history)
        scored["calendar_abs_error"] = np.abs(actual - pred_calendar)
        scored["actual_abs"] = np.abs(actual)
        by_series = scored.groupby("id", observed=True).agg(
            history_only_abs_error=("history_only_abs_error", "sum"),
            calendar_abs_error=("calendar_abs_error", "sum"),
            actual_abs=("actual_abs", "sum"),
        ).reset_index()
        by_series["fold"] = fold + 1
        per_series.append(by_series)
        print(f"Covariate fold {fold + 1}/{origins}: {origin.date()} — {len(test):,} rows")

    fold_metrics = pd.DataFrame(rows)
    fold_metrics.to_csv(OUT / "calendar_covariate_ablation_by_origin.csv", index=False)
    series = pd.concat(per_series, ignore_index=True)
    series = series.groupby("id", observed=True).agg(
        history_only_abs_error=("history_only_abs_error", "sum"),
        calendar_abs_error=("calendar_abs_error", "sum"),
        actual_abs=("actual_abs", "sum"),
    ).reset_index()
    series = series.loc[series.actual_abs > 0].copy()
    series["history_only_series_wape"] = series.history_only_abs_error / series.actual_abs
    series["calendar_series_wape"] = series.calendar_abs_error / series.actual_abs
    delta = (series.calendar_series_wape - series.history_only_series_wape).to_numpy(float)
    rng = np.random.default_rng(SEED)
    draws = rng.integers(0, len(delta), size=(2000, len(delta)))
    boot = delta[draws].mean(axis=1) * 100
    summary = {
        "panel_series": int(frame.id.nunique()),
        "panel_rows": int(len(frame)),
        "origins": origins,
        "horizon_days": horizon,
        "history_only_features": HISTORY_ONLY,
        "calendar_known_features_added": ["event_flag", "snap_flag"],
        "excluded_as_not_proven_future_known": ["sell_price", "price_change_pct"],
        "pooled_history_only_WAPE": wape(
            np.concatenate([np.array([])]), np.array([])
        ) if False else float("nan"),
        "macro_series_WAPE_delta_calendar_minus_history_pp": float(delta.mean() * 100) if len(delta) else None,
        "macro_series_delta_bootstrap_95ci_pp": [
            float(np.quantile(boot, 0.025)), float(np.quantile(boot, 0.975))
        ] if len(boot) else [None, None],
        "lag_lineage_checks": lineage,
        "interpretation": "Calendar ablation is empirical on the curated panel. It does not establish causal effects. M5 calendar event/SNAP attributes are treated as known at forecast origin; future prices are excluded.",
    }
    (OUT / "calendar_covariate_ablation_summary.json").write_text(json.dumps(summary, indent=2))
    series.to_csv(OUT / "calendar_covariate_ablation_by_series.csv", index=False)
    print(fold_metrics.to_string(index=False))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
