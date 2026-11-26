"""Monitoring: ma'lumot sifati/drift va o'z run'larimizning prognoz vs haqiqat sifati.

  python -m src.monitor            # konsolga hisobot + outputs/monitor.json

1) Ma'lumot: data_clock, vitrinaning oxirgi kuni, oxirgi 4 hafta vs oldingi 12 hafta (kunlik buyurtmalar,
   bekor qilish ulushi, USD ulushi), yangi QA buyurtmalar, L1 si aniqlanmagan qatorlar.
2) Prognozlar: ml.model_runs dagi faqat O'Z run'larimiz (db_user = session_user) — haqiqat paydo bo'lgan
   haftalar uchun WAPE GMV / orders va score (yakuniy qiymatlar, sandbox.mj_mart_weekly).
   Haqiqat hali bo'lmasa "kutilmoqda" deb ko'rsatiladi. eval.score_run CHAQIRILMAYDI.
3) logs/runs.jsonl — oxirgi run'lar (parametrlar, backtest, prognoz jami).
"""
from __future__ import annotations

import json

import pandas as pd

from src import evaluate as E
from src.db import ROOT, query_df

LOGS, OUT = ROOT / "logs", ROOT / "outputs"

DATA_SQL = """
with d as (
  select local_date, count(distinct order_id) filter (where line_no = 1) n_orders,
         count(distinct order_id) filter (where line_no = 1 and cancel_at is not null) n_cancel,
         count(distinct order_id) filter (where line_no = 1 and currency = 'USD') n_usd,
         count(distinct order_id) filter (where line_no = 1 and is_qa) n_qa,
         count(*) filter (where l1_cur is null) n_no_l1
  from sandbox.mj_lines_clean
  where local_date > (select max(local_date) from sandbox.mj_lines_clean) - 112
  group by 1)
select * from d order by 1
"""


def data_checks() -> dict:
    clock = query_df("select as_of, last_update_at from raw.data_clock").iloc[0]
    d = query_df(DATA_SQL)
    d["local_date"] = pd.to_datetime(d.local_date)
    last = d.local_date.max()
    # oxirgi 3 kunda bekor qilishlar hali to'liq emas -> ulush uchun chiqarib tashlanadi
    full = d[d.local_date <= last - pd.Timedelta(days=4)]
    recent = full[full.local_date > full.local_date.max() - pd.Timedelta(days=28)]
    prior = full[full.local_date <= full.local_date.max() - pd.Timedelta(days=28)]

    def rates(x):
        n = x.n_orders.sum()
        return dict(orders_per_day=round(n / max(len(x), 1), 1), cancel_rate=round(x.n_cancel.sum() / n, 4),
                    usd_share=round(x.n_usd.sum() / n, 4))

    r, p = rates(recent), rates(prior)
    flags = []
    if abs(r["cancel_rate"] - p["cancel_rate"]) > 0.02:
        flags.append("bekor qilish ulushi 2 p.p. dan ko'proq o'zgardi")
    if abs(r["orders_per_day"] / p["orders_per_day"] - 1) > 0.25:
        flags.append("kunlik buyurtmalar 25% dan ko'proq o'zgardi")
    if d.n_no_l1.sum() > 0:
        flags.append("L1 aniqlanmagan qatorlar bor (category_tree)")
    if d[d.local_date > last - pd.Timedelta(days=28)].n_qa.sum() > 0:
        flags.append("oxirgi 28 kunda QA buyurtmalar bor (vitrinadan chiqariladi)")
    if pd.Timestamp(clock.as_of) != last:
        flags.append(f"vitrina oxirgi kuni {last.date()} != data_clock.as_of {clock.as_of}")
    return dict(as_of=str(clock.as_of), last_update_at=str(clock.last_update_at), mart_last_day=str(last.date()),
                recent_28d=r, prior_84d=p, qa_orders_112d=int(d.n_qa.sum()), flags=flags)


def forecast_quality() -> pd.DataFrame:
    f = query_df("""select r.run_id, r.model_name, r.model_version, r.round_id, f.l1_id, f.week_start,
                           f.gmv_pred::float8 gmv_pred, f.orders_pred::float8 orders_pred
                    from ml.model_runs r join ml.category_week_forecast f using (run_id)
                    where r.db_user = session_user""")
    if f.empty:
        return pd.DataFrame()
    f["week_start"] = pd.to_datetime(f.week_start)
    w = query_df("select week_start, l1_id, gmv::float8 gmv, orders::float8 orders from sandbox.mj_mart_weekly where n_days = 7")
    w["week_start"] = pd.to_datetime(w.week_start)
    m = f.merge(w, on=["week_start", "l1_id"], how="left")
    rows = []
    for (rid, name, ver, rnd), g in m.groupby(["run_id", "model_name", "model_version", "round_id"]):
        a = g.dropna(subset=["gmv"])
        row = dict(run_id=rid, model=f"{name} {ver}", round_id=rnd, n_keys=len(g), n_with_actual=len(a))
        if len(a):
            row.update(score=E.score(a), wape_gmv=E.wape(a.gmv, a.gmv_pred), wape_orders=E.wape(a.orders, a.orders_pred),
                       bias_gmv=E.bias(a.gmv, a.gmv_pred))
        else:
            row["status"] = "haqiqat kutilmoqda"
        rows.append(row)
    return pd.DataFrame(rows)


def run_log(n=5) -> list[dict]:
    p = LOGS / "runs.jsonl"
    if not p.exists():
        return []
    recs = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    return [{k: r.get(k) for k in ["time", "run_name", "run_id", "dry_run", "round_id", "git_commit",
                                   "forecast_total_gmv", "yoy_gmv_total", "backtest", "score"]} for r in recs[-n:]]


def main():
    dc = data_checks()
    fq = forecast_quality()
    rl = run_log()
    print("== Ma'lumot ==")
    print(json.dumps(dc, ensure_ascii=False, indent=1, default=str))
    print("\n== O'z run'larimiz: prognoz vs haqiqat ==")
    print(fq.to_string(index=False) if len(fq) else "run yo'q")
    print("\n== Oxirgi run'lar (logs/runs.jsonl) ==")
    for r in rl:
        print(json.dumps(r, ensure_ascii=False, default=str))
    OUT.mkdir(exist_ok=True)
    (OUT / "monitor.json").write_text(json.dumps(dict(data=dc, runs=fq.to_dict("records"), log=rl),
                                                 ensure_ascii=False, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
