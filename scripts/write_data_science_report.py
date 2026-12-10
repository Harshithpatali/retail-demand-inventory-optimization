"""Render a research report from fixed-origin, matched-estimand diagnostics."""
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports/data_science_completion"


def table(frame):
    return frame.to_markdown(index=False)


def main():
    metrics = pd.read_csv(OUT / "fixed_origin_model_comparison.csv")
    meta = pd.read_json(OUT / "fixed_origin_metadata.json", typ="series")
    paired = pd.read_csv(OUT / "paired_series_bootstrap_cumulative.csv")
    consistency = pd.read_csv(OUT / "aggregate_macro_consistency.csv")
    stability = pd.read_csv(OUT / "model_selection_stability.csv")
    ranks = pd.read_csv(OUT / "model_rank_stability.csv")
    segments = pd.read_csv(OUT / "segment_model_metrics.csv")
    intervals = pd.read_csv(OUT / "fixed_origin_interval_diagnostics.csv")
    interval_segments = pd.read_csv(OUT / "interval_coverage_by_segment.csv")
    inventory = pd.read_csv(OUT / "fixed_origin_inventory_replay_summary.csv")
    tuning = pd.read_csv(OUT / "inventory_policy_tuning.csv")
    shap = pd.read_csv(OUT / "shap_global_feature_importance.csv").head(15)
    residual = pd.read_csv(OUT / "residual_diagnostics.csv")

    paired_28 = paired[paired.horizon == 28].sort_values(
        ["reference", "mean_per_series_cumulative_WAPE_delta_pp"]
    )
    consistency_28 = consistency[consistency.horizon == 28].sort_values(
        ["fold", "micro_cumulative_WAPE"]
    )
    segment_28 = segments[segments.horizon == 28].sort_values(
        ["segment_type", "segment", "micro_cumulative_WAPE"]
    )
    interval_90 = interval_segments[interval_segments.nominal_coverage == .90]

    lines = [
        "# Retail demand forecasting — research-quality evaluation", "",
        f"**Panel scope:** {int(meta['series']):,} item-store series; {int(meta['rows']):,} rows; {int(meta['dates']):,} dates.",
        f"**Evaluation:** {int(meta['origins'])} chronological fixed origins; {int(meta['horizon_days'])}-day recursive forecasts; future actual demand is never fed back.",
        "",
        "> The detailed experiment uses the R2 curated 200-series panel. Its results must not be generalized to the full 30,490-series M5 population.",
        "",
        "## Why pooled WAPE and per-series comparisons differ",
        "The pooled leaderboard uses cumulative horizon totals: absolute error between each series' total actual demand and total forecast, summed across series and divided by total actual demand. The macro metric gives each series equal weight. They answer different questions: portfolio-volume accuracy versus typical item-store accuracy.",
        "",
        "The earlier bootstrap used the sum of daily absolute errors and therefore did not match the cumulative-total leaderboard estimand. The corrected paired bootstrap resamples item-store series as clusters, recomputes pooled cumulative WAPE separately within each origin, and then averages origins (micro interval). It also reports a separate equal-weight macro per-series interval, averaging each series across origins before resampling.",
        "",
        "### Matched cumulative-total paired bootstrap — 28 days",
        "Negative candidate-minus-reference deltas favour the candidate. Confidence intervals describe variation across this selected panel, not population-level uncertainty.",
        "", table(paired_28), "",
        "### Micro versus macro performance by origin",
        "", table(consistency_28), "",
        "## Model selection stability",
        "Origin winners and average ranks show whether a single model is consistently best. Do not promote a model based on a small aggregate difference alone.",
        "", table(stability), "", table(ranks), "",
        "## Historical demand-segment performance",
        "Demand-pattern segments use only pre-origin history: ADI and positive-demand CV-squared thresholds (smooth, intermittent, erratic, lumpy). Volume terciles are also defined from historical mean demand. No future test-period demand is used to assign segments.",
        "", table(segment_28), "",
        "## Residual-quantile prediction intervals",
        "The recursively forecast P10/P90 models were removed: one-step quantile regressors recursively fed their own quantile predictions into lag features and produced unstable multi-step paths. The interval method now estimates signed residual quantiles by forecast day and historical demand pattern using prior origins only, clips the lower bound at zero, and evaluates on the final untouched origin.",
        "",
        "### Overall interval summary",
        "", table(intervals), "",
        "### 90% interval coverage by demand pattern and horizon bucket",
        "", table(interval_90), "",
        "Coverage is empirical on one final chronological origin. Three calibration origins are a small sample; these intervals are not a guarantee under arbitrary distribution shift.",
        "",
        "## Inventory policy tuning",
        "The policy grid is selected on the first three origins and evaluated on the final origin. Forecaster choice is cross-fitted during development and selected using development origins for the final replay. The policy grid varies lead time, review period and target service level. Economic costs are illustrative, not retailer-provided.",
        "", table(tuning), "",
        "### Final untouched inventory replay",
        "", table(inventory), "",
        "A lower simulated cost is conditional on the assumed cost ratios and deterministic lead/review setup. Report service, stockout, holding and cost trade-offs together; do not describe this as realized savings.",
        "",
        "## Residual diagnostics", "", table(residual), "",
        "## SHAP global feature attribution", "", table(shap), "",
        "## Interpretation and limitations",
        "- The aggregate and macro metrics are intentionally both reported; they should not be substituted for one another.",
        "- Model rankings may change by horizon, demand pattern, volume segment and origin.",
        "- Historical demand-pattern classification uses ADI <=/> 1.32 and positive-demand CV-squared <=/> 0.49; it is a diagnostic segmentation, not a claim that these classes are universally optimal.",
        "- Future event, promotion and price effects are not projected when unavailable at the forecast origin.",
        "- Sales are not latent unconstrained demand; stockouts can be indistinguishable from zero demand.",
        "- Inventory lead times are deterministic, the simulation horizon is short, and cost assumptions are hypothetical.",
        "- Only 200 selected series were used in this detailed experiment. Full-population claims require a separate full-population experiment.",
        "",
        "## Reproducibility",
        "Benchmark: scripts/run_data_science_completion.py.",
        "Research diagnostics, interval calibration and policy tuning: scripts/run_research_quality_diagnostics.py.",
        "Workflow: .github/workflows/data-science-completion.yml.",
        "All research tables and this report are uploaded to Cloudflare R2 under reports/data_science_completion/.",
    ]
    (OUT / "DATA_SCIENCE_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("Wrote", OUT / "DATA_SCIENCE_REPORT.md")


if __name__ == "__main__":
    main()
