"""Offline rejim: server o'chiq bo'lsa, raw eksport (T2_server_data/*.csv.gz) dan vitrinalarni qurish.

sql/02_lines_clean.sql va sql/03_mart_daily.sql mantiqi pandas'da aynan takrorlanadi:
  * (order_id, line_no) dublikati -> bittasi; cancelled = lower(btrim(status)) = 'cancelled' (min event_at)
  * USD -> UZS buyurtmaning Toshkent kunidagi kurs; QA (qa.internal) chiqariladi
  * L1 = as_of sanasidagi bog'lanish [valid_from, valid_to); kun/hafta Asia/Tashkent
Natija outputs/offline/*.pkl ga keshlanadi. src.data T2_OFFLINE=1 bo'lsa shu yerdan o'qiydi.

  python -m src.offline            # vitrinalarni qurish
  python -m src.predict --run-name X --offline
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from src.db import ROOT

RAW = Path(os.environ.get("T2_RAW_DIR", ROOT / "T2_server_data"))
CACHE = ROOT / "outputs" / "offline"
TZ = "Asia/Tashkent"


def enabled() -> bool:
    return os.environ.get("T2_OFFLINE") == "1"


def raw(name: str, **kw) -> pd.DataFrame:
    p = RAW / f"{name}.csv.gz"
    if not p.exists():
        raise FileNotFoundError(f"offline ma'lumot topilmadi: {p}")
    return pd.read_csv(p, **kw)


def _local_date(ts: pd.Series) -> pd.Series:
    return pd.to_datetime(ts, utc=True, format="ISO8601").dt.tz_convert(TZ).dt.tz_localize(None).dt.normalize()


def build_marts() -> dict[str, pd.DataFrame]:
    t0 = time.time()
    as_of = pd.Timestamp(raw("current_round").as_of.iloc[0])

    items = raw("order_items").dropna(subset=["order_id", "line_no"])
    items = items.astype({"order_id": "int64", "line_no": "int64", "product_id": "int64"})
    items = items.drop_duplicates(["order_id", "line_no"], keep="first")

    ev = raw("order_status_events")
    canc = ev[ev.status.astype(str).str.strip().str.lower() == "cancelled"]
    canc = canc.assign(cancel_at=pd.to_datetime(canc.event_at, utc=True, format="ISO8601"))
    canc = canc.groupby("order_id", as_index=False).cancel_at.min()

    orders = raw("orders", usecols=["order_id", "customer_id", "created_at", "currency"])
    orders["local_date"] = _local_date(orders.created_at)
    cust = raw("customers", usecols=["customer_id", "email_domain"])
    orders = orders.merge(cust, on="customer_id", how="inner")
    orders["is_qa"] = orders.email_domain.eq("qa.internal")
    fx = raw("fx_rates").assign(rate_date=lambda d: pd.to_datetime(d.rate_date))
    orders = orders.merge(fx, left_on="local_date", right_on="rate_date", how="left")
    orders["fx"] = np.where(orders.currency.eq("USD"), orders.usd_uzs, 1.0)

    tree = raw("category_tree")
    tree["valid_from"] = pd.to_datetime(tree.valid_from)
    tree["valid_to"] = pd.to_datetime(tree.valid_to)
    cur = tree[(tree.valid_from <= as_of) & (tree.valid_to.isna() | (as_of < tree.valid_to))][["l2_id", "l1_id"]]
    prod = raw("products", usecols=["product_id", "l2_id"]).merge(cur, on="l2_id", how="left")

    L = (items.merge(orders[["order_id", "local_date", "fx", "is_qa"]], on="order_id", how="inner")
              .merge(prod[["product_id", "l1_id"]], on="product_id", how="inner")
              .merge(canc, on="order_id", how="left"))
    L["gmv_uzs"] = (L.qty * L.unit_price - L.discount_amount) * L.fx
    L = L[~L.is_qa]
    alive = L.cancel_at.isna()

    g = L.groupby(["local_date", "l1_id"])
    daily = pd.DataFrame({
        "gmv": L[alive].groupby(["local_date", "l1_id"]).gmv_uzs.sum(),
        "items": L[alive].groupby(["local_date", "l1_id"]).qty.sum(),
        "gmv_all": g.gmv_uzs.sum(),
    })
    l1 = L[L.line_no == 1]
    daily["orders"] = l1[l1.cancel_at.isna()].groupby(["local_date", "l1_id"]).size()
    daily["orders_all"] = l1.groupby(["local_date", "l1_id"]).size()
    cats = raw("categories_l1").l1_id.tolist()
    grid = pd.MultiIndex.from_product([pd.date_range(L.local_date.min(), L.local_date.max()), cats],
                                      names=["local_date", "l1_id"])
    daily = daily.reindex(grid).fillna(0.0).reset_index()
    daily = daily[["local_date", "l1_id", "gmv", "orders", "items", "gmv_all", "orders_all"]].astype(
        {c: float for c in ["gmv", "orders", "items", "gmv_all", "orders_all"]})

    C = L[~alive].copy()
    C["cancel_date"] = C.cancel_at.dt.tz_convert(TZ).dt.tz_localize(None).dt.normalize()
    C["is1"] = C.line_no.eq(1)
    cancel = (C.groupby(["local_date", "l1_id", "cancel_date"])
                .agg(gmv_cancelled=("gmv_uzs", "sum"), orders_cancelled_line1=("is1", "sum"))
                .reset_index().astype({"gmv_cancelled": float, "orders_cancelled_line1": float}))

    CACHE.mkdir(parents=True, exist_ok=True)
    daily.to_pickle(CACHE / "mart_daily.pkl")
    cancel.to_pickle(CACHE / "mart_daily_cancel.pkl")
    print(f"offline vitrina: {len(daily)} kun×L1, {len(cancel)} bekor qilish qatori, "
          f"{len(L)} tozalangan qator, {time.time() - t0:.0f}s", flush=True)
    return {"daily": daily, "cancel": cancel}


def mart(name: str) -> pd.DataFrame:
    p = CACHE / f"{name}.pkl"
    if not p.exists():
        build_marts()
    return pd.read_pickle(p)


if __name__ == "__main__":
    build_marts()
