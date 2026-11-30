"""Bitta buyruq: vitrina yangilash -> o'qitish -> 88/96 qator prognoz -> validatsiya -> ml ga yozish.

  python -m src.predict --run-name ens_v1 --dry-run     # bazaga yozmaydi, outputs/forecast_<nom>.csv
  python -m src.predict --run-name ens_v1               # ml.model_runs + ml.category_week_forecast
  python -m src.predict --run-name ens_v1 --score       # + eval.score_run (kuniga 10 marta!)
"""
from __future__ import annotations

import argparse
import json
import logging
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

from src import data as D
from src import features as F
from src import intervals as I
from src import submit as S
from src import train as T
from src.db import ROOT, load_config

log = logging.getLogger("predict")
LOGS = ROOT / "logs"
OUT = ROOT / "outputs"


def backtest_cells(model: str, refresh: bool = False) -> pd.DataFrame:
    p = OUT / "backtest" / f"{model}_cells.csv"
    if refresh or not p.exists():
        from src.backtest import run_backtest
        run_backtest(T.MODELS[model], model, verbose=False)
    c = pd.read_csv(p, parse_dates=["week_start"])
    from src.backtest import folds
    c["cutoff"] = c.fold.map(folds().set_index("name").cutoff)
    return c


def forecast(cutoff=None, refresh_backtest=False) -> tuple[pd.DataFrame, dict]:
    cfg = load_config()
    rnd = D.current_round()
    cutoff = pd.Timestamp(cutoff) if cutoff else rnd["as_of"]
    keys = D.load_test_keys()
    weeks = pd.DatetimeIndex(sorted(keys.week_start.unique()))
    l1_ids = sorted(keys.l1_id.unique().tolist())
    pred = T.ensemble(cutoff, weeks, l1_ids)
    cells = backtest_cells("ensemble", refresh_backtest)
    im = I.fit(cells[cells.cutoff + pd.Timedelta(days=63) <= cutoff], target=cfg["model"]["interval_target_in_sample"])
    pred = I.apply(pred, im)
    info = dict(round=rnd, cutoff=cutoff, keys=keys, interval_scale=im["scale"],
                backtest=json.loads(pd.read_csv(OUT / "backtest" / "ensemble_folds.csv")[
                    ["fold", "score", "wape_gmv", "wape_orders"]].to_json(orient="records")))
    return pred, info


def compare_last_year(pred: pd.DataFrame, cutoff) -> pd.DataFrame:
    d = D.daily_asof(cutoff)
    w = D.weekly(d)
    w = w[w.n_days == 7]
    ly = pred[["week_start", "l1_id"]].assign(ly_week=pred.week_start - pd.Timedelta(weeks=52))
    ly = ly.merge(w.rename(columns={"week_start": "ly_week", "gmv": "gmv_ly", "orders": "orders_ly"}),
                  on=["ly_week", "l1_id"], how="left")
    t = pred.merge(ly[["week_start", "l1_id", "gmv_ly", "orders_ly"]], on=["week_start", "l1_id"])
    tot = t.groupby("week_start")[["gmv_pred", "gmv_ly", "orders_pred", "orders_ly"]].sum()
    tot["yoy_gmv"] = tot.gmv_pred / tot.gmv_ly - 1
    tot["yoy_orders"] = tot.orders_pred / tot.orders_ly - 1
    return tot


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-name", required=True)
    ap.add_argument("--dry-run", action="store_true", help="bazaga yozmasdan CSV chiqarish")
    ap.add_argument("--score", action="store_true", help="eval.score_run chaqirish (kuniga 10 marta!)")
    ap.add_argument("--skip-marts", action="store_true", help="sandbox vitrinalarni qayta qurmaslik")
    ap.add_argument("--refresh-backtest", action="store_true", help="interval uchun backtestni qayta hisoblash")
    ap.add_argument("--offline", action="store_true",
                    help="server o'rniga T2_server_data/*.csv.gz eksportidan (bazaga yozmaydi, --dry-run majburiy)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config()
    t0 = time.time()

    if a.offline:
        import os
        from src import offline
        os.environ["T2_OFFLINE"] = "1"
        if a.score or not a.dry_run:
            log.info("offline: bazaga yozish va score_run mumkin emas -> --dry-run rejimi")
        a.dry_run, a.score = True, False
        if not a.skip_marts:
            offline.build_marts()
        D.load_daily_raw.cache_clear(); D.load_cancel.cache_clear()
    elif not a.skip_marts:
        from src.build_marts import build
        build()
        D.load_daily_raw.cache_clear(); D.load_cancel.cache_clear()

    pred, info = forecast(refresh_backtest=a.refresh_backtest)
    rnd = info["round"]
    S.validate(pred, info["keys"], rnd["n_keys"])
    log.info("validatsiya OK: %d qator, round %s, as_of %s", len(pred), rnd["round_id"], rnd["as_of"].date())

    OUT.mkdir(exist_ok=True)
    csv = OUT / f"forecast_{a.run_name}.csv"
    pred.sort_values(["l1_id", "week_start"]).to_csv(csv, index=False)
    ly = compare_last_year(pred, info["cutoff"])
    log.info("haftalik jami vs o'tgan yil:\n%s", ly.assign(gmv_pred=ly.gmv_pred / 1e9, gmv_ly=ly.gmv_ly / 1e9).round(3).to_string())

    run_id, score = None, None
    params = dict(run_name=a.run_name, ensemble=cfg["model"]["ensemble"], base=cfg["model"]["base"],
                  lgb=cfg["model"]["lgb"], seeds=cfg["model"]["seeds"], interval_scale=info["interval_scale"],
                  cutoff=str(info["cutoff"].date()))
    if not a.dry_run:
        run_id = S.write_run(pred, team=cfg["team_name"], model_name=cfg["model"]["name"],
                             model_version=cfg["model"]["version"] + "_" + a.run_name, params=params,
                             feature_list=F.FEATURES, train_from=cfg["data"]["history_start"],
                             train_to=info["cutoff"], round_id=rnd["round_id"])
        log.info("yozildi: run_id=%s", run_id)
        if a.score:
            score = S.score_run(run_id)
            log.info("score_run:\n%s", score.to_string(index=False))
    else:
        log.info("dry-run: bazaga yozilmadi, %s", csv)

    bt = pd.DataFrame(info["backtest"])
    rec = dict(time=datetime.now().isoformat(timespec="seconds"), run_name=a.run_name, run_id=run_id,
               dry_run=a.dry_run, round_id=rnd["round_id"], as_of=str(rnd["as_of"].date()), git_commit=S.git_commit(),
               params=params, secs=round(time.time() - t0, 1),
               backtest=dict(roll_score=bt.score.mean(), summer=bt.set_index("fold").score.get("fold_2025_summer"),
                             recent=bt.set_index("fold").score.get("fold_2026_recent")),
               forecast_total_gmv=float(pred.gmv_pred.sum()), forecast_total_orders=float(pred.orders_pred.sum()),
               yoy_gmv_total=float(ly.gmv_pred.sum() / ly.gmv_ly.sum() - 1),
               yoy_orders_total=float(ly.orders_pred.sum() / ly.orders_ly.sum() - 1),
               score=None if score is None else json.loads(score.to_json(orient="records", default_handler=str)))
    LOGS.mkdir(exist_ok=True)
    with open(LOGS / "runs.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    print(json.dumps({k: rec[k] for k in ["run_name", "run_id", "round_id", "as_of", "forecast_total_gmv",
                                           "yoy_gmv_total", "yoy_orders_total", "backtest"]}, default=str, indent=1))


if __name__ == "__main__":
    main()
