"""p10/p90: backtest qoldiqlari asosida, kategoriya bo'yicha log-xato kvantillari + global kalibrlash.

r = log(y / ŷ). Har L1 uchun q10/q90 (kam kuzatuvda globalga qisqartiriladi), keyin interval kengligi
`scale` bilan ko'paytiriladi — scale shu tarix ichida coverage ≈ target bo'ladigan qilib tanlanadi.
Faqat baholanayotgan fold'dan OLDINGI (gorizonti kesimgacha tugagan) fold'lar qoldiqlari ishlatiladi.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# tarix ichida 0.87 -> fold'dan tashqarida ~0.80 (fold ichidagi xatolar korrelyatsiyasi sababli)
TARGET_COV = 0.87


def fit(res: pd.DataFrame, target: float = TARGET_COV, shrink_n: int = 24) -> dict:
    """res: l1_id, gmv, gmv_pred (o'tmish fold'lari kataklari)."""
    r = np.log(res.gmv / res.gmv_pred)
    lo_g, hi_g = np.quantile(r, 0.10), np.quantile(r, 0.90)
    tab = {}
    for l1, x in r.groupby(res.l1_id):
        n = len(x)
        w = n / (n + shrink_n)
        tab[int(l1)] = (w * np.quantile(x, 0.10) + (1 - w) * lo_g, w * np.quantile(x, 0.90) + (1 - w) * hi_g)
    # kalibrlash: markazni saqlab kenglikni masshtablash
    best, best_err = 1.0, 9.0
    for s in np.arange(0.6, 2.01, 0.02):
        lo = res.l1_id.map(lambda l: tab[int(l)][0]) * s
        hi = res.l1_id.map(lambda l: tab[int(l)][1]) * s
        cov = ((r >= lo) & (r <= hi)).mean()
        if abs(cov - target) < best_err:
            best, best_err = s, abs(cov - target)
    return {"tab": tab, "glob": (lo_g, hi_g), "scale": float(best)}


def apply(pred: pd.DataFrame, model: dict) -> pd.DataFrame:
    s = model["scale"]
    lo = pred.l1_id.map(lambda l: model["tab"].get(int(l), model["glob"])[0]) * s
    hi = pred.l1_id.map(lambda l: model["tab"].get(int(l), model["glob"])[1]) * s
    out = pred.copy()
    out["gmv_p10"] = np.minimum(out.gmv_pred * np.exp(lo), out.gmv_pred)
    out["gmv_p90"] = np.maximum(out.gmv_pred * np.exp(hi), out.gmv_pred)
    return out


def expanding_eval(cells: pd.DataFrame, min_prior_folds: int = 3, horizon_days: int = 63) -> pd.DataFrame:
    """cells: fold, cutoff, week_start, l1_id, gmv, gmv_pred. Har fold uchun faqat oldin yakunlangan fold'lar."""
    cells = cells.copy()
    fold_cut = cells.groupby("fold").cutoff.first().sort_values()
    rows = []
    for f, c in fold_cut.items():
        prior = fold_cut[fold_cut + pd.Timedelta(days=horizon_days) <= c].index
        if len(prior) < min_prior_folds:
            continue
        m = fit(cells[cells.fold.isin(prior)])
        cur = apply(cells[cells.fold == f], m)
        cov = ((cur.gmv >= cur.gmv_p10) & (cur.gmv <= cur.gmv_p90)).mean()
        rows.append(dict(fold=f, cutoff=c, n_prior=len(prior), scale=m["scale"], cov=cov,
                         below=(cur.gmv < cur.gmv_p10).mean(), above=(cur.gmv > cur.gmv_p90).mean(),
                         rel_width=float(((cur.gmv_p90 - cur.gmv_p10) / cur.gmv_pred).median())))
    return pd.DataFrame(rows)
