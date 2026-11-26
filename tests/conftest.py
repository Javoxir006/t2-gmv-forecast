import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def db_conn():
    """Haqiqiy DB ulanishi (faqat TEMP jadvallar uchun). Ulanib bo'lmasa — test o'tkazib yuboriladi."""
    try:
        from src.db import connect
        conn = connect()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"DB mavjud emas: {type(e).__name__}")
    yield conn
    conn.rollback()
    conn.close()
