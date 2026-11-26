"""Lokal backtest metrikalari (TZ): score, wape, bias, mape, total weekly wape, p10/p90 coverage."""
from __future__ import annotations

import numpy as np
import pandas as pd

W_GMV, W_ORD = 0.6, 0.4


def wape(y, yhat) -> float:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    return float(np.abs(y - yhat).sum() / y.sum())


def bias(y, yhat) -> float:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    return float((yhat - y).sum() / y.sum())


def mape(y, yhat) -> float:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    m = y > 0
    return float(np.mean(np.abs(y[m] - yhat[m]) / y[m]))


def score(df: pd.DataFrame) -> float:
    return W_GMV * wape(df.gmv, df.gmv_pred) + W_ORD * wape(df.orders, df.orders_pred)


def metrics(df: pd.DataFrame) -> dict:
    """df: week_start, l1_id, gmv, orders, gmv_pred, orders_pred [, gmv_p10, gmv_p90]"""
    tot = df.groupby("week_start")[["gmv", "gmv_pred"]].sum()
    out = {
        "n": len(df),
        "score": score(df),
        "wape_gmv": wape(df.gmv, df.gmv_pred),
        "wape_orders": wape(df.orders, df.orders_pred),
        "bias_gmv": bias(df.gmv, df.gmv_pred),
        "bias_orders": bias(df.orders, df.orders_pred),
        "mape_gmv": mape(df.gmv, df.gmv_pred),
        "wape_gmv_total_weekly": wape(tot.gmv, tot.gmv_pred),
    }
    if {"gmv_p10", "gmv_p90"} <= set(df.columns):
        out["cov_p10_p90"] = float(((df.gmv >= df.gmv_p10) & (df.gmv <= df.gmv_p90)).mean())
        out["below_p10"] = float((df.gmv < df.gmv_p10).mean())
        out["above_p90"] = float((df.gmv > df.gmv_p90).mean())
    return out


def error_table(df: pd.DataFrame) -> pd.DataFrame:
    """kategoriya × hafta bo'yicha nisbiy xato (ŷ/y − 1)."""
    e = df.assign(err=df.gmv_pred / df.gmv - 1)
    return e.pivot(index="l1_id", columns="week_start", values="err")
