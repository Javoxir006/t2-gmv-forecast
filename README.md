# T2 — E-commerce haftalik GMV prognozi (jamoa: Mickel Jordan)

Har bir L1 kategoriya uchun keyingi 8 haftaning GMV (UZS) va buyurtmalar soni prognozi.
Metrika: `score = 0.6·WAPE(GMV) + 0.4·WAPE(orders)`. Batafsil natijalar va qarorlar: [reports/REPORT.md](reports/REPORT.md).

## O'rnatish

```bash
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

## .env

`.env.example` dan nusxa oling va qiymatlarni to'ldiring (`.env` git'ga tushmaydi):

```
PGHOST=
PGPORT=
PGDATABASE=
PGUSER=
PGPASSWORD=
```

Ulanishni tekshirish: `python -m src.check_connection`.

## Bitta buyruq bilan ishga tushirish

```bash
python -m src.predict --run-name ens_v1 --dry-run   # bazaga yozmaydi -> outputs/forecast_ens_v1.csv
python -m src.predict --run-name ens_v1             # ml.model_runs + ml.category_week_forecast
python -m src.predict --run-name ens_v1 --score     # + eval.score_run (kuniga 10 marta!)
```

Buyruq quyidagilarni bajaradi:
1. `sandbox.mj_*` vitrinalarini qayta quradi (`sql/01..03`). O'tkazib yuborish uchun `--skip-marts`.
2. `raw.current_round` dan as_of va `raw.test_keys` ni o'qiydi.
3. Modellarni o'qitadi: LightGBM ×2 va ETS, so'ng ensemble.
4. p10/p90 intervallarini qo'shadi.
5. Validatsiya qiladi: qatorlar soni, kalitlar, NULL va manfiy qiymatlar, p10 ≤ pred ≤ p90.
6. Natijani CSV ga yozadi va `--dry-run` bo'lmasa bazaga ham.
7. Run'ni `logs/runs.jsonl` ga qayd etadi.

`--score` bo'lmasa, `score_run` hech qachon chaqirilmaydi.

### Server o'chiq bo'lsa: offline rejim

```bash
python -m src.predict --run-name ens_v1 --offline
```

Bu rejim serverdan oldindan eksport qilingan `T2_server_data/*.csv.gz` fayllaridan ishlaydi. Papka `.gitignore` da, chunki ichida mijozlar ma'lumoti bor. `sql/02` va `sql/03` dagi tozalash mantiqi `src/offline.py` da pandas'da takrorlangan. Offline natija serverdagi bilan bir xil: 88 qatorda maksimal nisbiy farq 4e-15.

Offline rejimda natija faqat CSV'ga yoziladi. Bazaga yozish va `score_run` o'chirilgan.

## Boshqa buyruqlar

| Buyruq | Vazifa |
|---|---|
| `python -m src.build_marts` | audit va vitrinalarni qurish |
| `python -m src.backtest --model ensemble` | 19 fold backtest (`baseline_last4w`, `lgbm_cln`, `ets_damped`, ...) |
| `python -m src.scenarios` | kampaniya intensivligi stsenariylari |
| `python -m src.monitor` | ma'lumot drifti va o'z run'larimizning prognoz vs haqiqat sifati |
| `pytest -q` | testlar: GMV/orders ta'riflari (SQL, sintetik TEMP jadvallar), leakage, validatsiya, sirlar |

## Tuzilma

```
config.yaml         jamoa, fold'lar, model parametrlari, ensemble og'irliklari
sql/                01 audit, 02 tozalangan qatorlar, 03 kunlik/haftalik vitrina, 04 naiv baseline
src/db.py           ulanish (.env, retry, statement_timeout, parallel worker'lar o'chirilgan)
src/data.py         vitrina yuklash, kesim paytidagi ko'rinish (kechikkan bekor qilishlar tuzatmasi)
src/features.py     direct multi-horizon feature'lar (faqat t0 gacha ma'lumot, kampaniyalar announced_at <= t0)
src/train.py        ETS damped, LightGBM (cln / cln_aov), ensemble
src/intervals.py    p10/p90 (backtest qoldiqlari kvantillari + kalibrlash)
src/backtest.py     vaqt bo'yicha fold'lar, metrikalar
src/evaluate.py     WAPE, score, bias, MAPE, coverage
src/predict.py      end-to-end pipeline
src/submit.py       validatsiya, ml ga yozish, score_run, o'z run'ini o'chirish
src/scenarios.py    stsenariylar
src/monitor.py      monitoring
tests/              pytest
reports/REPORT.md   hisobot
```

## Qoidalar

- Credentiallar faqat `.env` da saqlanadi. Ular kodga, loglarga yoki commit'ga tushmaydi, bu test bilan tekshiriladi.
- Validatsiya faqat vaqt bo'yicha. Test davri uchun faqat kalendar va oldindan e'lon qilingan kampaniyalar ishlatiladi.
- `sandbox` da faqat `mj_*` jadvallar, `ml` da faqat o'z run'larimiz yoziladi. Boshqalarning `sandbox.t2_*` jadvallari ishlatilmaydi.
