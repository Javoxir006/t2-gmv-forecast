"""Vaqt bo'yicha backtest. Har fold: kesim (dushanba) -> o'sha paytda ma'lum ma'lumot -> 8 hafta prognoz -> yakuniy haqiqat.

Model interfeysi: model_fn(cutoff: Timestamp, weeks: DatetimeIndex, l1_ids: list[int]) -> DataFrame
  ustunlar: week_start, l1_id, gmv_pred, orders_pred [, gmv_p10, gmv_p90]
Model faqat src.data.daily_asof(cutoff) va announced_at <= cutoff kampaniyalardan foydalanishi shart.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Callable

import pandas as pd

from src import data as D
from src.db import load_config
from src.evaluate import error_table, metrics

ROOT = Path(__file__).resolve().parents[1]


def folds(cfg: dict | None = None) -> pd.DataFrame:
    cfg = cfg or load_config()
    b = cfg["backtest"]
    rows = [{"name": f["name"], "cutoff": pd.Timestamp(f["cutoff"]), "main": True} for f in b["main_folds"]]
    r = b["rolling"]
    c = pd.Timestamp(r["last_cutoff"])
    while c >= pd.Timestamp(r["first_cutoff"]):
        if c not in {x["cutoff"] for x in rows}:
            rows.append({"name": f"roll_{c.date()}", "cutoff": c, "main": False})
        c -= pd.Timedelta(weeks=r["every_weeks"])
    return pd.DataFrame(rows).sort_values("cutoff").reset_index(drop=True)


def run_fold(model_fn: Callable, cutoff: pd.Timestamp, cfg: dict) -> pd.DataFrame:
    weeks = D.horizon_weeks(cutoff, cfg["data"]["gap_weeks"], cfg["data"]["horizon_weeks"])
    l1_ids = D.active_l1(cutoff, min_days=28)
    pred = model_fn(cutoff, weeks, l1_ids)
    truth = D.weekly_truth(weeks)
    keys = pd.MultiIndex.from_product([weeks, l1_ids], names=["week_start", "l1_id"]).to_frame(index=False)
    df = keys.merge(truth, on=["week_start", "l1_id"], how="left").merge(pred, on=["week_start", "l1_id"], how="left")
    assert df[["gmv", "orders"]].notna().all().all(), "haqiqat yetishmaydi"
    assert df[["gmv_pred", "orders_pred"]].notna().all().all(), "prognoz yetishmaydi (coverage < 1)"
    return df


def run_backtest(model_fn: Callable, name: str, cfg: dict | None = None, verbose: bool = True):
    cfg = cfg or load_config()
    fl = folds(cfg)
    rows, cells = [], []
    for _, f in fl.iterrows():
        t = time.time()
        df = run_fold(model_fn, f.cutoff, cfg)
        m = metrics(df)
        m.update(fold=f["name"], cutoff=f.cutoff.date(), main=f["main"], secs=round(time.time() - t, 1))
        rows.append(m)
        cells.append(df.assign(fold=f["name"]))
    res = pd.DataFrame(rows)
    cells = pd.concat(cells, ignore_index=True)
    summ = {
        "model": name,
        "main_score": res[res.main].score.mean(),
        "roll_score": res.score.mean(),
        "roll_score_median": res.score.median(),
        "main_wape_gmv": res[res.main].wape_gmv.mean(),
        "main_wape_orders": res[res.main].wape_orders.mean(),
    }
    if "cov_p10_p90" in res:
        summ["roll_cov"] = res.cov_p10_p90.mean()
    if verbose:
        cols = [c for c in ["fold", "cutoff", "main", "score", "wape_gmv", "wape_orders", "bias_gmv", "bias_orders",
                            "mape_gmv", "wape_gmv_total_weekly", "cov_p10_p90"] if c in res]
        print(res[cols].round(4).to_string(index=False))
        print(json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in summ.items()}))
    out = ROOT / "outputs" / "backtest"
    out.mkdir(parents=True, exist_ok=True)
    res.to_csv(out / f"{name}_folds.csv", index=False)
    cells.to_csv(out / f"{name}_cells.csv", index=False)
    return res, cells, summ


# ---------------------------------------------------------------- baseline
def baseline_last4w(cutoff, weeks, l1_ids):
    """TZ baseline: kesimgacha oxirgi 4 to'liq hafta o'rtachasi (kesim paytidagi bilim bilan)."""
    end = D.last_full_week_end(cutoff)
    d = D.daily_asof(cutoff)
    d = d[(d.local_date > end - pd.Timedelta(days=28)) & (d.local_date <= end) & d.l1_id.isin(l1_ids)]
    b = d.groupby("l1_id")[["gmv", "orders"]].sum() / 4
    rows = [(w, l1, b.gmv[l1], b.orders[l1]) for w in weeks for l1 in l1_ids]
    return pd.DataFrame(rows, columns=["week_start", "l1_id", "gmv_pred", "orders_pred"])


MODELS = {"baseline_last4w": baseline_last4w}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="baseline_last4w")
    a = ap.parse_args()
    if a.model not in MODELS:
        from src import train  # noqa: F401  (modellarni ro'yxatga qo'shadi)
        MODELS.update(train.MODELS)
    run_backtest(MODELS[a.model], a.model)
