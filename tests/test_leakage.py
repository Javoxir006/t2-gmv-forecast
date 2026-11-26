"""Leakage testlari: kesimdan keyingi ma'lumot feature'larga ta'sir qilmasligi kerak (DB shart emas)."""
import numpy as np
import pandas as pd
import pytest

from src import data as D
from src import features as F

CUTOFF = pd.Timestamp("2025-06-30")  # dushanba
L1 = [1, 2]


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    monkeypatch.setattr(D, "load_holidays", lambda: pd.DataFrame(
        {"holiday_date": pd.to_datetime(["2025-01-01", "2025-09-01"]),
         "holiday_name": ["Yangi yil", "Mustaqillik kuni"]}))


def _daily(end):
    rng = np.random.default_rng(0)
    dates = pd.date_range("2024-09-02", end)
    rows = []
    for l1 in L1:
        g = 1e6 * l1 * (1 + 0.3 * rng.random(len(dates)))
        o = 100 * l1 * (1 + 0.3 * rng.random(len(dates)))
        rows.append(pd.DataFrame({"local_date": dates, "l1_id": l1, "gmv": g, "orders": o, "items": o}))
    return pd.concat(rows, ignore_index=True)


def _camp(rows):
    df = pd.DataFrame(rows, columns=["date", "l1_id", "campaign_id", "depth", "grp", "all_cat", "announced_at"])
    df["date"] = pd.to_datetime(df.date)
    df["announced_at"] = pd.to_datetime(df.announced_at)
    df["week_start"] = df.date - pd.to_timedelta(df.date.dt.weekday, unit="D")
    return df


def _wk(daily):
    w = D.weekly(daily)
    return w[w.n_days == 7].drop(columns="n_days")


BASE_CAMP = [("2025-03-05", 1, 1, 0.2, "flash", False, "2025-01-15"),
             ("2025-03-06", 1, 1, 0.2, "flash", False, "2025-01-15")]


def _predict(daily, camp):
    weeks = D.horizon_weeks(CUTOFF, 0, 8)
    return F.predict_frame(CUTOFF, weeks, L1, daily=daily, wk=_wk(daily), camp=camp)


def _asof_with_raw(monkeypatch, raw):
    raw = raw.assign(gmv_all=raw.gmv, orders_all=raw.orders)
    monkeypatch.setattr(D, "load_daily_raw", lambda: raw)
    monkeypatch.setattr(D, "load_cancel", lambda: pd.DataFrame(
        columns=["local_date", "l1_id", "cancel_date", "gmv_cancelled", "orders_cancelled_line1"]))
    return D.daily_asof(CUTOFF, correct=False)


def test_future_actuals_do_not_change_features(monkeypatch):
    """To'liq yo'l: vitrina (kesimdan keyingi kunlar bilan) -> daily_asof -> feature'lar.
    Kesimdan keyingi haqiqat 50 baravar o'zgartirilsa ham feature'lar bir xil bo'lishi kerak."""
    full = _daily("2025-09-30")
    pert = full.copy()
    pert.loc[pert.local_date > CUTOFF, ["gmv", "orders"]] *= 50
    a = _predict(_asof_with_raw(monkeypatch, full), _camp(BASE_CAMP))
    b = _predict(_asof_with_raw(monkeypatch, pert), _camp(BASE_CAMP))
    assert _asof_with_raw(monkeypatch, pert).local_date.max() == CUTOFF
    feats = [c for c in F.FEATURES if c in a]
    pd.testing.assert_frame_equal(a[feats], b[feats])


def test_weeks_after_cutoff_rejected():
    full = _daily("2025-09-30")
    with pytest.raises(AssertionError, match="leakage"):
        F.build_rows(CUTOFF, [CUTOFF], lambda t0: D.horizon_weeks(t0, 0, 8), L1,
                     daily=full, wk=_wk(full), camp=_camp(BASE_CAMP))


def test_unannounced_campaign_ignored():
    d = _daily(CUTOFF)
    w = pd.Timestamp("2025-07-21")  # gorizont ichida
    late = [(str((w + pd.Timedelta(days=i)).date()), 1, 99, 0.3, "flash", False, "2025-07-10") for i in range(3)]
    early = [(r[0], 1, 98, 0.3, "flash", False, "2025-06-01") for r in late]
    base = _predict(d, _camp(BASE_CAMP))
    with_late = _predict(d, _camp(BASE_CAMP + late))     # announced_at > kesim -> ko'rinmaydi
    with_early = _predict(d, _camp(BASE_CAMP + early))   # announced_at <= kesim -> ko'rinadi
    cols = F.CAMP_COLS
    pd.testing.assert_frame_equal(base[cols], with_late[cols])
    row = (with_early.week_start == w) & (with_early.l1_id == 1)
    assert with_early.loc[row, "c_spec_days"].iloc[0] == 3


def test_training_targets_end_before_cutoff():
    d = _daily(CUTOFF)
    tr = F.train_frame(CUTOFF, L1, daily=d, wk=_wk(d), camp=_camp(BASE_CAMP))
    assert (tr.week_start + pd.Timedelta(days=6)).max() <= D.last_full_week_end(CUTOFF)
    assert (tr.origin < tr.week_start).all()


def test_horizon_matches_real_round():
    wk = D.horizon_weeks(pd.Timestamp("2026-07-13"), 0, 8)
    assert wk[0] == pd.Timestamp("2026-07-20") and wk[-1] == pd.Timestamp("2026-09-07")
    assert D.last_full_week_end(pd.Timestamp("2026-07-13")) == pd.Timestamp("2026-07-12")


def test_daily_asof_adds_back_late_cancels(monkeypatch):
    day = pd.Timestamp("2025-06-20")
    monkeypatch.setattr(D, "load_daily_raw", lambda: pd.DataFrame(
        {"local_date": [day], "l1_id": [1], "gmv": [90.0], "orders": [9.0], "items": [9.0],
         "gmv_all": [100.0], "orders_all": [10.0]}))
    monkeypatch.setattr(D, "load_cancel", lambda: pd.DataFrame(
        {"local_date": [day], "l1_id": [1], "cancel_date": [day + pd.Timedelta(days=2)],
         "gmv_cancelled": [10.0], "orders_cancelled_line1": [1.0]}))
    # kesim = buyurtma kuni: bekor qilish hali ma'lum emas -> 100 ko'rinadi
    r = D.daily_asof(day, correct=False)
    assert r.gmv.iloc[0] == 100 and r.orders.iloc[0] == 10
    # bekor qilishdan keyingi kesim -> yakuniy qiymat
    r2 = D.daily_asof(day + pd.Timedelta(days=5), correct=False)
    assert r2.gmv.iloc[0] == 90
