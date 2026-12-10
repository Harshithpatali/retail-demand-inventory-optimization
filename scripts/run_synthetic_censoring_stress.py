"""Synthetic censoring stress test for M5 sales histories.

M5 does not contain inventory-on-hand or stockout labels. This experiment
therefore masks observed positive sales under controlled synthetic mechanisms.
It measures sensitivity of a simple history-rate forecast to censoring; it is
not a reconstruction of latent customer demand or evidence of real stockouts.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.utils.config import ROOT

DATA = ROOT / "data/processed/forecast_features.parquet"
OUT = ROOT / "reports/research_expansion"
RATES = (0.05, 0.10, 0.20)
SEED = 42


def wape(actual, predicted):
    denom = float(np.abs(actual).sum())
    return float(np.abs(actual - predicted).sum() / denom) if denom else float("nan")


def main():
    if not DATA.is_file():
        raise FileNotFoundError("Missing curated feature panel.")
    OUT.mkdir(parents=True, exist_ok=True)
    frame = pd.read_parquet(DATA)
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame.sort_values(["id", "date"])
    rng = np.random.default_rng(SEED)
    rows = []

    for sid, group in frame.groupby("id", observed=True, sort=False):
        values = group["demand"].to_numpy(float)
        if len(values) < 400:
            continue
        history = values[:-28]
        actual = values[-28:]
        recent = history[-90:]
        if len(recent) < 30 or actual.sum() <= 0:
            continue

        base_rate = float(np.mean(recent))
        rows.append({
            "id": str(sid), "scenario": "uncensored_reference",
            "censoring_rate": 0.0, "mechanism": "none",
            "forecast_units": base_rate * len(actual),
            "actual_units": float(actual.sum()),
            "absolute_error": abs(base_rate * len(actual) - float(actual.sum())),
        })

        positive = np.flatnonzero(recent > 0)
        for rate in RATES:
            n_mask = min(len(positive), int(round(len(positive) * rate)))
            if n_mask == 0:
                continue
            random_mask = rng.choice(positive, size=n_mask, replace=False)
            random_history = recent.copy()
            random_history[random_mask] = 0.0
            random_rate = float(random_history.mean())
            random_forecast = random_rate * len(actual)
            rows.append({
                "id": str(sid), "scenario": f"random_censor_{int(rate*100)}pct",
                "censoring_rate": rate, "mechanism": "random_positive_day_censoring",
                "forecast_units": random_forecast, "actual_units": float(actual.sum()),
                "absolute_error": abs(random_forecast - float(actual.sum())),
            })
            adjusted_forecast = random_rate / max(1.0 - rate, 1e-9) * len(actual)
            rows.append({
                "id": str(sid), "scenario": f"random_censor_{int(rate*100)}pct_known_rate_adjusted",
                "censoring_rate": rate, "mechanism": "random_positive_day_censoring_known_rate_adjustment",
                "forecast_units": adjusted_forecast, "actual_units": float(actual.sum()),
                "absolute_error": abs(adjusted_forecast - float(actual.sum())),
            })

            # Demand-dependent censoring: remove the largest positive sales days.
            ranked = positive[np.argsort(recent[positive])[-n_mask:]]
            high_history = recent.copy()
            high_history[ranked] = 0.0
            high_forecast = float(high_history.mean()) * len(actual)
            rows.append({
                "id": str(sid), "scenario": f"high_demand_censor_{int(rate*100)}pct",
                "censoring_rate": rate, "mechanism": "largest_positive_days_censored",
                "forecast_units": high_forecast, "actual_units": float(actual.sum()),
                "absolute_error": abs(high_forecast - float(actual.sum())),
            })

    detail = pd.DataFrame(rows)
    if detail.empty:
        raise RuntimeError("No eligible series for synthetic censoring stress test.")
    detail.to_csv(OUT / "synthetic_censoring_stress_by_series.csv", index=False)
    detail["series_wape"] = detail.absolute_error / detail.actual_units.replace(0, np.nan)
    summary = detail.groupby(["scenario", "censoring_rate", "mechanism"], as_index=False).agg(
        series_count=("id", "nunique"),
        forecast_units=("forecast_units", "sum"),
        actual_units=("actual_units", "sum"),
        absolute_error=("absolute_error", "sum"),
        macro_series_wape=("series_wape", "mean"),
    )
    summary["pooled_WAPE"] = summary.absolute_error / summary.actual_units.replace(0, np.nan)
    summary["forecast_bias_pct"] = (
        (summary.forecast_units - summary.actual_units) /
        summary.actual_units.replace(0, np.nan) * 100
    )
    summary.to_csv(OUT / "synthetic_censoring_stress_summary.csv", index=False)
    metadata = {
        "panel_series": int(frame.id.nunique()),
        "eligible_series": int(detail.id.nunique()),
        "evaluation_horizon_days": 28,
        "history_window_days": 90,
        "censoring_rates": list(RATES),
        "mechanisms": ["random positive-day censoring", "largest-positive-day censoring"],
        "known_rate_adjustment": "Only shown for random censoring where the synthetic censoring probability is known.",
        "limitations": [
            "M5 does not include inventory availability or verified stockout labels.",
            "The masked observations are synthetic and do not represent actual retailer stockouts.",
            "Evaluation targets are observed M5 sales, not latent unconstrained customer demand.",
            "This is a stress test of a simple recent-mean estimator, not a validated censored-demand model.",
        ],
    }
    (OUT / "synthetic_censoring_stress_metadata.json").write_text(json.dumps(metadata, indent=2))
    print(summary.to_string(index=False))


if __name__ == "__main__":
    main()
