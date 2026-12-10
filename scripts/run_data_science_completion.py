"""Fixed-origin, recursive multi-horizon retail forecasting benchmark.

Scope: the curated feature panel in R2 (currently the repository's 200-series
research panel). This experiment deliberately does not relabel it as the full
30,490-series M5 population. All models share the same origins and forecast
information set. Predictions for days 2..H use prior predictions, never
realised future demand.
"""
from __future__ import annotations
import gc
import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor, LGBMClassifier
from catboost import CatBoostRegressor
from xgboost import XGBRegressor
import shap
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import HistGradientBoostingRegressor

from src.utils.config import ROOT, load_yaml

DATA = ROOT / "data/processed/forecast_features.parquet"
OUT = ROOT / "reports/data_science_completion"
SEED = 42
HORIZONS = (1, 7, 14, 28)
BASE_FEATURES = [
    "store_code", "item_code", "dept_code", "cat_code", "state_code",
    "day_of_week", "week_of_year", "month", "quarter", "day_of_month",
    "is_weekend", "event_flag", "snap_flag", "sell_price", "price_change_pct",
]
LAGS = (1, 7, 14, 28)
ROLLS = (7, 14, 28)
MODEL_FEATURES = BASE_FEATURES + [f"lag_{x}" for x in LAGS] + [
    f"rolling_mean_{x}" for x in ROLLS
] + [f"rolling_std_{x}" for x in ROLLS]

def wape(y, p):
    y, p = np.asarray(y, float), np.asarray(p, float)
    return float(np.abs(y-p).sum() / max(np.abs(y).sum(), 1e-9))

def bias(y, p):
    y, p = np.asarray(y, float), np.asarray(p, float)
    return float((p-y).sum() / max(np.abs(y).sum(), 1e-9))

def metric_row(model, horizon, y, p):
    return {
        "model": model, "horizon": int(horizon), "observations": int(len(y)),
        "MAE": float(mean_absolute_error(y, p)),
        "RMSE": float(np.sqrt(mean_squared_error(y, p))),
        "WAPE": wape(y, p), "bias": bias(y, p),
    }

def croston(history, alpha=0.1, sba=False):
    y = np.maximum(np.asarray(history, float), 0)
    nz = np.flatnonzero(y > 0)
    if len(nz) == 0:
        return 0.0
    size = y[nz[0]]
    interval = float(nz[0] + 1)
    last = int(nz[0])
    for t in nz[1:]:
        gap = int(t-last)
        size = alpha*y[t] + (1-alpha)*size
        interval = alpha*gap + (1-alpha)*interval
        last = int(t)
    value = size/max(interval, 1e-9)
    return value*(1-alpha/2) if sba else value

def tsb(history, alpha=0.1, beta=0.1):
    y = np.maximum(np.asarray(history, float), 0)
    if len(y) == 0:
        return 0.0
    p = float(y[0] > 0)
    z = float(y[0])
    for value in y[1:]:
        occurrence = float(value > 0)
        p += beta*(occurrence-p)
        if occurrence:
            z += alpha*(value-z)
    return max(0.0, p*z)

def adida(history, horizon, bucket=7):
    y = np.maximum(np.asarray(history, float), 0)
    n = len(y)//bucket
    if n < 2:
        return np.full(horizon, y.mean() if len(y) else 0.0)
    agg = y[-n*bucket:].reshape(n, bucket).sum(axis=1)
    level = float(np.mean(agg[-min(4, len(agg)):]))/bucket
    return np.full(horizon, max(0.0, level))

def make_features(history, static, date):
    row = dict(static)
    # Future events/SNAP are unknown at a fixed origin; do not carry past flags forward.
    row["event_flag"] = 0
    row["snap_flag"] = 0
    row.update({
        "day_of_week": date.dayofweek, "week_of_year": int(date.isocalendar().week),
        "month": date.month, "quarter": date.quarter, "day_of_month": date.day,
        "is_weekend": int(date.dayofweek >= 5),
        "lag_1": history[-1] if len(history)>=1 else 0.0,
        "lag_7": history[-7] if len(history)>=7 else 0.0,
        "lag_14": history[-14] if len(history)>=14 else 0.0,
        "lag_28": history[-28] if len(history)>=28 else 0.0,
    })
    for window in ROLLS:
        vals = np.asarray(history[-window:], float)
        row[f"rolling_mean_{window}"] = float(vals.mean()) if len(vals) else 0.0
        row[f"rolling_std_{window}"] = float(vals.std(ddof=1)) if len(vals)>1 else 0.0
    for col in BASE_FEATURES:
        row.setdefault(col, 0.0)
    return row

