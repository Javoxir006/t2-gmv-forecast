"""EDA: trend, ulushlar, mavsumiylik, kampaniya uplift va pull-forward. python -m src.eda
Natijalar outputs/eda_*.csv (git'ga kirmaydi) va konsolga.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from src import data as D

OUT = Path(__file__).resolve().parents[1] / "outputs"


def campaign_days(cal: pd.DataFrame, l1_ids) -> pd.DataFrame:
    """kun × L1 bo'yicha kampaniya belgisi (barcha kategoriyali kampaniyalar har L1 ga yoyiladi)."""
    rows = []
    for _, c in cal.iterrows():
        targets = l1_ids if pd.isna(c.l1_id) else [int(c.l1_id)]
        for day in pd.date_range(c.start_date, c.end_date):
            for l1 in targets:
                rows.append((day, l1, c.campaign_id))
    return pd.DataFrame(rows, columns=["local_date", "l1_id", "campaign_id"])


def campaign_uplift() -> pd.DataFrame:
    d = D.load_daily_raw()
    l1 = D.load_l1()
    cal = D.load_calendar()
    cal = cal[cal.l1_id.isna() | cal.l1_id.isin(l1.l1_id)]
    l1_ids = l1.l1_id.tolist()
    cd = campaign_days(cal, l1_ids)
    in_camp = set(zip(cd.local_date, cd.l1_id))
    d = d.copy()
    d["in_camp"] = [(a, b) in in_camp for a, b in zip(d.local_date, d.l1_id)]
    # hafta kuni indeksi (kampaniyasiz kunlar bo'yicha, L1 jami)
    tot = d[~d.in_camp].groupby("local_date")[["gmv", "orders"]].sum()
    dow = tot.groupby(tot.index.dayofweek).mean()
    dow = dow / dow.mean()
    d["dow_g"] = d.local_date.dt.dayofweek.map(dow.gmv)
    d["dow_o"] = d.local_date.dt.dayofweek.map(dow.orders)
    d["gmv_adj"] = d.gmv / d.dow_g
    d["ord_adj"] = d.orders / d.dow_o

    res = []
    for _, c in cal.iterrows():
        targets = l1_ids if pd.isna(c.l1_id) else [int(c.l1_id)]
        targets = [t for t in targets if l1.set_index("l1_id").launch_date[t] < c.start_date - pd.Timedelta(days=28)]
        if not targets:
            continue
        x = d[d.l1_id.isin(targets)].groupby("local_date")[["gmv_adj", "ord_adj", "in_camp"]].agg(
            {"gmv_adj": "sum", "ord_adj": "sum", "in_camp": "max"})
        pre = x.loc[c.start_date - pd.Timedelta(days=28): c.start_date - pd.Timedelta(days=1)]
        pre = pre[~pre.in_camp]
        if len(pre) < 10:
            continue
        during = x.loc[c.start_date: c.end_date]
        post = x.loc[c.end_date + pd.Timedelta(days=1): c.end_date + pd.Timedelta(days=7)]
        if len(during) == 0:
            continue
        res.append(dict(campaign_id=c.campaign_id, name=c.campaign_name, ctype=c.ctype,
                        l1=("all" if pd.isna(c.l1_id) else int(c.l1_id)), start=c.start_date.date(),
                        days=len(during), depth=c.discount_depth,
                        uplift_gmv=during.gmv_adj.mean() / pre.gmv_adj.mean() - 1,
                        uplift_ord=during.ord_adj.mean() / pre.ord_adj.mean() - 1,
                        post7_gmv=(post.gmv_adj.mean() / pre.gmv_adj.mean() - 1) if len(post) == 7 else np.nan,
                        post7_ord=(post.ord_adj.mean() / pre.ord_adj.mean() - 1) if len(post) == 7 else np.nan,
                        post_in_camp=bool(post.in_camp.any())))
    return pd.DataFrame(res)


def main():
    OUT.mkdir(exist_ok=True)
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 200)
    up = campaign_uplift()
    up.to_csv(OUT / "eda_campaign_uplift.csv", index=False)
    print(up.round(3).to_string(index=False))
    agg = up.groupby("ctype").agg(n=("name", "size"), depth=("depth", "mean"), days=("days", "mean"),
                                  uplift_gmv=("uplift_gmv", "median"), uplift_ord=("uplift_ord", "median"),
                                  post7_gmv=("post7_gmv", "median"), post7_ord=("post7_ord", "median"))
    print(agg.round(3).to_string())
    agg.to_csv(OUT / "eda_campaign_type.csv")
    # flash: uplift vs depth
    fl = up[up.ctype == "flash"]
    print("flash uplift_gmv ~ depth:", fl.groupby("depth")[["uplift_gmv", "uplift_ord"]].median().round(3).to_dict())


if __name__ == "__main__":
    main()
