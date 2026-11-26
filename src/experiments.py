"""Tajribalar: fold feature'larini keshlab, model variantlarini tez solishtirish. python -m src.experiments"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from src import backtest as B, data as D, features as F, train as T
from src.db import load_config
from src.evaluate import metrics

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "outputs" / "cache"


def fold_frames(cfg=None):
    cfg = cfg or load_config()
    p = CACHE / "fold_frames.pkl"
    if p.exists():
        return pickle.loads(p.read_bytes())
    out = {}
    for _, f in B.folds(cfg).iterrows():
        weeks = D.horizon_weeks(f.cutoff, cfg["data"]["gap_weeks"], cfg["data"]["horizon_weeks"])
        l1 = D.active_l1(f.cutoff, 28)
        tr, te = T._frames(f.cutoff, weeks, l1)
        truth = D.weekly_truth(weeks)
        out[f["name"]] = dict(cutoff=f.cutoff, main=f["main"], tr=tr, te=te.merge(truth, on=["week_start", "l1_id"]))
        print("frame", f["name"], tr.shape, file=sys.stderr)
    CACHE.mkdir(parents=True, exist_ok=True)
    p.write_bytes(pickle.dumps(out))
    return out


def evaluate_variant(frames, predict_fn, name):
    rows, cells = [], []
    for fn, fr in frames.items():
        te = fr["te"]
        pg, po = predict_fn(fr["tr"], te, fr)
        df = te[["week_start", "l1_id", "gmv", "orders"]].assign(gmv_pred=pg, orders_pred=po)
        m = metrics(df); m.update(fold=fn, main=fr["main"])
        rows.append(m); cells.append(df.assign(fold=fn))
    r = pd.DataFrame(rows)
    summ = dict(model=name, roll=r.score.mean(), summer=r.set_index("fold").score.get("fold_2025_summer", np.nan),
                recent=r.set_index("fold").score.get("fold_2026_recent", np.nan), med=r.score.median(), worst=r.score.max(),
                wg=r.wape_gmv.mean(), wo=r.wape_orders.mean(), bias_g=r.bias_gmv.mean(), bias_o=r.bias_orders.mean())
    return summ, r, pd.concat(cells)


def lgb_variant(feats, params=None, seeds=(7, 11, 23), aov=False):
    params = params or T.LGB_PARAMS
    def fn(tr, te, fr):
        f = [c for c in feats if c in tr.columns]
        if aov:
            tr2 = tr.assign(t_aov=tr.t_gmv - tr.t_orders)
            po, _ = T._fit_predict(tr2, te, "t_orders", "lvl_o", f, params, seeds)
            pa, _ = T._fit_predict(tr2, te, "t_aov", "lvl_g", f, params, seeds)
            o = te.lvl_o * np.exp(po)
            return o * te.lvl_g / te.lvl_o * np.exp(pa), o
        pg, _ = T._fit_predict(tr, te, "t_gmv", "lvl_g", f, params, seeds)
        po, _ = T._fit_predict(tr, te, "t_orders", "lvl_o", f, params, seeds)
        return te.lvl_g * np.exp(pg), te.lvl_o * np.exp(po)
    return fn


def level_only(tr, te, fr):
    return te.lvl_g.values, te.lvl_o.values


def lgb_base_variant(feats, base="cln", params=None, seeds=(7, 11, 23), aov=False):
    """Target = log(y / base), base = cln (kampaniyasiz daraja) | med8 | lvl; NaN bo'lsa lvl."""
    params = params or T.LGB_PARAMS
    def fn(tr, te, fr):
        f = [c for c in feats if c in tr.columns]
        def b(df):
            if base == "lvl":
                return df.lvl_g.values, df.lvl_o.values
            return df[f"{base}_g"].fillna(df.lvl_g).values, df[f"{base}_o"].fillna(df.lvl_o).values
        bg, bo = b(tr); tg, to = b(te)
        tr2 = tr.assign(tb_g=np.log(tr.y_gmv / bg), tb_o=np.log(tr.y_orders / bo), wg=bg, wo=bo,
                        tb_a=np.log(tr.y_gmv / bg) - np.log(tr.y_orders / bo))
        po, _ = T._fit_predict(tr2, te, "tb_o", "wo", f, params, seeds)
        o = to * np.exp(po)
        if aov:
            pa, _ = T._fit_predict(tr2, te, "tb_a", "wg", f, params, seeds)
            return o * (tg / to) * np.exp(pa), o
        pg, _ = T._fit_predict(tr2, te, "tb_g", "wg", f, params, seeds)
        return tg * np.exp(pg), o
    return fn
