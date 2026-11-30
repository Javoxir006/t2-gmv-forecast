"""REPORT uchun qo'shimcha tahlil: 11.11 va kanal bo'yicha marketing samaradorligi.

Manba: raw eksport (T2_server_data/*.csv.gz, src/offline.py bilan bir xil tozalash qoidalari).
Marketing sarfi/trafik bazada yo'q -> ROI/ROAS hisoblab bo'lmaydi; samaradorlik kampaniya
uplift'i (kampaniyadan oldingi 28 kunlik kampaniyasiz bazaga nisbatan), promo-kod va AOV orqali o'lchanadi.

  python -m src.analysis_extra       # outputs/extra_*.csv + konsol
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src import offline as OFF
from src.db import ROOT

OUT = ROOT / "outputs"
NAMES = {1: "Elektronika", 2: "Maishiy texnika", 3: "Kiyim", 4: "Poyabzal", 5: "Go'zallik", 6: "Uy-ro'zg'or",
         7: "Bolalar", 8: "Sport", 9: "Kitoblar", 10: "Oziq-ovqat", 11: "Avto tovarlar"}


def clean_orders() -> pd.DataFrame:
    """Buyurtma darajasi: local_date, channel, promo, cancelled, gmv (UZS), l1 (line_no=1), QA chiqarilgan."""
    items = OFF.raw("order_items").dropna(subset=["order_id", "line_no"])
    items = items.astype({"order_id": "int64", "line_no": "int64", "product_id": "int64"})
    items = items.drop_duplicates(["order_id", "line_no"])
    ev = OFF.raw("order_status_events")
    canc = set(ev.loc[ev.status.astype(str).str.strip().str.lower() == "cancelled", "order_id"])
    o = OFF.raw("orders", usecols=["order_id", "customer_id", "created_at", "channel", "currency", "promo_code"])
    o["local_date"] = OFF._local_date(o.created_at)
    cust = OFF.raw("customers", usecols=["customer_id", "email_domain"])
    o = o.merge(cust, on="customer_id")
    o = o[o.email_domain != "qa.internal"]
    fx = OFF.raw("fx_rates").assign(rate_date=lambda d: pd.to_datetime(d.rate_date))
    o = o.merge(fx, left_on="local_date", right_on="rate_date", how="left")
    o["fx"] = np.where(o.currency.eq("USD"), o.usd_uzs, 1.0)
    as_of = pd.Timestamp(OFF.raw("current_round").as_of.iloc[0])
    tree = OFF.raw("category_tree")
    tree[["valid_from", "valid_to"]] = tree[["valid_from", "valid_to"]].apply(pd.to_datetime)
    cur = tree[(tree.valid_from <= as_of) & (tree.valid_to.isna() | (as_of < tree.valid_to))][["l2_id", "l1_id"]]
    prod = OFF.raw("products", usecols=["product_id", "l2_id"]).merge(cur, on="l2_id")
    li = items.merge(prod[["product_id", "l1_id"]], on="product_id")
    li["gross"] = li.qty * li.unit_price - li.discount_amount
    g = li.groupby("order_id").gross.sum().rename("gross")
    l1 = li[li.line_no == 1].set_index("order_id").l1_id
    o = o.join(g, on="order_id").join(l1, on="order_id")
    o["gmv"] = o.gross * o.fx
    o["cancelled"] = o.order_id.isin(canc)
    o["promo"] = o.promo_code.notna()
    return o[["order_id", "local_date", "channel", "promo", "cancelled", "gmv", "l1_id"]]


def _uplift(daily: pd.DataFrame, start, end, cols) -> pd.Series:
    """Kampaniya kunlari o'rtachasi / oldingi 28 kun (kampaniya oynasi -35..-8) o'rtachasi, hafta kuniga tuzatilgan."""
    d = daily.copy()
    dow = d.groupby(d.index.dayofweek)[cols].mean()
    adj = d[cols] / dow.reindex(d.index.dayofweek).values * dow.mean().values
    base = adj.loc[start - pd.Timedelta(days=35): start - pd.Timedelta(days=8)].mean()
    return adj.loc[start:end].mean() / base - 1


def analysis_1111(o: pd.DataFrame) -> dict[str, pd.DataFrame]:
    ok = o[~o.cancelled]
    plat = ok.groupby("local_date").agg(gmv=("gmv", "sum"), orders=("order_id", "size"))
    rows = []
    for y in (2024, 2025):
        s, e = pd.Timestamp(f"{y}-11-10"), pd.Timestamp(f"{y}-11-12")
        r = {"yil": y}
        for lbl, a, b in [("oldingi hafta (11.03–11.09)", s - pd.Timedelta(days=7), s - pd.Timedelta(days=1)),
                          ("11.11 kunlari (11.10–11.12)", s, e),
                          ("keyingi hafta (11.13–11.19)", e + pd.Timedelta(days=1), e + pd.Timedelta(days=7))]:
            u = _uplift(plat, a, b, ["gmv", "orders"]) if lbl.startswith("11.11") else \
                plat.loc[a:b].mean() / _base(plat, s) - 1
            r[f"{lbl} GMV"], r[f"{lbl} orders"] = u.gmv, u.orders
        rows.append(r)
    t1 = pd.DataFrame(rows).set_index("yil").T

    cat = ok.groupby(["local_date", "l1_id"]).gmv.sum().unstack().fillna(0)
    crow = []
    for y in (2024, 2025):
        s, e = pd.Timestamp(f"{y}-11-10"), pd.Timestamp(f"{y}-11-12")
        for l in cat.columns:
            base = cat[l].loc[s - pd.Timedelta(days=35): s - pd.Timedelta(days=8)].mean()
            if base > 0:
                crow.append(dict(yil=y, l1_id=int(l), kategoriya=NAMES.get(int(l)), uplift=cat[l].loc[s:e].mean() / base - 1))
    t2 = pd.DataFrame(crow).pivot(index=["l1_id", "kategoriya"], columns="yil", values="uplift")

    cells = pd.read_csv(OUT / "backtest" / "ensemble_cells.csv", parse_dates=["week_start"])
    wk = pd.Timestamp("2025-11-10")
    m = []
    for f in cells.fold.unique():
        c = cells[(cells.fold == f) & (cells.week_start == wk)]
        if len(c):
            m.append(dict(fold=f, hafta=str(wk.date()), gmv_fakt=c.gmv.sum() / 1e9, gmv_prognoz=c.gmv_pred.sum() / 1e9,
                          xato_gmv=c.gmv_pred.sum() / c.gmv.sum() - 1, xato_orders=c.orders_pred.sum() / c.orders.sum() - 1,
                          wape_gmv=(c.gmv_pred - c.gmv).abs().sum() / c.gmv.sum()))
    t3 = pd.DataFrame(m)
    return {"1111_platform": t1, "1111_category": t2, "1111_model": t3}


def _base(plat, s):
    return plat.loc[s - pd.Timedelta(days=35): s - pd.Timedelta(days=8)].mean()


def analysis_channels(o: pd.DataFrame) -> dict[str, pd.DataFrame]:
    o = o.assign(year=o.local_date.dt.year, half=np.where(o.local_date.dt.month <= 6, "H1", "H2"))
    ok = o[~o.cancelled]
    prof = pd.DataFrame({
        "buyurtmalar": ok.groupby("channel").size(),
        "gmv_mlrd": ok.groupby("channel").gmv.sum() / 1e9,
        "aov_ming": ok.groupby("channel").gmv.mean() / 1e3,
        "bekor_qilish": o.groupby("channel").cancelled.mean(),
        "promo_ulushi": o.groupby("channel").promo.mean(),
    })
    prof["gmv_ulushi"] = prof.gmv_mlrd / prof.gmv_mlrd.sum()
    h1 = lambda y: ok[(ok.year == y) & (ok.half == "H1")].groupby("channel").gmv.sum()  # noqa: E731
    prof["yoy_gmv_H1_2026"] = h1(2026) / h1(2025) - 1
    h1o = lambda y: ok[(ok.year == y) & (ok.half == "H1")].groupby("channel").size()  # noqa: E731
    prof["yoy_orders_H1_2026"] = h1o(2026) / h1o(2025) - 1

    cal = OFF.raw("marketing_calendar")
    cal[["start_date", "end_date"]] = cal[["start_date", "end_date"]].apply(pd.to_datetime)
    plat_cal = cal[cal.l1_id.isna()]
    rows = []
    for ch in ["app", "web"]:
        d = ok[ok.channel == ch].groupby("local_date").agg(gmv=("gmv", "sum"), orders=("order_id", "size"))
        d = d.reindex(pd.date_range(d.index.min(), d.index.max()), fill_value=0)
        for c in plat_cal.itertuples():
            if c.start_date - pd.Timedelta(days=35) < d.index.min():
                continue
            u = _uplift(d, c.start_date, c.end_date, ["gmv", "orders"])
            rows.append(dict(kampaniya=c.campaign_name, chegirma=c.discount_depth, kanal=ch,
                             uplift_gmv=u.gmv, uplift_orders=u.orders))
    up = pd.DataFrame(rows)
    upw = up.pivot_table(index=["kampaniya", "chegirma"], columns="kanal", values=["uplift_gmv", "uplift_orders"])
    upw.columns = [f"{a}_{b}" for a, b in upw.columns]
    upw = upw.reset_index()
    upw["start"] = upw.kampaniya.map(plat_cal.set_index("campaign_name").start_date)
    upw = upw.sort_values("start").drop(columns="start")

    camp_days = set()
    for c in cal.itertuples():
        camp_days.update(pd.date_range(c.start_date, c.end_date))
    o2 = ok.assign(kampaniya_kuni=ok.local_date.isin(camp_days))
    promo = o2.groupby(["channel", "kampaniya_kuni", "promo"]).agg(buyurtmalar=("order_id", "size"),
                                                                     aov_ming=("gmv", "mean")).reset_index()
    promo["aov_ming"] /= 1e3
    return {"channel_profile": prof, "channel_uplift": upw, "channel_promo": promo}


def run():
    o = clean_orders()
    res = {**analysis_1111(o), **analysis_channels(o)}
    OUT.mkdir(exist_ok=True)
    for k, v in res.items():
        v.to_csv(OUT / f"extra_{k}.csv")
    return res


if __name__ == "__main__":
    pd.set_option("display.width", 220)
    for k, v in run().items():
        print(f"\n== {k} ==")
        print(v.round(3).to_string())
