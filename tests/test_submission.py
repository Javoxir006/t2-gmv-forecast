"""Submission validatsiyasi, metrika va intervallar (DB shart emas)."""
import numpy as np
import pandas as pd
import pytest

from src import evaluate as E
from src import intervals as I
from src.submit import validate


@pytest.fixture
def keys():
    weeks = pd.date_range("2026-07-20", periods=8, freq="7D")
    return pd.DataFrame([(l, w) for l in range(1, 12) for w in weeks], columns=["l1_id", "week_start"])


@pytest.fixture
def pred(keys):
    p = keys.copy()
    p["gmv_pred"], p["orders_pred"] = 1e8, 100.0
    p["gmv_p10"], p["gmv_p90"] = 8e7, 1.2e8
    return p


def test_valid_submission_passes(pred, keys):
    validate(pred, keys, 88)


@pytest.mark.parametrize("breaker,msg", [
    (lambda p: p.iloc[:-1], "qatorlar soni"),
    (lambda p: pd.concat([p.iloc[:-1], p.iloc[:1]]), "takroriy"),
    (lambda p: p.assign(week_start=p.week_start + pd.Timedelta(weeks=1)), "kalitlar mos emas"),
    (lambda p: p.assign(gmv_pred=p.gmv_pred.where(p.index != 3, np.nan)), "NULL"),
    (lambda p: p.assign(orders_pred=p.orders_pred.where(p.index != 3, -1.0)), "manfiy"),
    (lambda p: p.assign(gmv_p10=p.gmv_pred * 1.1), "p10 <= pred <= p90"),
])
def test_invalid_submission_rejected(pred, keys, breaker, msg):
    with pytest.raises(ValueError, match=msg):
        validate(breaker(pred), keys, 88)


def test_score_formula():
    df = pd.DataFrame({"gmv": [100.0, 100.0], "gmv_pred": [90.0, 120.0],
                       "orders": [10.0, 10.0], "orders_pred": [10.0, 15.0]})
    assert E.wape(df.gmv, df.gmv_pred) == pytest.approx(30 / 200)
    assert E.wape(df.orders, df.orders_pred) == pytest.approx(5 / 20)
    assert E.score(df) == pytest.approx(0.6 * 0.15 + 0.4 * 0.25)


def test_intervals_ordered_and_calibrated():
    rng = np.random.default_rng(1)
    n = 2000
    res = pd.DataFrame({"l1_id": rng.integers(1, 5, n), "gmv_pred": 1e6})
    res["gmv"] = res.gmv_pred * np.exp(rng.normal(0, 0.1, n))
    m = I.fit(res, target=0.80)
    out = I.apply(res, m)
    assert (out.gmv_p10 <= out.gmv_pred).all() and (out.gmv_pred <= out.gmv_p90).all()
    cov = ((out.gmv >= out.gmv_p10) & (out.gmv <= out.gmv_p90)).mean()
    assert abs(cov - 0.80) < 0.02
    # noma'lum L1 -> global kvantillar
    new = I.apply(pd.DataFrame({"l1_id": [99], "gmv_pred": [1e6]}), m)
    assert new.gmv_p10.iloc[0] < 1e6 < new.gmv_p90.iloc[0]
