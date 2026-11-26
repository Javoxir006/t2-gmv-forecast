"""Direct multi-horizon feature'lar.

Bitta qator = (origin t0 [dushanba, shu kun ma'lum], l1, maqsad haftasi W).
Barcha feature'lar faqat t0 gacha ma'lum ma'lumotdan:
  * daraja/lag'lar — kunlik qiymatlar local_date <= t0 (daily_asof(cutoff) dan)
  * kampaniyalar — announced_at <= t0
  * bayramlar — statik kalendar (oldindan ma'lum)
Target: log(y_W / level_t0), level = t0 dan oldingi 4 to'liq hafta o'rtachasi.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src import data as D

LEVEL_WEEKS = 4
CTYPE_GROUPS = {"flash": "flash", "11.11": "big", "black_friday": "big", "new_year": "newyear",
                "march8": "spring", "navruz": "spring", "ramadan": "spring",
                "summer_sale": "summer", "back_to_school": "bts", "other": "flash"}


# ------------------------------------------------------------------ kalendar
def campaign_days_table() -> pd.DataFrame:
    """kun × L1 × kampaniya (barcha kategoriyalar uchun bo'lganlari har L1 ga yoyiladi)."""
    cal = D.load_calendar()
    l1 = D.load_l1().l1_id.tolist()
    cal = cal[cal.l1_id.isna() | cal.l1_id.isin(l1)]  # l1_id 12/13 — mavjud emas, tashlanadi
    rows = []
    for c in cal.itertuples():
        targets = l1 if pd.isna(c.l1_id) else [int(c.l1_id)]
        for day in pd.date_range(c.start_date, c.end_date):
            for t in targets:
                rows.append((day, t, c.campaign_id, c.discount_depth, CTYPE_GROUPS[c.ctype],
                             pd.isna(c.l1_id), c.announced_at))
    df = pd.DataFrame(rows, columns=["date", "l1_id", "campaign_id", "depth", "grp", "all_cat", "announced_at"])
    df["week_start"] = df.date - pd.to_timedelta(df.date.dt.weekday, unit="D")
    return df


def weekly_campaign(cd: pd.DataFrame) -> pd.DataFrame:
    """(week_start, l1_id) bo'yicha kampaniya intensivligi."""
    if cd.empty:  # gorizontda e'lon qilingan kampaniya yo'q
        return pd.DataFrame(columns=["week_start", "l1_id", *CAMP_COLS])
    cd = cd.assign(spec=~cd.all_cat.astype(bool))
    cd = cd.assign(dd=cd.depth)
    g = cd.groupby(["week_start", "l1_id"])
    out = pd.DataFrame({
        "c_spec_days": g.apply(lambda x: x.loc[x.spec, "date"].nunique(), include_groups=False),
        "c_spec_dd": g.apply(lambda x: x.loc[x.spec].groupby("date").dd.max().sum(), include_groups=False),
        "c_all_days": g.apply(lambda x: x.loc[~x.spec, "date"].nunique(), include_groups=False),
        "c_all_dd": g.apply(lambda x: x.loc[~x.spec].groupby("date").dd.max().sum(), include_groups=False),
    })
    for grp in ["big", "newyear", "spring", "summer", "bts", "flash"]:
        out[f"c_{grp}_days"] = g.apply(lambda x, gg=grp: x.loc[x.grp == gg, "date"].nunique(), include_groups=False)
    out["c_dd"] = out.c_spec_dd + out.c_all_dd
    return out.reset_index()


CAMP_COLS = ["c_spec_days", "c_spec_dd", "c_all_days", "c_all_dd", "c_big_days", "c_newyear_days",
             "c_spring_days", "c_summer_days", "c_bts_days", "c_flash_days", "c_dd"]


def holiday_weeks() -> pd.DataFrame:
    h = D.load_holidays()
    h = h[h.holiday_name != "Yangi yil arafasi"]
    h["week_start"] = h.holiday_date - pd.to_timedelta(h.holiday_date.dt.weekday, unit="D")
    h["hayit"] = h.holiday_name.str.contains("hayit")
    g = h.groupby("week_start")
    return pd.DataFrame({"hol_days": g.size(), "hol_hayit": g.hayit.sum()}).reset_index()


# ------------------------------------------------------------------ asosiy
def weekly_series(cutoff) -> pd.DataFrame:
    """Kesim paytidagi bilim bilan to'liq haftalar (week_start × l1_id) + platforma jami."""
    d = D.daily_asof(cutoff)
    w = D.weekly(d)
    w = w[w.n_days == 7].drop(columns="n_days")
    return w


def build_rows(cutoff, origins, horizon_fn, l1_ids, wk: pd.DataFrame | None = None,
               camp: pd.DataFrame | None = None, daily: pd.DataFrame | None = None) -> pd.DataFrame:
    """origins: dushanbalar ro'yxati; horizon_fn(t0) -> maqsad haftalari.
    Kesimdan keyingi ma'lumot ishlatilmaydi: wk/daily daily_asof(cutoff) dan, kampaniyalar announced<=t0.
    """
    cutoff = pd.Timestamp(cutoff)
    daily = D.daily_asof(cutoff) if daily is None else daily
    if wk is None:
        wk = D.weekly(daily)
        wk = wk[wk.n_days == 7].drop(columns="n_days")
    assert wk.week_start.max() + pd.Timedelta(days=6) <= cutoff, "leakage: hafta kesimdan keyin tugaydi"
    camp = campaign_days_table() if camp is None else camp
    hol = holiday_weeks()

    G = wk.pivot(index="week_start", columns="l1_id", values="gmv").sort_index()
    O = wk.pivot(index="week_start", columns="l1_id", values="orders").sort_index()
    G = G.reindex(pd.date_range(G.index.min(), G.index.max(), freq="7D"))
    O = O.reindex(G.index)
    core = [c for c in G.columns if c != 11]
    Gt, Ot = G[core].sum(1, min_count=len(core)), O[core].sum(1, min_count=len(core))
    first_sale = {l: G[l][G[l] > 0].index.min() for l in G.columns}

    # tarixiy kampaniya intensivligi (o'tmish — hammasi e'lon qilingan)
    camp_hist = weekly_campaign(camp[camp.date <= cutoff]).set_index(["week_start", "l1_id"])
    mon = daily[daily.local_date.dt.weekday == 0].set_index(["local_date", "l1_id"])[["gmv", "orders"]]
    dow_mon = 0.943  # EDA: dushanba GMV indeksi

    def lvl(S, t0, weeks=LEVEL_WEEKS):
        idx = pd.date_range(t0 - pd.Timedelta(weeks=weeks), periods=weeks, freq="7D")
        return S.reindex(idx).mean()

    def med(S, t0, weeks):
        idx = pd.date_range(t0 - pd.Timedelta(weeks=weeks), periods=weeks, freq="7D")
        return S.reindex(idx).median()

    # kampaniyasiz kunlar bo'yicha hafta-kuniga tuzatilgan kunlik daraja (×7)
    dd_ = daily.copy()
    dow_idx = dd_.groupby(dd_.local_date.dt.weekday)[["gmv", "orders"]].sum()
    dow_idx = dow_idx / dow_idx.mean()
    dd_["g_adj"] = dd_.gmv / dd_.local_date.dt.weekday.map(dow_idx.gmv)
    dd_["o_adj"] = dd_.orders / dd_.local_date.dt.weekday.map(dow_idx.orders)
    camp_any = set(zip(camp.date, camp.l1_id))
    dd_["clean"] = [(a, b) not in camp_any for a, b in zip(dd_.local_date, dd_.l1_id)]
    dd_ = dd_.set_index(["l1_id", "local_date"]).sort_index()

    def clean_lvl(l1, t0, days=28):
        x = dd_.loc[l1].loc[t0 - pd.Timedelta(days=days): t0 - pd.Timedelta(days=1)]
        c = x[x.clean]
        if len(c) < 10:
            return np.nan, np.nan
        return c.g_adj.mean() * 7, c.o_adj.mean() * 7

    rows = []
    for t0 in origins:
        t0 = pd.Timestamp(t0)
        targets = horizon_fn(t0)
        cw = weekly_campaign(camp[(camp.announced_at <= t0) & camp.week_start.isin(
            list(targets) + [targets[0] - pd.Timedelta(weeks=1)])]).set_index(["week_start", "l1_id"])
        lvl_idx = pd.date_range(t0 - pd.Timedelta(weeks=LEVEL_WEEKS), periods=LEVEL_WEEKS, freq="7D")
        lg_all, lo_all = lvl(G, t0), lvl(O, t0)
        lgt, lot = lvl(Gt, t0), lvl(Ot, t0)
        lgt_ly, lot_ly = lvl(Gt, t0 - pd.Timedelta(weeks=52)), lvl(Ot, t0 - pd.Timedelta(weeks=52))
        for l1 in l1_ids:
            if l1 not in G.columns:
                continue
            lg, lo = lg_all.get(l1, np.nan), lo_all.get(l1, np.nan)
            if not (lg > 0 and lo > 0):
                continue
            g13, g26 = lvl(G[l1], t0, 13), lvl(G[l1], t0, 26)
            o13 = lvl(O[l1], t0, 13)
            prev_g = G[l1].get(t0 - pd.Timedelta(weeks=1), np.nan)
            prev_o = O[l1].get(t0 - pd.Timedelta(weeks=1), np.nan)
            mom_g = lvl(G[l1], t0 - pd.Timedelta(weeks=4), 4)
            lvl_camp = np.nanmean([camp_hist.c_dd.get((w, l1), 0.0) for w in lvl_idx])
            lg_ly = lvl(G[l1], t0 - pd.Timedelta(weeks=52))
            lo_ly = lvl(O[l1], t0 - pd.Timedelta(weeks=52))
            mg = mon.gmv.get((t0, l1), np.nan) if (t0, l1) in mon.index else np.nan
            mo = mon.orders.get((t0, l1), np.nan) if (t0, l1) in mon.index else np.nan
            age = (t0 - first_sale[l1]).days / 7 if pd.notna(first_sale[l1]) else 0
            m8g, m8o = med(G[l1], t0, 8), med(O[l1], t0, 8)
            m4g, m4o = med(G[l1], t0, 4), med(O[l1], t0, 4)
            clg, clo = clean_lvl(l1, t0)
            for h, W in enumerate(targets):
                Wly = W - pd.Timedelta(weeks=52)
                r = dict(origin=t0, l1_id=l1, week_start=W, h=h,
                         woy=W.isocalendar().week, month=(W + pd.Timedelta(days=3)).month,
                         lvl_g=lg, lvl_o=lo, log_lvl_g=np.log(lg), log_lvl_o=np.log(lo),
                         aov_lvl=np.log(lg / lo),
                         r_prev_g=prev_g / lg, r_prev_o=prev_o / lo,
                         r13_g=g13 / lg, r26_g=g26 / lg, r13_o=o13 / lo, r_mom_g=lg / mom_g if mom_g else np.nan,
                         r_mon_g=mg / dow_mon * 7 / lg if pd.notna(mg) else np.nan,
                         r_mon_o=mo / dow_mon * 7 / lo if pd.notna(mo) else np.nan,
                         lvl_camp_dd=lvl_camp,
                         ly_g=G[l1].get(Wly, np.nan) / lg_ly if lg_ly and lg_ly > 0 else np.nan,
                         ly_o=O[l1].get(Wly, np.nan) / lo_ly if lo_ly and lo_ly > 0 else np.nan,
                         ly_tot_g=Gt.get(Wly, np.nan) / lgt_ly if lgt_ly and lgt_ly > 0 else np.nan,
                         ly_tot_o=Ot.get(Wly, np.nan) / lot_ly if lot_ly and lot_ly > 0 else np.nan,
                         ly_camp_dd=camp_hist.c_dd.get((Wly, l1), 0.0),
                         tot_r_prev_g=Gt.get(t0 - pd.Timedelta(weeks=1), np.nan) / lgt if lgt else np.nan,
                         age_w=min(age, 104),
                         med8_g=m8g, med8_o=m8o, med4_g=m4g, med4_o=m4o, cln_g=clg, cln_o=clo,
                         r_med8_g=m8g / lg, r_med8_o=m8o / lo,
                         r_cln_g=clg / lg if pd.notna(clg) else np.nan,
                         r_cln_o=clo / lo if pd.notna(clo) else np.nan)
                for c in CAMP_COLS:
                    r[c] = cw[c].get((W, l1), 0.0) if len(cw) else 0.0
                r["c_prev_dd"] = cw.c_dd.get((W - pd.Timedelta(weeks=1), l1), 0.0) if len(cw) else 0.0
                rows.append(r)
    X = pd.DataFrame(rows)
    X = X.merge(hol, on="week_start", how="left")
    X[["hol_days", "hol_hayit"]] = X[["hol_days", "hol_hayit"]].fillna(0)
    # maqsad (mavjud bo'lsa)
    yg = wk.set_index(["week_start", "l1_id"]).gmv
    yo = wk.set_index(["week_start", "l1_id"]).orders
    key = list(zip(X.week_start, X.l1_id))
    X["y_gmv"] = [yg.get(k, np.nan) for k in key]
    X["y_orders"] = [yo.get(k, np.nan) for k in key]
    X["t_gmv"] = np.log(X.y_gmv / X.lvl_g)
    X["t_orders"] = np.log(X.y_orders / X.lvl_o)
    return X


FEATURES = ["l1_id", "h", "woy", "month", "log_lvl_g", "log_lvl_o", "aov_lvl", "r_prev_g", "r_prev_o",
            "r13_g", "r26_g", "r13_o", "r_mom_g", "r_mon_g", "r_mon_o", "lvl_camp_dd", "ly_g", "ly_o",
            "ly_tot_g", "ly_tot_o", "ly_camp_dd", "tot_r_prev_g", "age_w", *CAMP_COLS, "c_prev_dd",
            "hol_days", "hol_hayit", "r_med8_g", "r_med8_o", "r_cln_g", "r_cln_o"]


def horizon_for(gap_weeks=0, n_weeks=8):
    return lambda t0: D.horizon_weeks(t0, gap_weeks, n_weeks)


def training_origins(cutoff, first="2024-09-30"):
    """Kesimgacha barcha dushanbalar (maqsad haftasi to'liq ma'lum bo'lganlari keyin filtrlanadi)."""
    return pd.date_range(pd.Timestamp(first), pd.Timestamp(cutoff) - pd.Timedelta(weeks=2), freq="7D")


def train_frame(cutoff, l1_ids, gap_weeks=0, n_weeks=8, **kw) -> pd.DataFrame:
    cutoff = pd.Timestamp(cutoff)
    X = build_rows(cutoff, training_origins(cutoff), horizon_for(gap_weeks, n_weeks), l1_ids, **kw)
    end = D.last_full_week_end(cutoff)
    X = X[(X.week_start + pd.Timedelta(days=6) <= end) & X.y_gmv.notna() & (X.y_gmv > 0) & (X.y_orders > 0)]
    return X.reset_index(drop=True)


def predict_frame(cutoff, weeks, l1_ids, **kw) -> pd.DataFrame:
    return build_rows(cutoff, [pd.Timestamp(cutoff)], lambda t0: weeks, l1_ids, **kw)