def fit_models(train):
    x = train[MODEL_FEATURES].replace([np.inf,-np.inf],np.nan).fillna(0)
    y = train["demand"].clip(lower=0)
    models = {
        "LightGBM_squared_error": LGBMRegressor(
            objective="regression", n_estimators=350, learning_rate=.035,
            num_leaves=31, min_child_samples=30, reg_lambda=3.0,
            subsample=.85, colsample_bytree=.85, random_state=SEED,
            n_jobs=2, verbosity=-1,
        ),
        "LightGBM_tweedie": LGBMRegressor(
            objective="tweedie", tweedie_variance_power=1.3,
            n_estimators=350, learning_rate=.035, num_leaves=31,
            min_child_samples=30, reg_lambda=3.0, random_state=SEED,
            n_jobs=2, verbosity=-1,
        ),
        "XGBoost": XGBRegressor(
            n_estimators=350, max_depth=7, learning_rate=.035,
            subsample=.85, colsample_bytree=.85, reg_lambda=3.0,
            objective="reg:squarederror", tree_method="hist",
            random_state=SEED, n_jobs=2,
        ),
        "CatBoost": CatBoostRegressor(
            iterations=350, depth=8, learning_rate=.035, loss_function="RMSE",
            verbose=False, random_seed=SEED, thread_count=2, l2_leaf_reg=5,
        ),
    }
    for alpha, label in ((0.50,"p50"),):
        models[f"LightGBM_quantile_{label}"] = LGBMRegressor(
            objective="quantile", alpha=alpha, n_estimators=300,
            learning_rate=.035, num_leaves=31, min_child_samples=30,
            reg_lambda=3.0, random_state=SEED, n_jobs=2, verbosity=-1,
        )
    fitted = {}
    for name, model in models.items():
        model.fit(x, y)
        fitted[name] = model
    # Two-stage hurdle model: occurrence probability x conditional positive size.
    occurrence = LGBMClassifier(
        n_estimators=250, learning_rate=.04, num_leaves=31,
        min_child_samples=30, random_state=SEED, n_jobs=2, verbosity=-1,
    )
    occurrence.fit(x, (y > 0).astype(int))
    positive = y > 0
    size = LGBMRegressor(
        objective="regression", n_estimators=250, learning_rate=.04,
        num_leaves=31, min_child_samples=20, random_state=SEED,
        n_jobs=2, verbosity=-1,
    )
    if positive.sum() >= 30:
        size.fit(x.loc[positive], y.loc[positive])
        fitted["Two_stage_occurrence_size"] = (occurrence, size)
    return fitted

def recursive_forecast(model, name, history, static, dates):
    h = list(map(float, history))
    rows = []
    for date in dates:
        row = make_features(h, static, date)
        x = pd.DataFrame([row])[MODEL_FEATURES].replace([np.inf,-np.inf],np.nan).fillna(0)
        if name == "Two_stage_occurrence_size":
            occurrence, size = model
            pred = float(occurrence.predict_proba(x)[0,1] * max(0.0,size.predict(x)[0]))
        else:
            pred = float(model.predict(x)[0])
        pred = max(0.0, pred)
        rows.append(pred)
        h.append(pred)
    return np.asarray(rows)

