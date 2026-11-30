"""Vitrinalarni yuklash va "kesim paytida ma'lum bo'lgan" ko'rinishni tiklash.

Kesim (cutoff) = oxirgi ma'lum kun (shu kun 23:59 gacha bo'lgan hodisalar ma'lum).
Haqiqiy test: as_of = 2026-07-13 (dushanba), test 07-20 dan -> 1 haftalik bo'shliq.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from src import offline as OFF
from src.db import query_df

# T2_OFFLINE=1 -> server o'rniga T2_server_data/*.csv.gz eksporti (src/offline.py)


@lru_cache(maxsize=1)
def load_daily_raw() -> pd.DataFrame:
    if OFF.enabled():
        return OFF.mart("mart_daily").copy()
    df = query_df("select local_date, l1_id, gmv, orders, items, gmv_all, orders_all from sandbox.mj_mart_daily")
    df["local_date"] = pd.to_datetime(df["local_date"])
    for c in ["gmv", "gmv_all", "orders", "items", "orders_all"]:
        df[c] = df[c].astype(float)
    return df


@lru_cache(maxsize=1)
def load_cancel() -> pd.DataFrame:
    if OFF.enabled():
        return OFF.mart("mart_daily_cancel").copy()
    df = query_df("select local_date, l1_id, cancel_date, gmv_cancelled, orders_cancelled_line1 from sandbox.mj_mart_daily_cancel")
    df["local_date"] = pd.to_datetime(df["local_date"])
    df["cancel_date"] = pd.to_datetime(df["cancel_date"])
    df["gmv_cancelled"] = df["gmv_cancelled"].astype(float)
    df["orders_cancelled_line1"] = df["orders_cancelled_line1"].astype(float)
    return df


@lru_cache(maxsize=1)
def load_calendar() -> pd.DataFrame:
    if OFF.enabled():
        df = OFF.raw("marketing_calendar")[["campaign_id", "campaign_name", "l1_id", "start_date", "end_date",
                                            "discount_depth", "announced_at"]]
        df = df.astype({"discount_depth": float})
    else:
        df = query_df("""select m.campaign_id, m.campaign_name, m.l1_id, m.start_date, m.end_date,
                                m.discount_depth::float8 discount_depth, m.announced_at
                         from raw.marketing_calendar m""")
    for c in ["start_date", "end_date", "announced_at"]:
        df[c] = pd.to_datetime(df[c])
    df["ctype"] = df["campaign_name"].map(campaign_type)
    return df


@lru_cache(maxsize=1)
def load_holidays() -> pd.DataFrame:
    df = OFF.raw("holidays") if OFF.enabled() else query_df("select holiday_date, holiday_name from raw.holidays")
    df["holiday_date"] = pd.to_datetime(df["holiday_date"])
    return df


@lru_cache(maxsize=1)
def load_l1() -> pd.DataFrame:
    if OFF.enabled():
        df = OFF.raw("categories_l1")[["l1_id", "l1_name", "launch_date"]].sort_values("l1_id").reset_index(drop=True)
    else:
        df = query_df("select l1_id, l1_name, launch_date from raw.categories_l1 order by 1")
    df["launch_date"] = pd.to_datetime(df["launch_date"])
    return df


def load_test_keys() -> pd.DataFrame:
    if OFF.enabled():
        df = OFF.raw("test_keys")[["l1_id", "week_start"]].sort_values(["l1_id", "week_start"]).reset_index(drop=True)
    else:
        df = query_df("select l1_id, week_start from raw.test_keys order by 1, 2")
    df["week_start"] = pd.to_datetime(df["week_start"])
    return df


def current_round() -> dict:
    cols = ["round_id", "as_of", "test_from", "test_to", "n_keys"]
    r = (OFF.raw("current_round")[cols] if OFF.enabled()
         else query_df("select round_id, as_of, test_from, test_to, n_keys from raw.current_round")).iloc[0]
    return {k: (pd.Timestamp(v) if k in ("as_of", "test_from", "test_to") else int(v)) for k, v in r.items()}


def campaign_type(name: str) -> str:
    n = name.lower()
    for key, t in [("flash", "flash"), ("11.11", "11.11"), ("black friday", "black_friday"),
                   ("yangi yil", "new_year"), ("navro", "navruz"), ("ramazon", "ramadan"),
                   ("8-mart", "march8"), ("yozgi", "summer_sale"), ("maktab", "back_to_school")]:
        if key in n:
            return t
    return "other"


MAX_CANCEL_LAG = 3  # audit: bekor qilish buyurtmadan keyin 0..3 kun ichida


def cancel_profile(cutoff: pd.Timestamp, window_days: int = 120) -> dict:
    """Kesimgacha to'liq ma'lum oynadan: bekor qilish ulushi (gmv/orders) va kechikish CDF F(k)=P(lag<=k)."""
    cutoff = pd.Timestamp(cutoff)
    lo, hi = cutoff - pd.Timedelta(days=window_days), cutoff - pd.Timedelta(days=MAX_CANCEL_LAG + 1)
    d = load_daily_raw()
    d = d[(d.local_date >= lo) & (d.local_date <= hi)]
    c = load_cancel()
    c = c[(c.local_date >= lo) & (c.local_date <= hi) & (c.cancel_date <= cutoff)]
    lag = (c.cancel_date - c.local_date).dt.days
    tot_o = c.orders_cancelled_line1.sum()
    cdf = {k: float(c.orders_cancelled_line1[lag <= k].sum() / tot_o) for k in range(MAX_CANCEL_LAG + 1)}
    return {"r_gmv": float(c.gmv_cancelled.sum() / d.gmv_all.sum()),
            "r_orders": float(tot_o / d.orders_all.sum()), "cdf": cdf}


def daily_asof(cutoff: pd.Timestamp, correct: bool = True) -> pd.DataFrame:
    """Kesim paytida ma'lum bo'lgan kunlik qiymatlar (local_date <= cutoff).

    Bekor qilinish kuni > cutoff bo'lgan buyurtmalar kesim paytida hali "tirik" -> qo'shib qo'yiladi.
    correct=True: oxirgi MAX_CANCEL_LAG kun uchun hali ro'y bermagan bekor qilishlar kutilgan qiymat bilan
    ayiriladi (ulush va kechikish taqsimoti faqat kesimgacha ma'lum ma'lumotdan baholanadi).
    """
    cutoff = pd.Timestamp(cutoff)
    d = load_daily_raw()
    d = d[d.local_date <= cutoff].copy()
    c = load_cancel()
    late = c[(c.local_date <= cutoff) & (c.cancel_date > cutoff)]
    if len(late):
        late = late.groupby(["local_date", "l1_id"], as_index=False)[["gmv_cancelled", "orders_cancelled_line1"]].sum()
        d = d.merge(late, on=["local_date", "l1_id"], how="left")
        d["gmv"] += d["gmv_cancelled"].fillna(0)
        d["orders"] += d["orders_cancelled_line1"].fillna(0)
        d = d.drop(columns=["gmv_cancelled", "orders_cancelled_line1"])
    if correct:
        p = cancel_profile(cutoff)
        k = (cutoff - d.local_date).dt.days
        miss = k.map(lambda x: 1 - p["cdf"].get(x, 1.0) if x < MAX_CANCEL_LAG else 0.0)
        d["gmv"] -= d.gmv_all * p["r_gmv"] * miss
        d["orders"] -= d.orders_all * p["r_orders"] * miss
    return d[["local_date", "l1_id", "gmv", "orders", "items"]]


def weekly(daily: pd.DataFrame) -> pd.DataFrame:
    d = daily.copy()
    d["week_start"] = d.local_date - pd.to_timedelta(d.local_date.dt.weekday, unit="D")
    w = d.groupby(["week_start", "l1_id"], as_index=False).agg(gmv=("gmv", "sum"), orders=("orders", "sum"),
                                                              n_days=("gmv", "size"))
    return w


def weekly_truth(weeks: list[pd.Timestamp] | pd.DatetimeIndex) -> pd.DataFrame:
    """Yakuniy (barcha bekor qilishlar ma'lum) haftalik qiymatlar — backtest haqiqati."""
    w = weekly(load_daily_raw()[["local_date", "l1_id", "gmv", "orders"]])
    return w[w.week_start.isin(pd.to_datetime(list(weeks)))][["week_start", "l1_id", "gmv", "orders"]]


def active_l1(cutoff: pd.Timestamp, min_days: int = 1) -> list[int]:
    l1 = load_l1()
    return l1[l1.launch_date + pd.Timedelta(days=min_days) <= pd.Timestamp(cutoff)].l1_id.tolist()


def horizon_weeks(cutoff: pd.Timestamp, gap_weeks: int, n_weeks: int = 8) -> pd.DatetimeIndex:
    """Kesimdan keyingi birinchi dushanbadan gap_weeks o'tkazib, n_weeks hafta."""
    cutoff = pd.Timestamp(cutoff)
    next_monday = cutoff + pd.Timedelta(days=7 - cutoff.weekday())
    return pd.date_range(next_monday + pd.Timedelta(weeks=gap_weeks), periods=n_weeks, freq="7D")


def last_full_week_end(cutoff: pd.Timestamp) -> pd.Timestamp:
    """Kesimgacha tugagan oxirgi to'liq haftaning yakshanbasi."""
    cutoff = pd.Timestamp(cutoff)
    return cutoff if cutoff.weekday() == 6 else cutoff - pd.Timedelta(days=cutoff.weekday() + 1)
