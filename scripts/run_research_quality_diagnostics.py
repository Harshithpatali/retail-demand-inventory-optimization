"""Research-quality diagnostics for fixed-origin retail forecasts.

All model comparisons use cumulative demand over the same horizon. Demand
segments are defined only from history available at each forecast origin.
Prediction intervals use signed residual quantiles calibrated on prior origins.
Inventory parameters are selected on development origins and evaluated once on
the final untouched origin.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.inventory.inventory_policy import InventoryPolicy, calculate_policy
from src.simulation.inventory_simulator import simulate

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports/data_science_completion"
PRED = OUT / "fixed_origin_predictions.json"
SEED = 42
HORIZONS = (1, 7, 14, 28)
POINT_MODELS = (
    "XGBoost", "LightGBM_squared_error", "LightGBM_tweedie",
    "LightGBM_quantile_p50", "CatBoost", "Two_stage_occurrence_size",
    "TSB", "Moving_average_7", "Seasonal_naive", "Croston_SBA", "ADIDA",
)
INTERVAL_MODELS = ("XGBoost", "LightGBM_squared_error", "LightGBM_quantile_p50")
HORIZON_BUCKETS = ((1, 7, "days_01_07"), (8, 14, "days_08_14"),
                   (15, 21, "days_15_21"), (22, 28, "days_22_28"))


def wape(actual, predicted):
    a = np.asarray(actual, float)
    p = np.asarray(predicted, float)
    denom = float(np.abs(a).sum())
    return float(np.abs(a - p).sum() / denom) if denom > 0 else np.nan


def cumulative_error(series, model, horizon):
    actual = np.asarray(series["actual"], float)[:horizon].sum()
    predicted = np.asarray(series["predictions"][model], float)[:horizon].sum()
    return float(actual), float(predicted)


def demand_pattern(series):
    zero_share = float(series.get("history_zero_fraction", 0.0))
    adi = float(series.get("history_adi", np.inf))
    cv2 = float(series.get("history_cv2", np.inf))
    if zero_share >= 0.999999 or not np.isfinite(adi) or not np.isfinite(cv2):
        return "all_zero_history"
    if adi <= 1.32 and cv2 <= 0.49:
        return "smooth"
    if adi > 1.32 and cv2 <= 0.49:
        return "intermittent"
    if adi <= 1.32 and cv2 > 0.49:
        return "erratic"
    return "lumpy"


def historical_scale_labels(series_list):
    vals = np.asarray([float(s.get("history_mean", 0.0)) for s in series_list])
    if len(vals) < 3 or np.allclose(vals, vals[0]):
        return ["medium"] * len(vals)
    ranks = pd.Series(vals).rank(method="first")
    labels = pd.qcut(ranks, q=3, labels=["low", "medium", "high"])
    return labels.astype(str).tolist()


def percentile_higher(values, q):
    x = np.asarray(values, float)
    x = x[np.isfinite(x)]
    if not len(x):
        return 0.0
    return float(np.quantile(x, q, method="higher"))


def bootstrap_delta(values, seed=SEED, draws=5000):
    x = np.asarray(values, float)
    x = x[np.isfinite(x)]
    if not len(x):
        return (np.nan, np.nan, np.nan, 0)
    rng = np.random.default_rng(seed)
    sample = rng.integers(0, len(x), size=(draws, len(x)))
    boot = x[sample].mean(axis=1)
    lo, hi = np.quantile(boot, [0.025, 0.975])
    p = min(1.0, 2 * min((1 + np.count_nonzero(boot <= 0)) / (draws + 1),
                         (1 + np.count_nonzero(boot >= 0)) / (draws + 1)))
    return float(x.mean()), float(lo), float(hi), float(p)


def build_model_diagnostics(folds):
    fold_metric_rows = []
    segment_rows = []
    per_series_rows = []
    stability_rows = []
    model_names = [m for m in POINT_MODELS if m in folds[0]["series"][0]["predictions"]]

    for fold in folds:
        series_list = fold["series"]
        scales = historical_scale_labels(series_list)
        for s, scale in zip(series_list, scales):
            s["_pattern"] = demand_pattern(s)
            s["_scale"] = scale

        for horizon in HORIZONS:
            rows = []
            for s in series_list:
                a_total = float(np.asarray(s["actual"], float)[:horizon].sum())
                for model in model_names:
                    p_total = float(np.asarray(s["predictions"][model], float)[:horizon].sum())
                    abs_error = abs(a_total - p_total)
                    series_wape = abs_error / a_total if a_total > 0 else np.nan
                    rows.append({"id": s["id"], "model": model, "actual_total": a_total,
                                 "predicted_total": p_total, "absolute_total_error": abs_error,
                                 "series_wape": series_wape, "pattern": s["_pattern"],
                                 "historical_volume_segment": s["_scale"]})
                    per_series_rows.append({
                        "fold": fold["fold"], "origin": fold["origin"], "horizon": horizon,
                        "id": s["id"], "model": model, "actual_total": a_total,
                        "predicted_total": p_total, "absolute_total_error": abs_error,
                        "series_wape": series_wape,
                        "pattern": s["_pattern"], "historical_volume_segment": s["_scale"],
                    })
            d = pd.DataFrame(rows)
            for model, g in d.groupby("model"):
                valid = g.dropna(subset=["series_wape"])
                pooled = float(g.absolute_total_error.sum() / max(g.actual_total.sum(), 1e-9))
                fold_metric_rows.append({
                    "fold": fold["fold"], "origin": fold["origin"], "horizon": horizon,
                    "model": model, "series_count": int(len(g)),
                    "zero_total_series": int((g.actual_total <= 0).sum()),
                    "micro_cumulative_WAPE": pooled,
                    "macro_cumulative_WAPE": float(valid.series_wape.mean()) if len(valid) else np.nan,
                    "median_series_WAPE": float(valid.series_wape.median()) if len(valid) else np.nan,
                    "p90_series_WAPE": float(valid.series_wape.quantile(.90)) if len(valid) else np.nan,
                    "mean_actual_total": float(g.actual_total.mean()),
                })
            for segment_type, segment_col in (
                ("historical_demand_pattern", "pattern"),
                ("historical_volume", "historical_volume_segment"),
            ):
                for (segment, model), g in d.groupby([segment_col, "model"]):
                    valid = g.dropna(subset=["series_wape"])
                    segment_rows.append({
                        "fold": fold["fold"], "origin": fold["origin"], "horizon": horizon,
                        "segment_type": segment_type, "segment": segment, "model": model,
                        "series_count": int(len(g)),
                        "micro_cumulative_WAPE": float(g.absolute_total_error.sum() /
                                                       max(g.actual_total.sum(), 1e-9)),
                        "macro_cumulative_WAPE": float(valid.series_wape.mean()) if len(valid) else np.nan,
                        "aggregate_bias": float((g.predicted_total.sum() - g.actual_total.sum()) /
                                                max(g.actual_total.sum(), 1e-9)),
                    })
            winner_micro = (d.groupby("model").absolute_total_error.sum() /
                            d.groupby("model").actual_total.sum().clip(lower=1e-9)).sort_values()
            winner_macro = d.groupby("model").series_wape.mean().sort_values()
            stability_rows.append({
                "fold": fold["fold"], "origin": fold["origin"], "horizon": horizon,
                "micro_WAPE_winner": winner_micro.index[0],
                "micro_WAPE": float(winner_micro.iloc[0]),
                "macro_WAPE_winner": winner_macro.index[0],
                "macro_WAPE": float(winner_macro.iloc[0]),
                "micro_macro_same_winner": bool(winner_micro.index[0] == winner_macro.index[0]),
            })

    pd.DataFrame(fold_metric_rows).to_csv(OUT / "aggregate_macro_consistency.csv", index=False)
    pd.DataFrame(segment_rows).to_csv(OUT / "segment_model_metrics.csv", index=False)
    pd.DataFrame(per_series_rows).to_csv(OUT / "per_series_cumulative_metrics.csv", index=False)
    pd.DataFrame(stability_rows).to_csv(OUT / "model_selection_stability.csv", index=False)

    # Paired cluster bootstrap over item-store series. Each bootstrap draw
    # recomputes the micro WAPE difference within each origin and then averages
    # origins, exactly matching fixed_origin_model_comparison.csv.
    per = pd.DataFrame(per_series_rows)
    boot_rows = []
    for horizon in HORIZONS:
        hdf = per[per.horizon == horizon]
        fold_ids = sorted(hdf.fold.unique())
        series_ids = sorted(hdf.id.unique())
        actual_matrix = np.zeros((len(fold_ids), len(series_ids)), dtype=float)
        error_matrices = {
            model: np.zeros((len(fold_ids), len(series_ids)), dtype=float)
            for model in model_names
        }
        wape_matrices = {
            model: np.full((len(fold_ids), len(series_ids)), np.nan, dtype=float)
            for model in model_names
        }
        for fi, fold_id in enumerate(fold_ids):
            fg = hdf[hdf.fold == fold_id]
            base = fg.drop_duplicates("id").set_index("id").reindex(series_ids)
            actual_matrix[fi] = base.actual_total.to_numpy(float)
            for model in model_names:
                mg = fg[fg.model == model].set_index("id").reindex(series_ids)
                error_matrices[model][fi] = mg.absolute_total_error.fillna(0).to_numpy(float)
                wape_matrices[model][fi] = mg.series_wape.to_numpy(float)
        # Keep zero-total series in the micro bootstrap: their forecast errors
        # contribute to the WAPE numerator even though their individual WAPE
        # is undefined. Macro calculations below omit only undefined series.
        n_series = actual_matrix.shape[1]
        if n_series == 0:
            continue
        rng = np.random.default_rng(SEED + horizon)
        draws = rng.integers(0, n_series, size=(5000, n_series))
        for candidate in model_names:
            for reference in ("Moving_average_7", "Seasonal_naive"):
                if candidate not in error_matrices or reference not in error_matrices:
                    continue
                observed_micro = float(np.mean([
                    error_matrices[candidate][fi].sum() / max(actual_matrix[fi].sum(), 1e-9)
                    - error_matrices[reference][fi].sum() / max(actual_matrix[fi].sum(), 1e-9)
                    for fi in range(len(fold_ids))
                ]))
                sampled_denom = actual_matrix[:, draws].sum(axis=2)
                cand_draw = error_matrices[candidate][:, draws].sum(axis=2) / np.maximum(sampled_denom, 1e-9)
                ref_draw = error_matrices[reference][:, draws].sum(axis=2) / np.maximum(sampled_denom, 1e-9)
                micro_draws = (cand_draw - ref_draw).mean(axis=0)
                micro_low, micro_high = np.quantile(micro_draws, [.025, .975])
                micro_p = min(1.0, 2 * min(
                    (1 + np.count_nonzero(micro_draws <= 0)) / 5001,
                    (1 + np.count_nonzero(micro_draws >= 0)) / 5001,
                ))
                candidate_macro = np.nanmean(wape_matrices[candidate], axis=0)
                reference_macro = np.nanmean(wape_matrices[reference], axis=0)
                macro_delta = candidate_macro - reference_macro
                macro_delta = macro_delta[np.isfinite(macro_delta)]
                macro_mean, macro_low, macro_high, macro_p = bootstrap_delta(
                    macro_delta, seed=SEED + horizon, draws=5000
                )
                boot_rows.append({
                    "horizon": horizon, "candidate": candidate, "reference": reference,
                    "series_count": n_series, "origins": len(fold_ids),
                    "micro_fold_average_WAPE_delta_pp": observed_micro * 100,
                    "micro_ci_95_low_pp": float(micro_low * 100),
                    "micro_ci_95_high_pp": float(micro_high * 100),
                    "micro_bootstrap_p_two_sided": float(micro_p),
                    "macro_mean_per_series_WAPE_delta_pp": macro_mean * 100,
                    "macro_ci_95_low_pp": macro_low * 100,
                    "macro_ci_95_high_pp": macro_high * 100,
                    "macro_bootstrap_p_two_sided": macro_p,
                    "interpretation": "negative delta favours candidate; micro bootstrap reproduces mean fold-level pooled WAPE",
                })
    pd.DataFrame(boot_rows).to_csv(OUT / "paired_series_bootstrap_cumulative.csv", index=False)

    # Summarise stability over origins using the same fold-level micro/macro metrics.
    fm = pd.DataFrame(fold_metric_rows)
    ranks = []
    for (horizon, fold), g in fm.groupby(["horizon", "fold"]):
        for metric in ("micro_cumulative_WAPE", "macro_cumulative_WAPE"):
            for rank, row in enumerate(g.sort_values(metric).itertuples(), 1):
                ranks.append({"horizon": horizon, "fold": fold, "metric": metric,
                              "model": row.model, "rank": rank})
    rank_df = pd.DataFrame(ranks)
    rank_df.groupby(["horizon", "metric", "model"], as_index=False).agg(
        mean_rank=("rank", "mean"), best_origin_count=("rank", lambda x: int((x == 1).sum())),
        origins=("rank", "count"),
    ).to_csv(OUT / "model_rank_stability.csv", index=False)
    return model_names


def build_residual_quantile_intervals(folds, model_names):
    """Segment-conditional signed-residual intervals, calibrated on prior origins."""
    calibration, final = folds[:-1], folds[-1]
    models = [m for m in INTERVAL_MODELS if m in model_names]
    rows = []
    for model in models:
        # Calibration residuals are indexed by historical demand pattern and day.
        residuals = {(pattern, day): [] for pattern in
                     ("smooth", "intermittent", "erratic", "lumpy", "all_zero_history")
                     for day in range(28)}
        global_residuals = {day: [] for day in range(28)}
        for fold in calibration:
            for s in fold["series"]:
                pattern = demand_pattern(s)
                actual = np.asarray(s["actual"], float)
                pred = np.asarray(s["predictions"][model], float)
                for day in range(min(28, len(actual))):
                    residual = float(actual[day] - pred[day])
                    residuals[(pattern, day)].append(residual)
                    global_residuals[day].append(residual)

        for nominal in (.80, .90, .95):
            alpha = 1 - nominal
            for s in final["series"]:
                pass
            grouped = {}
            for s in final["series"]:
                pattern = demand_pattern(s)
                actual = np.asarray(s["actual"], float)
                pred = np.asarray(s["predictions"][model], float)
                for start, end, bucket in HORIZON_BUCKETS:
                    for day in range(start - 1, min(end, len(actual))):
                        cal = residuals[(pattern, day)]
                        fallback = False
                        if len(cal) < 40:
                            cal = global_residuals[day]
                            fallback = True
                        lower_adj = percentile_higher(cal, alpha / 2)
                        upper_adj = percentile_higher(cal, 1 - alpha / 2)
                        lo = max(0.0, pred[day] + lower_adj)
                        hi = max(lo, pred[day] + upper_adj)
                        key = (pattern, bucket)
                        item = grouped.setdefault(key, {
                            "covered": [], "width": [], "calibration_n": [],
                            "fallback": [], "actual": [], "pred": [],
                        })
                        item["covered"].append(lo <= actual[day] <= hi)
                        item["width"].append(hi - lo)
                        item["calibration_n"].append(len(cal))
                        item["fallback"].append(fallback)
                        item["actual"].append(actual[day])
                        item["pred"].append(pred[day])
            for (pattern, bucket), g in grouped.items():
                rows.append({
                    "model": model, "nominal_coverage": nominal,
                    "demand_pattern": pattern, "horizon_bucket": bucket,
                    "observations": len(g["covered"]),
                    "empirical_coverage": float(np.mean(g["covered"])),
                    "mean_interval_width": float(np.mean(g["width"])),
                    "median_calibration_sample": float(np.median(g["calibration_n"])),
                    "global_fallback_fraction": float(np.mean(g["fallback"])),
                    "calibration_origins": len(calibration),
                    "evaluation_origin": final["origin"],
                    "method": "nonnegative interval from segment/day signed residual quantiles",
                })
    pd.DataFrame(rows).to_csv(OUT / "interval_coverage_by_segment.csv", index=False)
    # Compact model-level summary for the report.
    if rows:
        d = pd.DataFrame(rows)
        d = d.assign(
            covered_observations=d.empirical_coverage * d.observations,
            total_interval_width=d.mean_interval_width * d.observations,
        )
        summary = d.groupby(["model", "nominal_coverage"], as_index=False).agg(
            covered_observations=("covered_observations", "sum"),
            observations=("observations", "sum"),
            total_interval_width=("total_interval_width", "sum"),
            segments=("demand_pattern", "nunique"),
            horizon_buckets=("horizon_bucket", "nunique"),
        )
        summary["empirical_coverage"] = summary.covered_observations / summary.observations
        summary["mean_interval_width"] = summary.total_interval_width / summary.observations
        summary.drop(columns=["covered_observations", "total_interval_width"]).to_csv(
            OUT / "fixed_origin_interval_diagnostics.csv", index=False)
    else:
        pd.DataFrame(columns=["model", "nominal_coverage", "empirical_coverage",
                              "mean_interval_width"]).to_csv(
            OUT / "fixed_origin_interval_diagnostics.csv", index=False)


def select_series_model(series_id, candidate_folds, model_names, series_by_fold=None):
    scores = {}
    for model in model_names:
        errors = []
        for fold in candidate_folds:
            if series_by_fold is not None:
                s = series_by_fold.get(fold["fold"], {}).get(series_id)
            else:
                s = next((x for x in fold["series"] if x["id"] == series_id), None)
            if s is None:
                continue
            a, p = cumulative_error(s, model, 28)
            errors.append(abs(a - p) / max(a, 1.0))
        if errors:
            scores[model] = float(np.mean(errors))
    return min(scores, key=scores.get) if scores else "Moving_average_7"


def build_inventory_tuning(folds, model_names):
    """Tune a small policy grid on development folds; final origin stays untouched."""
    dev, final = folds[:-1], folds[-1]
    usable = [m for m in model_names if m in POINT_MODELS]
    usable = [m for m in usable if m not in ("ADIDA", "Croston_SBA")]
    series_by_fold = {f["fold"]: {s["id"]: s for s in f["series"]} for f in folds}
    lead_grid, review_grid, service_grid = (1, 3, 7), (1, 3, 7), (.80, .90, .95)
    scenarios = {
        "holding_emphasis": {"holding": .10, "ordering": 5.0, "stockout": 1.0},
        "balanced": {"holding": .05, "ordering": 5.0, "stockout": 2.0},
        "service_emphasis": {"holding": .025, "ordering": 5.0, "stockout": 4.0},
    }

    def make_selection(train_folds, series_id):
        return select_series_model(series_id, train_folds, usable, series_by_fold)

    safety_cache = {}
    def safety_for(series, model, train_folds, protection, service):
        pattern = demand_pattern(series)
        fold_key = tuple(f["fold"] for f in train_folds)
        cache_key = (fold_key, protection, service)
        if cache_key not in safety_cache:
            pools = {}
            all_residuals = []
            for calibration_fold in train_folds:
                selection_folds = [f for f in train_folds
                                   if f["fold"] != calibration_fold["fold"]]
                if not selection_folds:
                    continue
                for old in calibration_fold["series"]:
                    # Cross-fit model selection: never choose a forecaster using
                    # the same origin whose residual enters the safety buffer.
                    old_model = select_series_model(
                        old["id"], selection_folds, usable, series_by_fold
                    )
                    a, p = cumulative_error(old, old_model, protection)
                    residual = a - p
                    pools.setdefault(demand_pattern(old), []).append(residual)
                    all_residuals.append(residual)
            safety_cache[cache_key] = (pools, all_residuals)
        pools, all_residuals = safety_cache[cache_key]
        residuals = pools.get(pattern, [])
        if len(residuals) < 10:
            residuals = all_residuals
        return max(0.0, percentile_higher(residuals, service))

    def replay(series, model, fold, lead, review, service, costs, train_folds):
        pred = np.asarray(series["predictions"][model], float)
        actual = np.asarray(series["actual"], float)
        protection = lead + review
        if protection > len(pred):
            return None
        safety = safety_for(series, model, train_folds, protection, service)
        target = float(np.maximum(pred[:protection], 0).sum() + safety)
        policy = {
            "target_inventory_position": target, "reorder_point": target,
            "review_period_days": review, "min_order_quantity": 5.0,
            "max_order_quantity": 500.0,
        }
        initial = max(float(series.get("history_mean", 0.0)) * lead, 5.0)
        sim = simulate(
            pd.DataFrame({"date": pd.date_range(fold["origin"], periods=len(actual), freq="D"),
                          "demand": actual}),
            policy, initial_inventory=initial, lead_time_days=lead,
            holding_cost_per_unit_day=costs["holding"],
            ordering_cost_per_order=costs["ordering"],
            stockout_cost_per_unit=costs["stockout"],
        )
        demand = float(sim.demand.sum())
        return {
            "total_cost": float(sim.total_cost.sum()),
            "holding_cost": float(sim.holding_cost.sum()),
            "ordering_cost": float(sim.ordering_cost.sum()),
            "stockout_cost": float(sim.stockout_cost.sum()),
            "stockout_units": float(sim.stockout_units.sum()),
            "average_inventory": float(sim.ending_inventory.mean()),
            "fill_rate": float(sim.fulfilled.sum()) / demand if demand else 1.0,
        }

    # Cross-fit forecaster selection for development replay: each origin is
    # scored with a model selected using the other development origins.
    dev_records = []
    for fold in dev:
        training = [f for f in dev if f["fold"] != fold["fold"]]
        for series in fold["series"]:
            model = make_selection(training, series["id"])
            if model not in series["predictions"]:
                continue
            for scenario, costs in scenarios.items():
                for lead, review, service in itertools.product(
                    lead_grid, review_grid, service_grid
                ):
                    result = replay(series, model, fold, lead, review, service, costs, training)
                    if result is not None:
                        dev_records.append({
                            "fold": fold["fold"], "id": series["id"], "model": model,
                            "scenario": scenario, "lead_time_days": lead,
                            "review_period_days": review, "service_level": service, **result,
                        })
    dev_df = pd.DataFrame(dev_records)
    selected = {}
    tuning_rows = []
    for scenario in scenarios:
        g = dev_df[dev_df.scenario == scenario]
        scores = g.groupby(["lead_time_days", "review_period_days", "service_level"],
                           as_index=False).agg(
            validation_mean_cost=("total_cost", "mean"),
            validation_mean_fill_rate=("fill_rate", "mean"),
            validation_mean_stockout_units=("stockout_units", "mean"),
            development_folds=("fold", "nunique"),
        ).sort_values(["validation_mean_cost", "validation_mean_stockout_units"])
        best = scores.iloc[0]
        params = (int(best.lead_time_days), int(best.review_period_days), float(best.service_level))
        selected[scenario] = params
        tuning_rows.append({"scenario": scenario, **scenarios[scenario],
                            "selected_lead_time_days": params[0],
                            "selected_review_period_days": params[1],
                            "selected_service_level": params[2],
                            **best.to_dict()})

    # Final untouched replay: choose forecasters using all development folds,
    # and calibrate the safety stock only from those same prior origins.
    final_models = {s["id"]: make_selection(dev, s["id"]) for s in final["series"]}
    final_rows = []
    for s in final["series"]:
        model = final_models[s["id"]]
        for scenario, costs in scenarios.items():
            lead, review, service = selected[scenario]
            tuned = replay(s, model, final, lead, review, service, costs, dev)
            if tuned:
                final_rows.append({
                    "id": s["id"], "selected_forecaster": model, "policy": "tuned_forecast_driven",
                    "scenario": scenario, "lead_time_days": lead,
                    "review_period_days": review, "service_level": service, **tuned,
                })
            # Historical comparator uses the same lead/review as tuned policy,
            # but its target is derived only from pre-origin historical moments.
            baseline_policy = calculate_policy(InventoryPolicy(
                max(0.0, float(s.get("history_mean", 0.0))),
                max(0.0, float(s.get("history_std", 0.0))),
                lead, .80, review, 5.0, 500.0,
            ))
            baseline_sim = simulate(
                pd.DataFrame({"date": pd.date_range(final["origin"],
                                                    periods=len(s["actual"]), freq="D"),
                              "demand": np.asarray(s["actual"], float)}),
                baseline_policy,
                initial_inventory=max(float(s.get("history_mean", 0.0)) * lead, 5.0),
                lead_time_days=lead, holding_cost_per_unit_day=costs["holding"],
                ordering_cost_per_order=costs["ordering"],
                stockout_cost_per_unit=costs["stockout"],
            )
            demand = float(baseline_sim.demand.sum())
            final_rows.append({
                "id": s["id"], "selected_forecaster": "historical_statistics",
                "policy": "historical_baseline", "scenario": scenario,
                "lead_time_days": lead, "review_period_days": review,
                "service_level": .80,
                "total_cost": float(baseline_sim.total_cost.sum()),
                "holding_cost": float(baseline_sim.holding_cost.sum()),
                "ordering_cost": float(baseline_sim.ordering_cost.sum()),
                "stockout_cost": float(baseline_sim.stockout_cost.sum()),
                "stockout_units": float(baseline_sim.stockout_units.sum()),
                "average_inventory": float(baseline_sim.ending_inventory.mean()),
                "fill_rate": float(baseline_sim.fulfilled.sum()) / demand if demand else 1.0,
            })

    final_df = pd.DataFrame(final_rows)
    final_df.to_csv(OUT / "fixed_origin_inventory_replay_by_series.csv", index=False)
    if not final_df.empty:
        final_df.groupby(["scenario", "policy"], as_index=False).agg(
            total_cost=("total_cost", "mean"), holding_cost=("holding_cost", "mean"),
            ordering_cost=("ordering_cost", "mean"), stockout_cost=("stockout_cost", "mean"),
            stockout_units=("stockout_units", "mean"),
            average_inventory=("average_inventory", "mean"), fill_rate=("fill_rate", "mean"),
            series_count=("id", "nunique"),
        ).to_csv(OUT / "fixed_origin_inventory_replay_summary.csv", index=False)
    pd.DataFrame(tuning_rows).to_csv(OUT / "inventory_policy_tuning.csv", index=False)
    dev_df.to_csv(OUT / "inventory_policy_development_grid.csv", index=False)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    folds = json.loads(PRED.read_text())
    if len(folds) < 3:
        raise RuntimeError("At least three origins are required for development plus final evaluation.")
    models = build_model_diagnostics(folds)
    build_residual_quantile_intervals(folds, models)
    build_inventory_tuning(folds, models)
    bootstrap_summary = pd.read_csv(OUT / "paired_series_bootstrap_cumulative.csv").query(
        "horizon == 28 and reference == 'Seasonal_naive'"
    )
    print(bootstrap_summary.sort_values(
        "macro_mean_per_series_WAPE_delta_pp"
    ).to_string(index=False))
    print(pd.read_csv(OUT / "fixed_origin_inventory_replay_summary.csv").to_string(index=False))
    print("Research-quality diagnostics completed.")


if __name__ == "__main__":
    main()
