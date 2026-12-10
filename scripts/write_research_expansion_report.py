"""Build the combined report for the expanded retail demand research track."""
from __future__ import annotations
import json
from pathlib import Path
import pandas as pd
from src.utils.config import ROOT

OUT = ROOT / "reports/research_expansion"
FULL = ROOT / "reports/full_population_forecasting"
EDA = ROOT / "reports/eda/full_data"
TABLES = ROOT / "reports/tables"

def read_csv(path: Path) -> pd.DataFrame:
    if not path.is_file() or path.stat().st_size == 0:
        raise FileNotFoundError(f"Required research output is missing: {path}")
    return pd.read_csv(path)

def markdown_table(frame: pd.DataFrame, columns=None) -> str:
    if columns:
        frame = frame[columns]
    return frame.to_markdown(index=False)

def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    eda = json.loads((EDA / "full_eda_summary.json").read_text())
    full_metrics = read_csv(FULL / "full_population_forecast_metrics.csv")
    full_overall = full_metrics.loc[full_metrics.segment_type.eq("overall")].copy()
    rolling = read_csv(TABLES / "rolling_origin_refit_summary.csv")
    rolling_folds = read_csv(TABLES / "rolling_origin_refit_by_fold.csv")
    covariates = read_csv(OUT / "calendar_covariate_ablation_by_origin.csv")
    cov_summary = json.loads((OUT / "calendar_covariate_ablation_summary.json").read_text())
    censoring = read_csv(OUT / "synthetic_censoring_stress_summary.csv")
    inventory = read_csv(TABLES / "inventory_sensitivity_summary.csv")
    model_meta = json.loads((FULL / "forecast_run_metadata.json").read_text())

    full_cols = [c for c in ("model", "split", "segment_type", "segment", "observations", "MAE", "RMSE", "WAPE", "bias") if c in full_overall]
    rolling_cols = [c for c in ("model", "WAPE", "MAE", "RMSE", "bias", "series_count", "observation_count", "fold_count") if c in rolling]
    cov_cols = [c for c in ("fold", "origin", "model", "series_count", "rows", "WAPE", "MAE", "bias") if c in covariates]
    censor_cols = [c for c in ("scenario", "censoring_rate", "mechanism", "series_count", "pooled_WAPE", "macro_series_wape", "forecast_bias_pct") if c in censoring]
    inventory_cols = [c for c in ("lead_time_days", "review_period_days", "service_level_target", "cost_scenario", "baseline_total_cost", "candidate_total_cost", "baseline_fill_rate", "candidate_fill_rate", "fill_rate_change_pp", "cost_change_pct_vs_80pct") if c in inventory]

    lines = [
        "# Expanded M5 demand forecasting and inventory research", "",
        "## Executive summary", "",
        f"- Full-population EDA: **{int(eda['series_count']):,} item-store series**, {int(eda['date_count']):,} dates, {int(eda['series_count'] * eda['date_count']):,} historical series-day cells.",
        f"- Full-population global forecast: **{int(model_meta['population_series']):,} series**, 28-day horizon, evaluated on the full population at the documented untouched test origin.",
        f"- Detailed rolling-origin and covariate studies: curated **200-series panel**, expanded to {int(cov_summary['origins'])} chronological origins.",
        "- Dashboard: unchanged.", "",
        "## Phase 1 — full 30,490-series evaluation", "",
        "The full-population track is distinct from the selected-panel experiments. The global LightGBM evaluation includes the complete 30,490-series evaluation population; training sample selection is documented separately. This supports a full-population result at the tested origin, not proof of performance across every future period.", "",
        markdown_table(full_overall, full_cols), "",
        "## Phase 2 — expanded chronological robustness", "",
        f"The selected-panel rolling backtest uses {int(rolling_folds.fold.nunique())} non-overlapping 28-day origins, with model refitting at each origin. This is not an all-population temporal evaluation.", "",
        markdown_table(rolling, rolling_cols), "",
        "### Fold-level results", "",
        markdown_table(rolling_folds, [c for c in ("fold", "train_end", "test_start", "test_end", "series_count", "model", "WAPE", "MAE", "RMSE", "bias") if c in rolling_folds]), "",
        "## Phase 3 — future-known calendar covariates and leakage audit", "",
        "Two one-step-ahead models were compared on identical rolling origins: historical/static features only, and the same features plus M5 calendar event and SNAP flags. Future sell prices and price changes were excluded because their availability at each forecast origin is not established. Lag lineage was checked against within-series historical shifts.", "",
        markdown_table(covariates, cov_cols), "",
        f"Macro per-series WAPE delta (calendar minus history-only): **{cov_summary['macro_series_WAPE_delta_calendar_minus_history_pp']:.3f} percentage points**; 95% series-bootstrap interval: **{cov_summary['macro_series_delta_bootstrap_95ci_pp']}**.", "",
        "This is a predictive ablation, not a causal estimate of event or SNAP effects. M5 calendar values are treated as known in advance; no future realized demand is used as a feature.", "",
        "## Phase 4 — stockout-censored demand investigation", "",
        "M5 has no verified on-hand inventory, availability or stockout labels. The following experiment is therefore a synthetic censoring stress test: positive historical sales are artificially masked at controlled rates, randomly or preferentially for the largest positive days. A known-rate correction is shown only for the random-censoring case.", "",
        markdown_table(censoring, censor_cols), "",
        "**Interpretation:** these results quantify sensitivity to artificial censoring of observed sales. They do not identify actual M5 stockouts, recover latent customer demand or validate a censored-demand model. Operational inventory and availability data are required for that.", "",
        "## Phase 5 — inventory replay and sensitivity", "",
        "Inventory sensitivity uses historical M5 sales and explicit hypothetical holding, ordering and stockout cost assumptions. It evaluates service-level and lead-time trade-offs; the costs are not retailer-supplied economics.", "",
        markdown_table(inventory, inventory_cols), "",
        "**Interpretation:** simulated policy differences are conditional on the selected cost ratios, deterministic lead times and available historical sales. They are not realized financial savings.", "",
        "## Phase 6 — prospective operational validation", "",
        "This phase cannot be executed with M5 alone. It requires a retailer or partner to supply item-store-day inventory and operational records. The project includes the validation protocol in OPERATIONAL_VALIDATION_PROTOCOL.md; until a controlled pilot is run, realized inventory savings remain unproven.", "",
        "## Reproducibility and artifacts", "",
        "- Full-population EDA: reports/eda/full_data/.",
        "- Full-population forecast: reports/full_population_forecasting/.",
        "- Rolling-origin tables: reports/tables/rolling_origin_refit_*.csv.",
        "- Calendar covariate audit: reports/research_expansion/calendar_covariate_*.",
        "- Synthetic censoring: reports/research_expansion/synthetic_censoring_*.",
        "- Detailed 200-series analysis: reports/data_science_completion/.",
        "- R2 publication prefix: reports/research_expansion/ and reports/data_science_completion/.", "",
        "## Final evidence statement", "",
        "The work extends full-population descriptive and forecasting evidence, increases rolling-origin evidence on the curated 200-series panel, and adds a known-calendar covariate ablation plus synthetic censoring and inventory sensitivity experiments. It does not establish full-population temporal robustness, actual stockout reconstruction or realized retailer savings. Those claims require further data and validation.",
    ]
    (OUT / "RESEARCH_EXPANSION_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {OUT / 'RESEARCH_EXPANSION_REPORT.md'}")

if __name__ == "__main__":
    main()
