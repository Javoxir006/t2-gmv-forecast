"""Modellar. Har biri backtest interfeysi: fn(cutoff, weeks, l1_ids) -> DataFrame(week_start, l1_id, gmv_pred, orders_pred).

(a) ets_damped    — kategoriya bo'yicha Holt damped trend (log, kampaniya haftalari tozalangan), statsmodels
(b) lgbm_cln      — global LightGBM, direct multi-horizon, target log(y / kampaniyasiz daraja), L1 loss,
                    daraja bilan og'irlangan (WAPE ga mos)
    lgbm_cln_aov  — orders modeli + AOV modeli (GMV = orders × AOV)
    lgbm_direct   — target log(y / oxirgi 4 hafta o'rtachasi) (dastlabki variant, taqqoslash uchun)
(c) ensemble      — log-fazoda og'irlangan o'rtacha (config.yaml: model.ensemble)
Prophet o'rnatilmagan/ishlatilmagan: ~1.9 yillik tarix va kuchli kampaniya pik'larida ETS bilan bir xil vazifani bajaradi.
"""
from __future__ import annotations

import warnings

import lightgbm as lgb
import numpy as np
import pandas as pd

from src import data as D
from src import features as F
from src.db import load_config

warnings.filterwarnings("ignore", category=UserWarning)

_CFG = load_config()["model"]
LGB_PARAMS = {**_CFG["lgb"], "verbose": -1, "random_state": 7}
SEEDS = tuple(_CFG["seeds"])

_CACHE: dict = {}


def _frames(cutoff, weeks, l1_ids):
    key = (pd.Timestamp(cutoff), tuple(weeks), tuple(l1_ids))
    if key not in _CACHE:
        daily = D.daily_asof(cutoff)
        wk = D.weekly(daily)
        wk = wk[wk.n_days == 7].drop(columns="n_days")
        camp = F.campaign_days_table()
        tr = F.train_frame(cutoff, l1_ids, daily=daily, wk=wk, camp=camp)
        te = F.predict_frame(cutoff, weeks, l1_ids, daily=daily, wk=wk, camp=camp)
        _CACHE.clear()
        _CACHE[key] = (tr, te)
    return _CACHE[key]


def _fit_predict(tr, te, target, weight_col, feats, params, seeds=SEEDS):
    preds = []
    m = None
    for s in seeds:
        m = lgb.LGBMRegressor(**{**params, "random_state": s})
        m.fit(tr[feats], tr[target], sample_weight=tr[weight_col], categorical_feature=["l1_id"])
        preds.append(m.predict(te[feats]))
    return np.mean(preds, axis=0), m


def _base(df, base):
    if base == "lvl":
        return df.lvl_g.values, df.lvl_o.values
    return df[f"{base}_g"].fillna(df.lvl_g).values, df[f"{base}_o"].fillna(df.lvl_o).values


def _lgbm(cutoff, weeks, l1_ids, base="cln", aov=False, feats=None, params=None, return_models=False):
    feats = feats or F.FEATURES
    params = params or LGB_PARAMS
    tr, te = _frames(cutoff, weeks, l1_ids)
    bg, bo = _base(tr, base)
    tg, to = _base(te, base)
    tr = tr.assign(tb_g=np.log(tr.y_gmv / bg), tb_o=np.log(tr.y_orders / bo), wg=bg, wo=bo)
    tr = tr.assign(tb_a=tr.tb_g - tr.tb_o)
    po, mo = _fit_predict(tr, te, "tb_o", "wo", feats, params)
    orders = to * np.exp(po)
    if aov:
        pa, mg = _fit_predict(tr, te, "tb_a", "wg", feats, params)
        gmv = orders * (tg / to) * np.exp(pa)
    else:
        pg, mg = _fit_predict(tr, te, "tb_g", "wg", feats, params)
        gmv = tg * np.exp(pg)
    out = pd.DataFrame({"week_start": te.week_start.values, "l1_id": te.l1_id.values,
                        "gmv_pred": gmv, "orders_pred": orders})
    return (out, {"gmv": mg, "orders": mo, "feats": feats}) if return_models else out


def lgbm_cln(cutoff, weeks, l1_ids):
    return _lgbm(cutoff, weeks, l1_ids, base="cln")


def lgbm_cln_aov(cutoff, weeks, l1_ids):
    return _lgbm(cutoff, weeks, l1_ids, base="cln", aov=True)


def lgbm_direct(cutoff, weeks, l1_ids):
    return _lgbm(cutoff, weeks, l1_ids, base="lvl")


def ets_damped(cutoff, weeks, l1_ids, hist_weeks=40):
    """Kampaniya haftalari (intensivligi yuqori) interpolyatsiya bilan tozalanadi, log-ETS damped trend."""
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    cutoff = pd.Timestamp(cutoff)
    daily = D.daily_asof(cutoff)
    wk = D.weekly(daily)
    wk = wk[wk.n_days == 7]
    camp = F.weekly_campaign(F.campaign_days_table().query("date <= @cutoff")).set_index(["week_start", "l1_id"])
    steps = int((weeks[-1] - (wk.week_start.max())).days / 7)
    out = []
    for l1 in l1_ids:
        s = wk[wk.l1_id == l1].set_index("week_start").sort_index().iloc[-hist_weeks:]
        res = {}
        for col in ["gmv", "orders"]:
            y = s[col].astype(float).copy()
            cd = pd.Series([camp.c_dd.get((w, l1), 0.0) for w in y.index], index=y.index)
            y[(cd > 0.5) | (y <= 0)] = np.nan
            y = np.log(y.interpolate(limit_direction="both")).asfreq("7D")
            y = y.interpolate(limit_direction="both")
            fallback = np.full(steps, y.iloc[-4:].mean())
            fc = fallback
            if len(y) >= 16:
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        fit = ExponentialSmoothing(y.values, trend="add", damped_trend=True,
                                                   initialization_method="estimated").fit(optimized=True)
                        fc = np.asarray(fit.forecast(steps))
                except Exception:
                    fc = fallback
            if not np.isfinite(fc).all():
                fc = fallback
            res[col] = np.exp(np.asarray(fc))[-len(weeks):]
        for i, w in enumerate(weeks):
            out.append((w, l1, res["gmv"][i], res["orders"][i]))
    return pd.DataFrame(out, columns=["week_start", "l1_id", "gmv_pred", "orders_pred"])


def ensemble(cutoff, weeks, l1_ids, members=None):
    members = members or _CFG["ensemble"]
    acc = None
    for name, w in members.items():
        p = MODELS[name](cutoff, weeks, l1_ids).set_index(["week_start", "l1_id"]).sort_index()
        lp = np.log(p[["gmv_pred", "orders_pred"]]) * w
        acc = lp if acc is None else acc + lp
    return np.exp(acc / sum(members.values())).reset_index()


MODELS = {"lgbm_cln": lgbm_cln, "lgbm_cln_aov": lgbm_cln_aov, "lgbm_direct": lgbm_direct,
          "ets_damped": ets_damped, "ensemble": ensemble}
