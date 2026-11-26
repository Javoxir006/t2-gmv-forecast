"""sql/ dagi audit va vitrina SQL'larini tartib bilan bajaradi: python -m src.build_marts"""
import logging
import time
from pathlib import Path

from src.db import ROOT, run_sql_file

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
FILES = ["01_audit.sql", "02_lines_clean.sql", "03_mart_daily.sql"]


def build(files=FILES):
    for f in files:
        t = time.time()
        run_sql_file(Path(ROOT, "sql", f))
        logging.info("%s bajarildi (%.1fs)", f, time.time() - t)


if __name__ == "__main__":
    build()