def main():
    if not DATA.is_file():
        raise FileNotFoundError("Missing R2 feature panel. Run download_forecast_features_from_r2 first.")
    OUT.mkdir(parents=True, exist_ok=True)
    frame = pd.read_parquet(DATA)
    required = {"id","date","demand",*BASE_FEATURES}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Feature panel missing columns: {sorted(missing)}")
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame.sort_values(["id","date"]).reset_index(drop=True)
    # Require a common, complete date index for fair fixed-origin forecasts.
    dates = pd.DatetimeIndex(sorted(frame.date.unique()))
    if len(dates) < 500:
        raise ValueError(f"Insufficient history for fixed-origin evaluation: {len(dates)} dates.")
    cfg = load_yaml("model_config.yaml")
    h = int(cfg.get("test_days",28))
    n_origins = int(cfg.get("fixed_origin_count",4))
    first = len(dates)-n_origins*h
    if first < 365:
        raise ValueError("Insufficient history for requested fixed-origin folds.")
    origins = [first+i*h for i in range(n_origins)]
    all_rows, pred_rows = [], []
    for fold, origin_idx in enumerate(origins,1):
        origin = dates[origin_idx]
        train = frame[frame.date < origin].copy()
        test_dates = dates[origin_idx:origin_idx+h]
        test = frame[frame.date.isin(test_dates)].copy()
        models = fit_models(train)
        if fold == n_origins:
            explain_sample = train.sample(n=min(1500, len(train)), random_state=SEED)
            explainer = shap.TreeExplainer(models["LightGBM_squared_error"])
            shap_values = explainer.shap_values(
                explain_sample[MODEL_FEATURES].replace([np.inf,-np.inf],np.nan).fillna(0)
            )
            pd.DataFrame({
                "feature": MODEL_FEATURES,
                "mean_abs_shap": np.abs(np.asarray(shap_values)).mean(axis=0),
            }).sort_values("mean_abs_shap", ascending=False).to_csv(
                OUT/"shap_global_feature_importance.csv",index=False)
            del explainer, shap_values, explain_sample
        per_model = {name: [] for name in models}
        baseline_preds = {name: [] for name in ("Naive","Seasonal_naive","Moving_average_7","Croston_SBA","TSB","ADIDA")}
        actuals = []
        series_records = []
        for sid, group in train.groupby("id", sort=False, observed=True):
            hist_frame = group.sort_values("date")
            hist = hist_frame.demand.to_numpy(float)
            static = {c: hist_frame[c].iloc[-1] for c in BASE_FEATURES if c in hist_frame}
            future = test[test.id.eq(sid)].sort_values("date")
            if len(future) != h:
                continue
            y = future.demand.to_numpy(float)
            actuals.extend(y.tolist())
            hist_tail = np.asarray(hist[-365:], float)
            positive_hist = hist_tail[hist_tail > 0]
            hist_mean = float(np.mean(hist_tail)) if len(hist_tail) else 0.0
            hist_std = float(np.std(hist_tail, ddof=1)) if len(hist_tail) > 1 else 0.0
            hist_adi = float(len(hist_tail) / len(positive_hist)) if len(positive_hist) else float(len(hist_tail) + 1)
            positive_mean = float(positive_hist.mean()) if len(positive_hist) else 0.0
            hist_cv2 = float((positive_hist.std(ddof=1) / positive_mean) ** 2) if len(positive_hist) > 1 and positive_mean > 0 else 0.0
            one_series = {
                "id": str(sid), "actual": y.tolist(),
                "history_mean": hist_mean, "history_std": hist_std,
                "history_zero_fraction": float(np.mean(hist_tail == 0)) if len(hist_tail) else 1.0,
                "history_adi": hist_adi, "history_cv2": hist_cv2,
                "predictions": {}
            }
            for name, model in models.items():
                values = recursive_forecast(model,name,hist,static,test_dates)
                per_model[name].extend(values.tolist())
                one_series["predictions"][name] = values.tolist()
            baseline_values = {
                "Naive": np.full(h, hist[-1]),
                "Seasonal_naive": np.asarray([hist[-7+(i%7)] for i in range(h)]),
                "Moving_average_7": np.full(h, float(np.mean(hist[-7:]))),
                "Croston_SBA": np.full(h, croston(hist,sba=True)),
                "TSB": np.full(h, tsb(hist)),
                "ADIDA": adida(hist,h),
            }
            for name, values in baseline_values.items():
                baseline_preds[name].extend(values.tolist())
                one_series["predictions"][name] = values.tolist()
            series_records.append(one_series)
        y_all = np.asarray(actuals,float)
        if len(y_all)==0:
            raise RuntimeError(f"No complete series in fold {fold}.")
        for name, values in {**per_model,**baseline_preds}.items():
            p = np.asarray(values,float)
            if len(p)!=len(y_all):
                raise RuntimeError(f"Prediction alignment failed for {name}: {len(p)} != {len(y_all)}")
            for horizon in HORIZONS:
                if horizon>h: continue
                # Evaluate cumulative horizons as a planning quantity, and day-wise
                # forecasts through the requested horizon endpoint.
                chunks_y=y_all.reshape(-1,h)[:,:horizon].sum(axis=1)
                chunks_p=p.reshape(-1,h)[:,:horizon].sum(axis=1)
                all_rows.append({"fold":fold,"origin":str(origin.date()),**metric_row(name,horizon,chunks_y,chunks_p)})
        # Keep fold-level prediction distribution for interval and segment work.
        pred_rows.append({"fold":fold,"origin":str(origin.date()),"series":series_records})
        print(f"Fixed-origin fold {fold}/{n_origins}: origin={origin.date()} train_rows={len(train):,} scored={len(y_all):,}")
        del models, train, test
        gc.collect()
    metrics = pd.DataFrame(all_rows)
    (OUT/"fixed_origin_predictions.json").write_text(json.dumps(pred_rows, separators=(",",":")))
    metrics.to_csv(OUT/"fixed_origin_metrics_by_fold.csv",index=False)
    summary = metrics.groupby(["model","horizon"],as_index=False).agg(
        MAE=("MAE","mean"),RMSE=("RMSE","mean"),WAPE=("WAPE","mean"),
        bias=("bias","mean"),folds=("fold","nunique"),
    )
    summary.to_csv(OUT/"fixed_origin_model_comparison.csv",index=False)
    (OUT/"fixed_origin_metadata.json").write_text(json.dumps({
        "scope":"R2 curated forecasting feature panel; not the full M5 population unless source metadata confirms it",
        "series":int(frame.id.nunique()),"rows":int(len(frame)),"dates":int(len(dates)),
        "horizon_days":h,"origins":n_origins,"forecast_mode":"fixed-origin recursive; future actual demand is never fed back",
        "features":MODEL_FEATURES,"models":sorted(metrics.model.unique().tolist()),
        "limitations":["Only series with a complete H-day test block are scored.",
                       "The panel may be selected and is not asserted to represent all M5 series.",
                       "Future price, event and promotion covariates are not projected."],
    },indent=2))
    # Residual diagnostics: autocorrelation is calculated within each SKU series,
    # never across concatenated series boundaries.
    latest = pred_rows[-1]
    residual_rows = []
    segment_rows = []
    for model_name in sorted(latest["series"][0]["predictions"]):
        residual_series = [np.asarray(s["actual"],float)-np.asarray(s["predictions"][model_name],float)
                           for s in latest["series"]]
        residual = np.concatenate(residual_series)
        acf = [pd.Series(x).autocorr(lag=1) for x in residual_series if len(x)>2]
        residual_rows.append({"model":model_name,"mean_residual":float(residual.mean()),
            "residual_std":float(residual.std()),
            "mean_within_series_lag1_autocorrelation":float(np.nanmean(acf)) if acf else np.nan,
            "underforecast_fraction":float((residual>0).mean()),
            "overforecast_fraction":float((residual<0).mean())})
        per_series=[]
        for s in latest["series"]:
            a=np.asarray(s["actual"],float); p=np.asarray(s["predictions"][model_name],float)
            per_series.append({
                "actual_total":float(a.sum()), "forecast_total":float(p.sum()),
                "absolute_error":float(np.abs(a-p).sum()),
                "history_zero_fraction":float(s.get("history_zero_fraction", 0.0)),
                "history_adi":float(s.get("history_adi", np.inf)),
                "history_cv2":float(s.get("history_cv2", np.inf)),
            })
        seg=pd.DataFrame(per_series)
        def pattern(r):
            adi, cv2 = r.history_adi, r.history_cv2
            if not np.isfinite(adi) or not np.isfinite(cv2): return "all_zero_history"
            if adi <= 1.32 and cv2 <= 0.49: return "smooth"
            if adi > 1.32 and cv2 <= 0.49: return "intermittent"
            if adi <= 1.32 and cv2 > 0.49: return "erratic"
            return "lumpy"
        seg["demand_segment"] = seg.apply(pattern, axis=1)
        for label,g in seg.groupby("demand_segment",observed=True):
            segment_rows.append({"model":model_name,"demand_segment":str(label),
                "series_count":int(len(g)),
                "WAPE":float(g.absolute_error.sum()/max(g.actual_total.sum(),1e-9)),
                "aggregate_bias":float((g.forecast_total-g.actual_total).sum()/max(g.actual_total.sum(),1e-9))})
    pd.DataFrame(residual_rows).to_csv(OUT/"residual_diagnostics.csv",index=False)
    pd.DataFrame(segment_rows).to_csv(OUT/"latest_origin_segment_metrics.csv",index=False)
    # Paired bootstrap over SKU/store series; each series is one resampling unit.
    comparison_rows=[]
    point_names=[m for m in sorted(latest["series"][0]["predictions"])
                 if "quantile_p10" not in m and "quantile_p90" not in m]
    for candidate in point_names:
        for reference in ("Moving_average_7","Seasonal_naive"):
            deltas=[]
            for item in latest["series"]:
                a=np.asarray(item["actual"],float)
                cp=np.asarray(item["predictions"][candidate],float)
                rp=np.asarray(item["predictions"][reference],float)
                denom=max(float(np.abs(a).sum()),1e-9)
                deltas.append(float(np.abs(a-cp).sum()/denom-np.abs(a-rp).sum()/denom))
            delta=np.asarray(deltas,float)
            rng=np.random.default_rng(SEED)
            draws=rng.integers(0,len(delta),size=(2000,len(delta)))
            boot=delta[draws].mean(axis=1)*100
            observed=float(delta.mean()*100)
            low,high=np.quantile(boot,[.025,.975])
            pvalue=min(1.0,2*min((1+np.count_nonzero(boot<=0))/2001,
                                  (1+np.count_nonzero(boot>=0))/2001))
            comparison_rows.append({"candidate":candidate,"reference":reference,
                "series_count":len(delta),"mean_per_series_wape_delta_pp":observed,
                "ci_95_low_pp":float(low),"ci_95_high_pp":float(high),
                "bootstrap_sign_p_two_sided":float(pvalue),
                "interpretation":"negative delta favours candidate"})
    pd.DataFrame(comparison_rows).to_csv(OUT/"paired_series_bootstrap.csv",index=False)
    print(summary.sort_values(["horizon","WAPE"]).to_string(index=False))

if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=UserWarning)
    main()
