"""GMV / orders ta'riflari: haqiqiy sql/02 va sql/03 sintetik TEMP jadvallarda bajariladi.

raw.* va sandbox.* -> pg_temp.* ga almashtiriladi: bazada doimiy hech narsa yaratilmaydi
(sessiya oxirida TEMP jadvallar o'chadi, tranzaksiya rollback qilinadi).

Tekshiriladi: cancelled chiqariladi (registr/bo'shliqdan qat'i nazar), returned qoladi, orders = line_no=1
qatorining L1 i, GMV = Σ(qty·price − discount) har qator o'z L1 iga, (order_id,line_no) dublikati bir marta,
USD × fx, QA chiqariladi, hafta/kun Toshkent vaqti bo'yicha (UTC yakshanba kechqurun -> Toshkent dushanba).
"""
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]

SEED = """
create temp table current_round(round_id int, as_of date);
insert into current_round values (2, '2026-07-13');
create temp table categories_l1(l1_id int, l1_name text);
insert into categories_l1 values (1, 'A'), (2, 'B');
create temp table category_tree(l2_id int, l1_id int, valid_from date, valid_to date);
-- l2 30: 2026-07-06 gacha L1 1, keyin L1 2 (joriy bog'lanish = 2)
insert into category_tree values (10, 1, '2019-01-01', null), (20, 2, '2019-01-01', null),
                                 (30, 1, '2019-01-01', '2026-07-06'), (30, 2, '2026-07-06', null);
create temp table products(product_id int, l2_id int);
insert into products values (101, 10), (201, 20), (301, 30);
create temp table customers(customer_id int, email_domain text);
insert into customers values (1, 'mail.uz'), (9, 'qa.internal');
create temp table fx_rates(rate_date date, usd_uzs numeric);
insert into fx_rates values ('2026-07-05', 12500), ('2026-07-06', 12600);
create temp table orders(order_id int, customer_id int, created_at timestamptz, channel text,
                         payment_method text, region text, currency text, promo_code text);
insert into orders values
 (1, 1, '2026-07-05 10:00+05', 'web', 'card', 'T', 'UZS', null),   -- yakshanba, 2 qator + dublikat
 (2, 1, '2026-07-05 12:00+05', 'web', 'card', 'T', 'UZS', null),   -- cancelled
 (3, 1, '2026-07-05 20:30+00', 'app', 'card', 'T', 'UZS', null),   -- UTC yakshanba = Toshkent dushanba 01:30
 (4, 9, '2026-07-05 11:00+05', 'web', 'card', 'T', 'UZS', null),   -- QA
 (5, 1, '2026-07-06 12:00+05', 'web', 'card', 'T', 'USD', null),   -- USD
 (6, 1, '2026-07-06 13:00+05', 'web', 'card', 'T', 'UZS', null),   -- ' Cancelled ' (registr/bo'shliq)
 (7, 1, '2026-07-06 14:00+05', 'web', 'card', 'T', 'UZS', null),   -- returned -> GMV da qoladi
 (8, 1, '2026-07-05 15:00+05', 'web', 'card', 'T', 'UZS', null);   -- l2 30: buyurtma kuni L1 1, joriy L1 2
create temp table order_items(order_id int, line_no int, product_id int, qty int, unit_price numeric,
                              discount_amount numeric);
insert into order_items values
 (1, 1, 101, 2, 100, 10), (1, 2, 201, 1, 50, 0), (1, 2, 201, 1, 50, 0),
 (2, 1, 201, 1, 1000, 0),
 (3, 1, 201, 1, 70, 0), (3, 2, 101, 1, 30, 0),
 (4, 1, 101, 1, 99999000, 0),
 (5, 1, 101, 1, 2, 0),
 (6, 1, 101, 1, 500, 0),
 (7, 1, 201, 3, 40, 20),
 (8, 1, 301, 1, 300, 0);
create temp table order_status_events(order_id int, status text, event_at timestamptz);
insert into order_status_events values
 (1, 'created', '2026-07-05 10:00+05'), (1, 'paid', '2026-07-05 10:05+05'),
 (2, 'created', '2026-07-05 12:00+05'), (2, 'cancelled', '2026-07-06 09:00+05'),
 (3, 'created', '2026-07-06 01:30+05'),
 (5, 'created', '2026-07-06 12:00+05'),
 (6, 'created', '2026-07-06 13:00+05'), (6, ' Cancelled ', '2026-07-07 10:00+05'),
 (7, 'delivered', '2026-07-07 10:00+05'), (7, 'returned', '2026-07-09 10:00+05'),
 (8, 'paid', '2026-07-05 15:00+05');
"""


