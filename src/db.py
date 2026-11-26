"""DB ulanish: credentiallar faqat .env / muhit o'zgaruvchilaridan o'qiladi, hech qayerda log qilinmaydi."""
from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from pathlib import Path

import pandas as pd
import psycopg2
import yaml
from dotenv import dotenv_values, load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")  # libpq PG* o'zgaruvchilarni o'zi o'qiydi

# .env'da kalitlar PG prefiksisiz (HOST=, USER=, ...) bo'lsa ham qabul qilamiz.
# Faqat .env faylidagi qiymatlar olinadi (OS'dagi USER/HOST emas).
_FILE_VALS = dotenv_values(ROOT / ".env")
_KEYS = ("HOST", "PORT", "DATABASE", "USER", "PASSWORD")


def _conn_kwargs() -> dict:
    import os

    kw = {}
    for k in _KEYS:
        v = os.environ.get("PG" + k) or _FILE_VALS.get(k)
        if v:
            kw["dbname" if k == "DATABASE" else k.lower()] = v
    return kw

log = logging.getLogger(__name__)


def load_config() -> dict:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


_CFG = load_config()["db"]


def connect():
    last = None
    for attempt in range(1, _CFG["retries"] + 1):
        try:
            conn = psycopg2.connect(
                **_conn_kwargs(),
                # parallel worker'lar server /dev/shm'ni to'ldiradi (DiskFull) — o'chiramiz
                options=(f"-c statement_timeout={_CFG['statement_timeout_ms']}"
                         " -c max_parallel_workers_per_gather=0"),
                application_name="t2_gmv_forecast",
                client_encoding="UTF8",
                connect_timeout=20,
            )
            return conn
        except psycopg2.OperationalError as e:  # parol xabarda bo'lmaydi
            last = e
            log.warning("DB ulanish urinish %d muvaffaqiyatsiz: %s", attempt, type(e).__name__)
            time.sleep(2 * attempt)
    raise last


@contextmanager
def cursor(commit: bool = False):
    conn = connect()
    try:
        with conn.cursor() as cur:
            yield cur
        if commit:
            conn.commit()
        else:
            conn.rollback()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def query_df(sql: str, params=None) -> pd.DataFrame:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            cols = [d[0] for d in cur.description]
            rows = cur.fetchall()
        conn.rollback()
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


def execute(sql: str, params=None) -> None:
    with cursor(commit=True) as cur:
        cur.execute(sql, params)


def run_sql_file(path: str | Path) -> None:
    sql = Path(path).read_text(encoding="utf-8")
    with cursor(commit=True) as cur:
        cur.execute(sql)
