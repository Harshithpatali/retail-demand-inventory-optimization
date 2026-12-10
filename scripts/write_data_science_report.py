"""Render a recruiter-readable research report from completed experiment tables."""
from pathlib import Path
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"reports/data_science_completion"

def table(frame):
    return frame.to_markdown(index=False)

def main():
    metrics=pd.read_csv(OUT/"fixed_origin_model_comparison.csv")
    meta=pd.read_json(OUT/"fixed_origin_metadata.json",typ="series")
    intervals=pd.read_csv(OUT/"fixed_origin_interval_diagnostics.csv")
    inventory=pd.read_csv(OUT/"fixed_origin_inventory_replay_summary.csv")
    paired=pd.read_csv(OUT/"paired_series_bootstrap.csv")
    shap=pd.read_csv(OUT/"shap_global_feature_importance.csv").head(15)
    residual=pd.read_csv(OUT/"residual_diagnostics.csv")
    lines=[
        "# Retail demand forecasting — Data Science completion report","",
        f"**Panel scope:** {int(meta['series']):,} item-store series and {int(meta['rows']):,} rows across {int(meta['dates']):,} dates.",
        f"**Evaluation:** {int(meta['origins'])} chronological fixed origins; {int(meta['horizon_days'])}-day recursive forecast; future actual demand is never fed back.",
        "",
        "> This is the R2 curated research panel. Do not generalise these results to all 30,490 M5 series unless the downloaded artifact is verified to contain the complete population.",
        "",
        "## Model comparison",
        "Metrics are averaged across chronological origins. Horizon metrics are cumulative demand totals over the first N days after each forecast origin.",
        "",table(metrics.sort_values(["horizon","WAPE"])),"",
        "## Paired item-store bootstrap",
        "Negative WAPE differences favour the candidate. Resampling unit is the item-store series; the intervals quantify uncertainty across this curated panel.",
        "",table(paired),"",
        "## Quantile forecast calibration",
        "Coverage is empirical on the final chronological origin after calibration on earlier origins; it is not a distribution-free guarantee under arbitrary temporal drift.",
        "",table(intervals),"",
        "## Residual diagnostics","",table(residual),"",
        "## SHAP global feature attribution","",table(shap),"",
        "## Inventory replay",
        "All holding, ordering and stockout costs are illustrative assumptions. This is a historical simulation, not realized retailer savings.",
        "",table(inventory),"",
        "## Interpretation and limitations",
        "- Select a model separately by forecast horizon and demand segment; do not assume one global winner.",
        "- The detailed research panel may be selected and is not necessarily representative of the full M5 population.",
        "- Future event, promotion and price effects are not projected when unavailable at the forecast origin.",
        "- Sales are not latent unconstrained demand; stockouts can be indistinguishable from zero demand.",
        "- The inventory replay uses simplified deterministic lead times, a fixed review cycle and assumed cost parameters.",
        "- Quantile calibration uses earlier rolling-origin residuals; distribution shift can invalidate historical coverage.",
        "- The project is a portfolio research prototype, not a production replenishment system.",
        "",
        "## Reproducibility",
        "Source code: scripts/run_data_science_completion.py and scripts/run_fixed_origin_uncertainty_inventory.py.",
        "Workflow: .github/workflows/data-science-completion.yml.",
        "Outputs are saved in this directory and uploaded to Cloudflare R2 under reports/data_science_completion/.",
    ]
    (OUT/"DATA_SCIENCE_REPORT.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print("Wrote",OUT/"DATA_SCIENCE_REPORT.md")

if __name__=="__main__":
    main()