def _sql(name: str) -> str:
    s = (ROOT / "sql" / name).read_text(encoding="utf-8")
    return s.replace("raw.", "pg_temp.").replace("sandbox.", "pg_temp.")


@pytest.fixture(scope="module")
def mart(db_conn):
    cur = db_conn.cursor()
    try:
        cur.execute("set local search_path = pg_temp")
    except Exception:  # noqa: BLE001
        db_conn.rollback()
    cur.execute(SEED)
    cur.execute(_sql("02_lines_clean.sql"))
    cur.execute(_sql("03_mart_daily.sql"))
    cur.execute("select local_date, week_start, l1_id, gmv::float8, orders::float8, gmv_all::float8 from pg_temp.mj_mart_daily")
    d = pd.DataFrame(cur.fetchall(), columns=["local_date", "week_start", "l1_id", "gmv", "orders", "gmv_all"])
    cur.execute("select week_start, l1_id, gmv::float8, orders::float8 from pg_temp.mj_mart_weekly")
    w = pd.DataFrame(cur.fetchall(), columns=["week_start", "l1_id", "gmv", "orders"])
    cur.execute("select order_id, line_no, l1_asof, l1_cur from pg_temp.mj_lines_clean")
    lines = pd.DataFrame(cur.fetchall(), columns=["order_id", "line_no", "l1_asof", "l1_cur"])
    db_conn.rollback()  # hammasi TEMP, baribir bekor qilinadi
    d["local_date"] = pd.to_datetime(d.local_date)
    w["week_start"] = pd.to_datetime(w.week_start)
    return d.set_index(["local_date", "l1_id"]), w.set_index(["week_start", "l1_id"]), lines


def test_daily_gmv_and_orders(mart):
    d, _, _ = mart
    sun, mon = pd.Timestamp("2026-07-05"), pd.Timestamp("2026-07-06")
    # yakshanba L1 1: o1 qator1 2*100-10 = 190 (QA o4 chiqarilgan); o8 joriy bog'lanish bo'yicha L1 2 ga
    assert d.loc[(sun, 1), "gmv"] == 190
    assert d.loc[(sun, 1), "orders"] == 1
    # yakshanba L1 2: o1 qator2 bir marta (dublikat) 50 + o8 300; o2 cancelled -> yo'q; o8 line1 -> orders=1
    assert d.loc[(sun, 2), "gmv"] == 350
    assert d.loc[(sun, 2), "orders"] == 1
    assert d.loc[(sun, 2), "gmv_all"] == 1350  # cancelled o2 faqat *_all da
    # dushanba L1 1: o3 qator2 30 + USD o5 2*12600 = 25230; o6 (' Cancelled ') chiqarilgan
    assert d.loc[(mon, 1), "gmv"] == 30 + 2 * 12600
    assert d.loc[(mon, 1), "orders"] == 1  # faqat o5 (o3 ning line1 L1 2 da)
    # dushanba L1 2: o3 qator1 70 + returned o7 3*40-20 = 100
    assert d.loc[(mon, 2), "gmv"] == 170
    assert d.loc[(mon, 2), "orders"] == 2


def test_week_boundary_tashkent(mart):
    _, w, _ = mart
    # o3 UTC bo'yicha yakshanba (06-29 haftasi), Toshkent bo'yicha dushanba -> 07-06 haftasi
    assert w.loc[(pd.Timestamp("2026-06-29"), 2), "gmv"] == 350
    assert w.loc[(pd.Timestamp("2026-07-06"), 2), "gmv"] == 170
    assert w.loc[(pd.Timestamp("2026-07-06"), 2), "orders"] == 2


def test_category_mapping_asof_vs_current(mart):
    _, _, lines = mart
    r = lines[(lines.order_id == 8)].iloc[0]
    assert (r.l1_asof, r.l1_cur) == (1, 2)
    # dublikat qator bitta qoldirilgan
    assert len(lines[(lines.order_id == 1)]) == 2
