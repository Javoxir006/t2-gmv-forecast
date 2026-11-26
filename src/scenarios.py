"""Stsenariylar: test davridagi kampaniyalar intensivligi o'zgarsa prognoz qanday o'zgaradi.

TZ'dagi "marketing byudjeti −20/0/+20%" va kanal samaradorligi stsenariylarini bajarib bo'lmaydi —
bazada marketing_spend / plan / traffic jadvallari yo'q (REPORT §0, §3.5). Eng yaqin boshqariladigan
richag — marketing_calendar: kampaniya chegirma chuqurligi (×0.8 / ×1.0 / ×1.2) va kampaniyani bekor qilish.

Faqat kesimdan keyingi (test davri) kampaniyalar o'zgartiriladi -> o'qitish to'plami bir xil, modellar bir marta
o'qitiladi. ETS kampaniyalarga reaksiya qilmaydi (u faqat o'tmish kampaniya haftalarini tozalaydi).
Natija korrelyatsion (tarixdagi kampaniyalar uplift'i asosida), sababiy baho emas.

  python -m src.scenarios
"""
from __future__ import annotations

import lightgbm as lgb
import numpy as np
import pandas as pd

from src import data as D
from src import features as F
from src import train as T
from src.db import ROOT, load_config

OUT = ROOT / "outputs"


def _fit(tr, target, w, feats):
    ms = []
    for s in T.SEEDS:
        m = lgb.LGBMRegressor(**{**T.LGB_PARAMS, "random_state": s})
        m.fit(tr[feats], tr[target], sample_weight=tr[w], categorical_feature=["l1_id"])
        ms.append(m)
    return ms


def _pred(ms, te, feats):
    return np.mean([m.predict(te[feats]) for m in ms], axis=0)


def variants(camp: pd.DataFrame, cutoff) -> dict[str, pd.DataFrame]:
    fut = camp.date > cutoff
    out = {"kalendar bo'yicha (bazaviy)": camp}
    for k in (0.8, 1.2):
        c = camp.copy()
        c.loc[fut, "depth"] = c.loc[fut, "depth"] * k
        out[f"chegirma ×{k}"] = c
    out["Maktabga 2026 yo'q"] = camp[~(fut & (camp.grp == "bts"))]
    out["test davrida kampaniya yo'q"] = camp[~fut]
    return out


def run() -> pd.DataFrame:
    cfg = load_config()["model"]
    rnd = D.current_round()
    cutoff = rnd["as_of"]
    keys = D.load_test_keys()
    weeks = pd.DatetimeIndex(sorted(keys.week_start.unique()))
    l1s = sorted(keys.l1_id.unique().tolist())
    daily = D.daily_asof(cutoff)
    wk = D.weekly(daily)
    wk = wk[wk.n_days == 7].drop(columns="n_days")
    camp = F.campaign_days_table()
    feats = F.FEATURES

    tr = F.train_frame(cutoff, l1s, daily=daily, wk=wk, camp=camp)
    bg, bo = T._base(tr, cfg["base"])
    tr = tr.assign(tb_g=np.log(tr.y_gmv / bg), tb_o=np.log(tr.y_orders / bo), wg=bg, wo=bo)
    tr = tr.assign(tb_a=tr.tb_g - tr.tb_o)
    m_o, m_g, m_a = _fit(tr, "tb_o", "wo", feats), _fit(tr, "tb_g", "wg", feats), _fit(tr, "tb_a", "wg", feats)
    ets = T.ets_damped(cutoff, weeks, l1s).set_index(["week_start", "l1_id"]).sort_index()
    w = cfg["ensemble"]

    rows, detail = [], []
    for name, c in variants(camp, cutoff).items():
        te = F.predict_frame(cutoff, weeks, l1s, daily=daily, wk=wk, camp=c)
        tg, to = T._base(te, cfg["base"])
        orders = to * np.exp(_pred(m_o, te, feats))
        g_dir = tg * np.exp(_pred(m_g, te, feats))
        g_aov = orders * (tg / to) * np.exp(_pred(m_a, te, feats))
        idx = pd.MultiIndex.from_arrays([te.week_start, te.l1_id], names=["week_start", "l1_id"])
        e = ets.reindex(idx)
        lg = (w["lgbm_cln"] * np.log(g_dir) + w["lgbm_cln_aov"] * np.log(g_aov)
              + w["ets_damped"] * np.log(e.gmv_pred.values)) / sum(w.values())
        lo = ((w["lgbm_cln"] + w["lgbm_cln_aov"]) * np.log(orders)
              + w["ets_damped"] * np.log(e.orders_pred.values)) / sum(w.values())
        p = pd.DataFrame({"week_start": te.week_start.values, "l1_id": te.l1_id.values,
                          "gmv_pred": np.exp(lg), "orders_pred": np.exp(lo), "scenario": name})
        detail.append(p)
        by = p.groupby("l1_id")[["gmv_pred", "orders_pred"]].sum()
        rows.append(dict(scenario=name, gmv_total=p.gmv_pred.sum(), orders_total=p.orders_pred.sum(),
                         gmv_bolalar=by.gmv_pred.get(7), orders_bolalar=by.orders_pred.get(7),
                         gmv_oziq=by.gmv_pred.get(10), orders_oziq=by.orders_pred.get(10)))
    res = pd.DataFrame(rows).set_index("scenario")
    base = res.iloc[0]
    for c in list(res.columns):
        res[c + "_vs_base"] = res[c] / base[c] - 1
    OUT.mkdir(exist_ok=True)
    pd.concat(detail).to_csv(OUT / "scenarios_detail.csv", index=False)
    res.to_csv(OUT / "scenarios.csv")
    return res


if __name__ == "__main__":
    r = run()
    show = r[["gmv_total", "gmv_total_vs_base", "orders_total_vs_base", "gmv_bolalar_vs_base",
              "orders_bolalar_vs_base", "gmv_oziq_vs_base", "orders_oziq_vs_base"]].copy()
    show["gmv_total"] = show.gmv_total / 1e9
    print(show.round(4).to_string())
