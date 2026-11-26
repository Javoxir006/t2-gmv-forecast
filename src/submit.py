"""ml.model_runs + ml.category_week_forecast ga yozish, validatsiya, (ixtiyoriy) score_run."""
from __future__ import annotations

import json
import subprocess

import pandas as pd
from psycopg2.extras import execute_values

from src.db import ROOT, cursor, query_df


def git_commit() -> str:
    try:
        h = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        dirty = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, text=True).strip()
        return h + ("-dirty" if dirty else "")
    except Exception:
        return "unknown"


def validate(pred: pd.DataFrame, keys: pd.DataFrame, n_keys: int | None = None) -> None:
    """96/88 qator, unikal kalitlar, NULL/manfiy yo'q, p10 <= pred <= p90, kalitlar test_keys bilan bir xil."""
    errs = []
    n_keys = n_keys or len(keys)
    if len(pred) != n_keys:
        errs.append(f"qatorlar soni {len(pred)} != {n_keys}")
    if pred.duplicated(["l1_id", "week_start"]).any():
        errs.append("takroriy kalitlar")
    k1 = set(zip(pred.l1_id.astype(int), pd.to_datetime(pred.week_start)))
    k2 = set(zip(keys.l1_id.astype(int), pd.to_datetime(keys.week_start)))
    if k1 != k2:
        errs.append(f"kalitlar mos emas: ortiqcha {len(k1 - k2)}, yetishmaydi {len(k2 - k1)}")
    cols = [c for c in ["gmv_pred", "orders_pred", "gmv_p10", "gmv_p90"] if c in pred]
    if pred[cols].isna().any().any():
        errs.append("NULL qiymatlar")
    if (pred[cols] < 0).any().any():
        errs.append("manfiy qiymatlar")
    if {"gmv_p10", "gmv_p90"} <= set(pred.columns):
        if not ((pred.gmv_p10 <= pred.gmv_pred + 1e-6) & (pred.gmv_pred <= pred.gmv_p90 + 1e-6)).all():
            errs.append("p10 <= pred <= p90 buzilgan")
    if errs:
        raise ValueError("Validatsiya xatosi: " + "; ".join(errs))


def write_run(pred: pd.DataFrame, *, team: str, model_name: str, model_version: str, params: dict,
              feature_list: list[str], train_from, train_to, round_id: int) -> int:
    with cursor(commit=True) as cur:
        cur.execute(
            """insert into ml.model_runs(student_name, model_name, model_version, params, feature_list,
                                         train_from, train_to, git_commit, round_id)
               values (%s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s) returning run_id""",
            (team, model_name, model_version, json.dumps(params, default=str), feature_list,
             pd.Timestamp(train_from).date(), pd.Timestamp(train_to).date(), git_commit(), round_id))
        run_id = cur.fetchone()[0]
        execute_values(cur, "insert into ml.category_week_forecast(run_id, l1_id, week_start, gmv_pred, orders_pred) values %s",
                       [(run_id, int(r.l1_id), pd.Timestamp(r.week_start).date(), float(r.gmv_pred), float(r.orders_pred))
                        for r in pred.itertuples()])
    n = query_df("select count(*) n from ml.category_week_forecast where run_id = %s", (run_id,)).n.iloc[0]
    if n != len(pred):
        raise RuntimeError(f"run {run_id}: yozilgan qatorlar {n} != {len(pred)}")
    return int(run_id)


def score_run(run_id: int) -> pd.DataFrame:
    """eval.score_run — kuniga 10 marta! Faqat --score bayrog'i bilan chaqiriladi."""
    with cursor(commit=True) as cur:
        cur.execute("select * from eval.score_run(%s)", (run_id,))
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchall() if cur.description else []
    return pd.DataFrame(rows, columns=cols)


def delete_run(run_id: int, team: str) -> None:
    """Faqat o'z run'imizni o'chirish (ON DELETE CASCADE prognozlarni ham o'chiradi)."""
    with cursor(commit=True) as cur:
        cur.execute("delete from ml.model_runs where run_id = %s and db_user = session_user and lower(student_name) = lower(%s)",
                    (run_id, team))
