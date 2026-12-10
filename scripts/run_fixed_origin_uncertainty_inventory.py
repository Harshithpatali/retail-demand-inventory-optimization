"""Fixed-origin interval calibration and inventory replay on the final fold."""
from __future__ import annotations
import json
from pathlib import Path
import numpy as np
import pandas as pd
from src.inventory.inventory_policy import InventoryPolicy, calculate_policy
from src.simulation.inventory_simulator import simulate

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"reports/data_science_completion"
PRED=OUT/"fixed_origin_predictions.json"

def qscore(values, coverage):
    x=np.asarray(values,float); x=x[np.isfinite(x)]
    if not len(x): return float("nan")
    rank=min(len(x),int(np.ceil((len(x)+1)*coverage)))
    return float(np.partition(x,rank-1)[rank-1])

def main():
    folds=json.loads(PRED.read_text())
    if len(folds)<2: raise RuntimeError("At least two rolling origins are required for calibration.")
    calibration=folds[:-1]
    final=folds[-1]
    model_names=sorted(final["series"][0]["predictions"])
    point_model_names=[m for m in model_names if not ("quantile_p10" in m or "quantile_p90" in m)]
    interval_rows=[]
    for model in point_model_names:
        for nominal in (0.80,0.90,0.95):
            residuals_by_day={day:[] for day in range(28)}
            for fold in calibration:
                for s in fold["series"]:
                    pred=np.asarray(s["predictions"][model],float)
                    actual=np.asarray(s["actual"],float)
                    for day in range(min(28,len(actual))):
                        residuals_by_day[day].append(abs(actual[day]-pred[day]))
            covered=[]; widths=[]
            for s in final["series"]:
                p=np.asarray(s["predictions"][model],float)
                y=np.asarray(s["actual"],float)
                for day in range(min(28,len(y))):
                    radius=qscore(residuals_by_day[day],nominal)
                    lo=max(0.0,p[day]-radius); hi=max(0.0,p[day]+radius)
                    covered.append(lo<=y[day]<=hi); widths.append(hi-lo)
            interval_rows.append({"model":model,"nominal_coverage":nominal,
                "empirical_coverage":float(np.mean(covered)),
                "mean_interval_width":float(np.mean(widths)),
                "calibration_origins":len(calibration),"evaluation_origin":final["origin"],
                "calibration_unit":"absolute residuals pooled across prior fixed-origin folds by horizon day"})
    # Native P10/P90 quantile forecasts, then horizon-day residual calibration
    # using only earlier rolling origins. The calibration correction is evaluated
    # once on the final untouched origin.
    if "LightGBM_quantile_p10" in model_names and "LightGBM_quantile_p90" in model_names:
        for nominal in (0.80,0.90):
            tail=(1-nominal)/2
            lower_scores={d:[] for d in range(28)}
            upper_scores={d:[] for d in range(28)}
            for fold in calibration:
                for s in fold["series"]:
                    a=np.asarray(s["actual"],float)
                    lo=np.asarray(s["predictions"]["LightGBM_quantile_p10"],float)
                    hi=np.asarray(s["predictions"]["LightGBM_quantile_p90"],float)
                    for d in range(min(28,len(a))):
                        lower_scores[d].append(a[d]-lo[d])
                        upper_scores[d].append(a[d]-hi[d])
            covered=[]; widths=[]
            for s in final["series"]:
                a=np.asarray(s["actual"],float)
                lo=np.asarray(s["predictions"]["LightGBM_quantile_p10"],float)
                hi=np.asarray(s["predictions"]["LightGBM_quantile_p90"],float)
                for d in range(min(28,len(a))):
                    lo_adj=lo[d]+qscore(lower_scores[d],tail)
                    hi_adj=hi[d]+qscore(upper_scores[d],1-tail)
                    lo_adj=max(0.0,lo_adj); hi_adj=max(lo_adj,hi_adj)
                    covered.append(lo_adj<=a[d]<=hi_adj); widths.append(hi_adj-lo_adj)
            interval_rows.append({"model":"LightGBM_quantile_calibrated","nominal_coverage":nominal,
                "empirical_coverage":float(np.mean(covered)),
                "mean_interval_width":float(np.mean(widths)),
                "calibration_origins":len(calibration),"evaluation_origin":final["origin"],
                "calibration_unit":"asymmetric lower/upper residual corrections by forecast day"})
    pd.DataFrame(interval_rows).to_csv(OUT/"fixed_origin_interval_diagnostics.csv",index=False)

    # Policy selection is performed using calibration folds only; final fold is
    # a single untouched historical replay. Costs are abstract assumptions.
    inv_cfg={"holding":0.05,"ordering":5.0,"stockout":2.0,
             "lead":7,"review":7,"service":0.90,"min_order":5.0,"max_order":500.0}
    rows=[]
    for s in final["series"]:
        y=np.asarray(s["actual"],float)
        hist_mean=max(0.0,float(s["history_mean"]))
        hist_std=max(0.0,float(s["history_std"]))
        lead,review=inv_cfg["lead"],inv_cfg["review"]
        # Select point forecaster from prior-fold WAPE for this series where possible.
        scores={}
        prior_by_id={f["fold"]: next((x for x in f["series"] if x["id"]==s["id"]),None) for f in calibration}
        for model in point_model_names:
            errors=[]
            for old in prior_by_id.values():
                if old is not None:
                    errors.extend((np.abs(np.asarray(old["actual"])-np.asarray(old["predictions"][model]))).tolist())
            scores[model]=float(np.mean(errors)) if errors else float("inf")
        selected=min(scores,key=scores.get)
        forecast=np.asarray(s["predictions"][selected],float)
        protection=lead+review
        if len(forecast)<protection or len(y)<1: continue
        block_errors=[]
        for old in prior_by_id.values():
            if old is not None and len(old["actual"])>=protection:
                block_errors.append(abs(float(np.sum(old["actual"][:protection])-np.sum(old["predictions"][selected][:protection]))))
        pooled=[]
        for f in calibration:
            for old in f["series"]:
                if len(old["actual"])>=protection:
                    pooled.append(abs(float(np.sum(old["actual"][:protection])-np.sum(old["predictions"][selected][:protection]))))
        safety=qscore(block_errors if len(block_errors)>=5 else pooled,inv_cfg["service"])
        target=float(np.maximum(forecast[:protection],0).sum()+safety)
        baseline=calculate_policy(InventoryPolicy(hist_mean,hist_std,lead,0.80,review,
            inv_cfg["min_order"],inv_cfg["max_order"]))
        forecast_policy={"target_inventory_position":target,"reorder_point":target,
            "review_period_days":review,"min_order_quantity":inv_cfg["min_order"],
            "max_order_quantity":inv_cfg["max_order"]}
        for label,policy in (("historical_baseline",baseline),("forecast_driven",forecast_policy)):
            sim=simulate(pd.DataFrame({"date":pd.date_range(final["origin"],periods=len(y),freq="D"),"demand":y}),
                policy,initial_inventory=max(hist_mean*lead,inv_cfg["min_order"]),
                lead_time_days=lead,holding_cost_per_unit_day=inv_cfg["holding"],
                ordering_cost_per_order=inv_cfg["ordering"],stockout_cost_per_unit=inv_cfg["stockout"])
            demand=float(sim.demand.sum()); fulfilled=float(sim.fulfilled.sum())
            rows.append({"id":s["id"],"selected_forecaster":selected,"policy":label,
                "total_cost":float(sim.total_cost.sum()),"holding_cost":float(sim.holding_cost.sum()),
                "ordering_cost":float(sim.ordering_cost.sum()),"stockout_cost":float(sim.stockout_cost.sum()),
                "stockout_units":float(sim.stockout_units.sum()),
                "average_inventory":float(sim.ending_inventory.mean()),
                "fill_rate":fulfilled/demand if demand else 1.0})
    result=pd.DataFrame(rows)
    result.to_csv(OUT/"fixed_origin_inventory_replay_by_series.csv",index=False)
    if not result.empty:
        summary=result.groupby("policy",as_index=False).mean(numeric_only=True)
        summary.to_csv(OUT/"fixed_origin_inventory_replay_summary.csv",index=False)
        print(summary.to_string(index=False))
    print(pd.DataFrame(interval_rows).to_string(index=False))

if __name__=="__main__":
    main()
