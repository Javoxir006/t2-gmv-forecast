# T2 — E-commerce haftalik GMV prognozi: hisobot

Jamoa: **Mickel Jordan** (`ml.model_runs.student_name` bazada kichik harf bilan saqlanadi: `mickel jordan`).

## 0. TZ va baza o'rtasidagi farqlar (muhim)

Topshiriq matni (TZ) va `ml_t2_sales_ecom` bazasining haqiqiy holati farq qiladi. Ish **bazadagi haqiqiy raund** bo'yicha olib borildi (foydalanuvchi bilan kelishilgan).

| | TZ | Bazada | Qaror |
|---|---|---|---|
| Prognoz nuqtasi | 2026-09-27 | `raw.current_round.as_of` = **2026-07-13** (round 2) | as_of dinamik o'qiladi |
| Test gorizonti | 2026-09-28..11-22 | **2026-07-20..2026-09-13** (8 hafta) | 07-13 haftasi "bo'shliq" hafta (faqat 1 kun ma'lum) |
| Kalitlar | 12 L1 × 8 = 96 | `raw.test_keys`: **11 L1 × 8 = 88** | |
| 11.11 | testda | testda yo'q | yozgi/kuzgi kampaniyalar tahlil qilinadi |
| Tarix | 2023-01-02 dan | **2024-09-02..2026-07-13**, 724 652 buyurtma | backtest fold'lari moslashtiriladi |
| Kategoriyalar | `categories(parent_id, level)` | `categories_l1/l2` + vaqtli `category_tree` | §1.5 |
| Status | `orders.status` | `order_status_events` (hodisalar) | §1.3 |
| Valyuta | UZS | `orders.currency` (UZS/USD) + `fx_rates` | §1.4 |
| Kampaniyalar | `campaigns` | `marketing_calendar` (+`announced_at`) | faqat `announced_at ≤ kesim` |
| Marketing/trafik | spend, plan, traffic | **yo'q** | byudjet stsenariylari bajarib bo'lmaydi |
| Prognoz jadvali | `ml.forecasts_weekly` (+p10/p90) | `ml.category_week_forecast` (p10/p90 ustuni yo'q) | intervallar faqat lokal |
| Yangi kategoriya | — | L1=11 "Avto tovarlar", launch 2025-12-01 | qisqa tarix (≈7 oy) |

`sandbox` da boshqalarga tegishli `t2_*` jadvallar bor (masalan `t2_weekly_actual`) — ular **ishlatilmaydi** (leakage xavfi). Bizning jadvallar `sandbox.mj_*` prefiksi bilan.

## 1. Bosqich 1 — Audit

Natijalar: `sandbox.mj_audit_profile`, `mj_audit_checks`, `mj_audit_status`, `mj_audit_status_seq`, `mj_audit_tz_hours`, `mj_audit_hierarchy`, `mj_audit_campaigns`, `mj_audit_cancel_lag`. SQL: `sql/01_audit.sql`, profil: `src/profile_raw.py`.

### 1.1 Jadvallar
| Jadval | Qator | Sana oralig'i | NULL |
|---|---|---|---|
| orders | 724 652 | 2024-09-02 .. 2026-07-13 | promo_code 94% (kutilgan) |
| order_items | 1 163 380 | — | yo'q |
| order_status_events | 2 839 534 | 2024-09-02 .. 2026-07-13 | yo'q |
| products | 1 906 | launch 2019-01-02 .. 2026-07-18 | yo'q |
| category_tree | 38 | valid_from 2019-01-01 .. 2025-12-01 | valid_to 95% (joriy) |
| customers | 134 543 | signup 2020-01-01 .. 2026-07-13 | yo'q |
| fx_rates | 680 | 2024-09-02 .. 2026-07-13 (bo'shliq yo'q) | yo'q |
| holidays | 288 | 2015 .. 2040 (Ramazon/Qurbon hayitlari bilan) | yo'q |
| marketing_calendar | 49 | 2024-09-18 .. 2026-09-03 | l1_id 20% (= barcha kategoriyalar) |
| test_keys | 88 | 2026-07-20 .. 2026-09-07 | — |

### 1.2 Vaqt zonasi
`created_at` — `timestamptz`. Toshkent vaqtidagi soatlik taqsimot mantiqiy: minimum 03–04 da (~3 000), cho'qqi 21:00 da (59 373). UTC bo'yicha esa cho'qqi 16:00 da bo'lardi. **3 624** buyurtma (0.5%) UTC va Toshkent bo'yicha boshqa haftaga tushadi (yakshanba 19:00–24:00). Hamma joyda `AT TIME ZONE 'Asia/Tashkent'` ishlatiladi.

### 1.3 Status
Qiymatlar toza: `created, paid, shipped, delivered, cancelled, returned` (registr yoki bo'shliq farqi yo'q, lekin himoya uchun `lower(btrim())` qo'llanadi). Takroriy hodisalar bor (`created>created>…`, ~1.9k buyurtma) — zararsiz.
- **Qaror:** buyurtma *cancelled* = kamida bitta `cancelled` hodisasi bor (60 672 buyurtma, 8.4%). `cancelled` dan keyin `paid` kelgan 46 holat ham cancelled deb hisoblandi (**taxmin**).
- `returned` (32 233) — TZ bo'yicha chiqarilmaydi (GMV ga kiradi).
- Bekor qilish buyurtmadan keyin **0–3 kun** ichida bo'ladi (0 kun 11.7%, 1 kun 33.5%, 2 kun 33.2%, 3 kun 21.6%). **Tsenzura:** kesim paytida oxirgi 3 kun bekor qilishlari to'liq emas (07-12: 4.2%, 07-13: 1.3% — o'rtacha 8.4%). Vitrinada `cancel_at` saqlanadi; backtest kesim paytidagi bilimni aynan simulyatsiya qiladi.

### 1.4 Dublikatlar va qiymatlar
- `order_id` dublikati: 0. customer + created_at (yoki 60 s / 5 daq ichida bir xil summa) bo'yicha "yumshoq" dublikat: 0.
- `(order_id, line_no)` dublikati: **4 667** qator, barchasi aynan bir xil → bittasi qoldiriladi.
- `line_no=1` siz buyurtma: 0; qatorsiz buyurtma: 0; yetim qator/mahsulot: 0; `line_no` uzilishlari: 0.
- `qty ≤ 0`, `unit_price ≤ 0`, `discount > qty×price`: 0. Chegirma ulushi ≈ 4.0%.
- **USD:** 14 428 buyurtma (2%) `currency='USD'`, narxi ≈ list_price/14 000 → `unit_price` va `discount_amount` buyurtmaning Toshkent kunidagi `fx_rates.usd_uzs` ga ko'paytiriladi.
- **QA:** `customers.email_domain='qa.internal'` (20 mijoz, 134 buyurtma, 213 qator, ≈24.7 mlrd UZS). Narxlari placeholder `99 999 000` (list_price dan 4–5 000 baravar katta). Barcha narx ekstremumlari aynan QA buyurtmalar → **chiqariladi**.
- 7 mahsulotning `launch_date` > as_of — kelajak ma'lumoti, feature sifatida ishlatilmaydi.

### 1.5 Kategoriya ierarxiyasi
Hamma mahsulot L2 ga, hamma L2 L1 ga bog'langan, yetimlar yo'q. Vaqtli o'zgarishlar:
- L2 111: Kiyim (3) → Bolalar (7) 2025-01-10 dan
- L2 104: Elektronika (1) → Sport (8) 2025-08-15 dan
- L2 134–136: yangi L1 11 "Avto tovarlar" 2025-12-01 dan

Interval `[valid_from, valid_to)`. **Qaror:** modellash uchun tarix **joriy (as_of) bog'lanish** bo'yicha qayta tiklanadi (`l1_cur`) — test davrida o'zgarish yo'q, shuning uchun bu test haqiqati bilan mos va qator uzilishlarini yo'qotadi. Buyurtma sanasidagi bog'lanish ham saqlanadi (`l1_asof`; 14 605 qator farq qiladi).

### 1.6 Kampaniyalar va bayramlar
49 kampaniya; 10 tasi barcha kategoriyalar uchun (11.11, Black Friday, Yangi yil, Navro'z, Ramazon). **5 tasining l1_id = 12/13** — bunday L1 yo'q (audit: `is_unknown_l1`), e'tiborsiz qoldiriladi. Har kampaniya boshlanishidan 45 kun oldin e'lon qilinadi (`announced_at`) → feature'larda faqat `announced_at ≤ kesim` kampaniyalar ishlatiladi. Test davriga: Flash 6-0715, Flash 10-0730, Flash 10-0815, Maktabga 2026 (07-20..09-03, Bolalar) — hammasi as_of dan oldin e'lon qilingan.
Marketing sarfi va trafik jadvallari bazada yo'q.

## 2. Vitrina

`sql/02_lines_clean.sql` → `sandbox.mj_lines_clean` (1 158 713 qator, L1/FX bo'shliqlari yo'q).
`sql/03_mart_daily.sql` → `sandbox.mj_mart_daily` (kun × L1, to'liq grid: gmv, orders, items, lines, aov, gmv_all, orders_all), `sandbox.mj_mart_daily_cancel` (bekor qilish kuni bo'yicha), `sandbox.mj_mart_weekly`.
Qayta qurish: `python -m src.build_marts`.

### Baseline bilan solishtirish
Baseline (`sql/04_baseline.sql`, oxirgi 4 to'liq hafta 2026-06-15..07-12, naiv — tozalashsiz) → **run_id = 36**.

| L1 | baseline GMV, mln/hafta | vitrina GMV | farq | baseline orders | vitrina orders |
|---|---|---|---|---|---|
| 1 Elektronika | 2 969.9 | 3 013.6 | −1.45% | 486.8 | 486.8 |
| 2 Maishiy texnika | 1 513.5 | 1 530.3 | −1.10% | 363.5 | 363.5 |
| 3 Kiyim | 633.7 | 646.8 | −2.02% | 1 276.8 | 1 276.8 |
| 4 Poyabzal | 448.3 | 454.9 | −1.44% | 585.0 | 585.0 |
| 5 Go'zallik | 311.1 | 316.7 | −1.77% | 1 006.0 | 1 006.0 |
| 6 Uy-ro'zg'or | 454.9 | 462.8 | −1.71% | 796.3 | 796.3 |
| 7 Bolalar | 640.6 | 650.0 | −1.46% | 1 323.8 | 1 323.8 |
| 8 Sport | 1 076.5 | 1 089.0 | −1.14% | 548.5 | 548.5 |
| 9 Kitoblar | 71.9 | 73.2 | −1.74% | 308.0 | 308.0 |
| 10 Oziq-ovqat | 337.4 | 341.4 | −1.19% | 1 791.3 | 1 791.3 |
| 11 Avto tovarlar | 309.1 | 314.3 | −1.68% | 364.0 | 364.0 |
| **Jami** | **8 766.8** | **8 892.9** | **−1.42%** | | |

Farq sababi: USD narxlar konvertatsiya qilinmagan (≈ −164 mln/hafta), qisman dublikat qatorlar (+270 qator) bilan qoplangan. Bu oynada QA buyurtmalar yo'q (oxirgisi 2026-06-04), lekin butun tarixda ular GMV ni ≈2.7% ga buzadi. Buyurtmalar soni bir xil (dublikat qatorlar `count(distinct)` ga ta'sir qilmaydi; cancelled ta'rifi bir xil).

## Taxminlar ro'yxati
1. `cancelled` hodisasi bo'lgan har qanday buyurtma (keyin `paid` bo'lsa ham) bekor qilingan.
2. USD → UZS kursi buyurtma yaratilgan Toshkent kunidagi `fx_rates`.
3. QA = `email_domain='qa.internal'`; evaluator ham ularni chiqaradi deb faraz qilinadi.
4. Test haqiqati joriy kategoriya bog'lanishi bo'yicha (test davrida o'zgarish yo'q).

## 3. Bosqich 2 — EDA va backtest sxemasi

Kod: `src/data.py` (vitrina yuklash, kesim paytidagi ko'rinish), `src/eda.py`, `src/evaluate.py`, `src/backtest.py`.

### 3.1 O'sish trendi
| Oy | GMV, mlrd | Buyurtma | AOV, ming | YoY GMV | YoY orders |
|---|---|---|---|---|---|
| 2025-07 | 30.05 | 28 029 | 1 072 | — | — |
| 2025-08 | 32.75 | 27 551 | 1 189 | — | — |
| 2025-09 | 34.56 | 27 182 | 1 271 | +52.5% | +56.9% |
| 2025-11 | 48.71 | 40 426 | 1 205 | +34.8% | +36.5% |
| 2025-12 | 49.67 | 40 313 | 1 232 | +49.2% | +57.8% |
| 2026-03 | 44.35 | 45 156 | 982 | +41.9% | +49.3% |
| 2026-05 | 39.25 | 37 762 | 1 039 | +52.7% | +58.3% |
| 2026-06 | 36.34 | 34 868 | 1 042 | +29.8% | +36.8% |

Haftalik YoY: 2026-04/05 da +40..66%, **2026-06/07 da +25..39% gacha sekinlashgan** (L1 11 siz: +21..34%). Prognoz uchun eng so'nggi daraja va o'tgan yilgi mavsumiy shakl muhim; YoY o'sishni to'g'ridan-to'g'ri ekstrapolyatsiya qilish xavfli.

### 3.2 Kategoriya ulushlari (GMV, %)
Elektronika (1) 34–44%, Maishiy texnika (2) 17–23%, Sport (8) ~12–14%. Kiyim (3) 2026Q3 da 8.1% gacha o'sgan (yozgi sale), Avto tovarlar (11) 0.4% → 3.7% (yangi). Elektronika va Maishiy texnika ulushi 2026 da pasaymoqda. AOV kategoriyalar orasida 30 baravar farq qiladi (Oziq-ovqat ~190 ming, Elektronika ~6 mln) va kampaniyalar paytida tushadi.

### 3.3 Mavsumiylik
- Hafta ichida (GMV indeksi): Du 0.94, Se 0.95, Ch 0.96, Pa 1.03, Ju 1.02, **Sh 1.12**, Ya 0.99.
- Yil ichida: noyabr–dekabr cho'qqi (11.11, Black Friday, Yangi yil), mart (8-mart, Ramazon, Navro'z), yoz o'rtasida pasayish va avgust–sentyabrda o'sish (2025: iyul 30.1 → avgust 32.8 → sentyabr 34.6 mlrd). Tarix faqat ~1.9 yil, ya'ni har bir mavsumiy nuqta uchun 1–2 kuzatuv.

### 3.4 Kampaniyalar: uplift va pull-forward
Usul: kampaniya kunlaridagi (hafta kuniga tuzatilgan) kunlik o'rtacha / kampaniyadan oldingi 28 kunlik kampaniyasiz kunlar o'rtachasi; post7 — tugagandan keyingi 7 kun. Barcha kategoriyalar kampaniyalari L1 lar yig'indisida. `outputs/eda_campaign_uplift.csv`.

| Tur | n | Chegirma | Kun | Uplift GMV | Uplift orders | Post-7 GMV | Post-7 orders |
|---|---|---|---|---|---|---|---|
| flash | 25 | 0.20 | 4.2 | +21% | +51% | +2% | +2% |
| 11.11 | 2 | 0.30 | 3 | +111% | +176% | −2% | +1% |
| black_friday | 2 | 0.35 | 5 | +134% | +224% | +6% | +2% |
| new_year | 2 | 0.20 | 12 | +34% | +66% | −7% | +1% |
| summer_sale | 2 | 0.30 | 13.5 | +28% | +72% | −8% | −8% |
| back_to_school | 1 | 0.20 | 15 | +27% | +51% | +14% | +13% |
| march8 / navruz / ramadan | 2 / 2 / 2 | 0.15–0.25 | 5–11 | +28..44% | +50..84% | aralash (ustma-ust kampaniyalar) |

Xulosalar:
- Buyurtmalar uplift'i GMV uplift'idan ~2 baravar katta → kampaniyada AOV tushadi; GMV va orders alohida modellanadi (yoki AOV effekti alohida).
- Flash uplift chegirma chuqurligiga bog'liq (median GMV: 10% → +16%, 30% → +50%; orders: +27% → +76%).
- Pull-forward (kampaniyadan keyingi cho'kish) kichik: aksariyat holatda −8..+5%; aniq cho'kish yo'q. Feature sifatida "kampaniyadan keyingi hafta" qo'shiladi, lekin katta effekt kutilmaydi.
- 11.11 2024 va 2025 da ikkalasi ham 10–12 noyabr (Yak–Se / Du–Ch), uplift barqaror (+106% / +117%). Joriy test davriga tushmaydi.
- **Test davridagi kampaniyalar:** Flash 10-0730 (Oziq-ovqat, 20%), Flash 10-0815 (Oziq-ovqat, 30%), Maktabga 2026 (Bolalar, 08-20..09-03, 20%); bo'shliq haftada Flash 6-0715 (Uy-ro'zg'or). Bayram: 1-sentyabr Mustaqillik kuni.

### 3.5 Marketing sarfi → GMV
Bazada `marketing_spend_daily`, `marketing_plan_weekly`, `web_traffic_daily` yo'q — adstock va kanal tahlilini bajarib bo'lmaydi. Marketing ta'siri faqat `marketing_calendar` (chegirma chuqurligi, davomiylik) orqali modellanadi.

### 3.6 Strategiya
- **Haftalik model, kunlik kampaniya ma'lumoti bilan:** target va metrika haftalik; kampaniyalar kun darajasida (haftadagi kampaniya kunlari × chegirma chuqurligi, hafta kuni og'irligi bilan) haftalik feature'ga yig'iladi. Kunlik model + agregatsiya Bosqich 3 da alternativa sifatida taqqoslanadi.
- **Target:** "oxirgi daraja"ga nisbat (log(y_{t+h} / level_t)), level = kesimgacha oxirgi 4 to'liq hafta (kampaniya effektidan tozalangan). Daraxtlar trendni ekstrapolyatsiya qila olmaydi — nisbat bu muammoni yo'qotadi.
- **GMV to'g'ridan-to'g'ri vs orders × AOV:** kampaniyalarda AOV tushadi va kategoriyalar orasida AOV juda farq qiladi; ikkala variant Bosqich 3 backtestida solishtiriladi.
- Yangi kategoriya (L1 11, ~7 oy tarix): o'zining yillik mavsumiyligi yo'q → umumiy (pooled) model yoki platforma mavsumiyligi.

### 3.7 Backtest sxemasi
Real test tuzilishi takrorlanadi: **kesim = dushanba** (shu kun ma'lum, hafta to'liq emas), gorizont keyingi dushanbadan **8 hafta**. Kesim paytidagi bilim: `local_date ≤ kesim`, bekor qilishlar faqat `cancel_date ≤ kesim` bo'lsa ma'lum (`src.data.daily_asof`), kampaniyalar faqat `announced_at ≤ kesim`. Haqiqat — yakuniy qiymatlar. Kalitlar — kesimdan kamida 28 kun oldin ochilgan L1 lar. Random split yo'q.

TZ'dagi fold'lar (2024-09-29, 2025-09-28) bazaga mos emas (tarix 2024-09-02 dan). O'rniga:
- `fold_2025_summer`: kesim 2025-07-14, gorizont 2025-07-21..09-14 — test davrining o'tgan yilgi analogi;
- `fold_2026_recent`: kesim 2026-05-11, gorizont 05-18..07-12 — eng so'nggi;
- 17 ta rolling fold (har 4 hafta, 2025-01-20..2026-04-13).

### 3.8 Baseline backtestda
| Fold | score | WAPE GMV | WAPE orders | bias GMV | MAPE GMV | WAPE jami haftalik |
|---|---|---|---|---|---|---|
| fold_2025_summer | 0.1556 | 0.1567 | 0.1538 | −7.0% | 0.140 | 0.095 |
| fold_2026_recent | 0.1088 | 0.0942 | 0.1306 | +3.2% | 0.111 | 0.036 |
| **19 fold o'rtacha** | **0.1717** | | | | | |
| 19 fold median | 0.1593 | | | | | |

Rolling o'rtacha **0.172 ≈ TZ'dagi baseline 0.17** — sxema to'g'ri. Eng yomon fold'lar kampaniya mavsumlarida (2025-09-29: 0.235, 2025-10-27: 0.291 — 11.11/Black Friday; 2025-12-22: 0.276 — yangi yildan keyingi pasayish). Ikkita "asosiy" fold o'rtachasi (0.132) aldamchi darajada past, chunki `fold_2026_recent` tinch davr; shuning uchun **asosiy qaror mezoni: 19 fold o'rtacha score + `fold_2025_summer`**.

## 4. Bosqich 3 — Feature'lar va modellar

Kod: `src/features.py`, `src/train.py`, `src/intervals.py`, `src/experiments.py` (tajribalar), `src/predict.py`, `src/submit.py`.

### 4.1 Kesimdagi tsenzura tuzatmasi
`data.daily_asof(cutoff, correct=True)`: oxirgi 3 kun uchun hali ro'y bermagan bekor qilishlar kutilgan qiymat bilan ayiriladi — ulush (r ≈ 8.4%) va kechikish CDF (F(0)=0.12, F(1)=0.45, F(2)=0.78, F(3)=1) faqat kesimgacha to'liq ma'lum 120 kunlik oynadan. Tekshiruv (kesim 2026-05-11): kesim kuni GMV yakuniydan +11.3% → +2.9%, kesimdan oldingi kun +10.1% → +4.9%.

### 4.2 Sxema va feature'lar
Direct multi-horizon: qator = (origin t0 — dushanba, L1, maqsad haftasi W = t0 dan keyingi 1..8-dushanba). O'qitish origin'lari: 2024-09-30 dan kesimgacha har dushanba, faqat W to'liq ma'lum bo'lganlari (`week_end ≤ kesimgacha oxirgi yakshanba`). Barcha feature'lar faqat t0 gacha (va fold kesimigacha) ma'lumotdan; kampaniyalar faqat `announced_at ≤ t0`.
- **Daraja (base):** `cln` — oxirgi 28 kunning kampaniyasiz kunlari bo'yicha hafta-kuniga tuzatilgan o'rtacha ×7 (kampaniya pik'lari va "yozgi sale" kabi uzun kampaniyalar darajani buzmasligi uchun). Target = `log(y_W / cln)`. Naiv taqqos: 4 hafta o'rtachasi 0.171 → `cln` 0.154 (19 fold).
- **Daraja/momentum nisbatlari:** r_prev, r13, r26, r_mom, med8/med4/cln ga nisbatlar, dushanba (t0) kuni nisbati, platforma jami oxirgi hafta nisbati, log daraja, AOV darajasi.
- **Mavsumiylik:** woy, oy, o'tgan yilgi nisbat `y(W−52)/level(t0−52)` kategoriya va platforma bo'yicha, o'tgan yilgi kampaniya intensivligi.
- **Kampaniyalar (W uchun):** kategoriyaga xos va barcha kategoriyalar kampaniyalari kunlari, Σ(kun × chegirma), tur bo'yicha kunlar (flash, 11.11+BF, yangi yil, bahor [8-mart/Navro'z/Ramazon], yozgi sale, maktabga), oldingi hafta intensivligi (pull-forward), daraja oynasidagi intensivlik.
- **Bayramlar:** haftadagi bayram kunlari, hayit (Ramazon/Qurbon — siljuvchi).
- **Yangi kategoriya:** yoshi (hafta), L1 11 uchun o'tgan yilgi nisbat yo'q → platforma nisbati.

### 4.3 Modellar
- (a) **ETS damped** (statsmodels, log, kampaniya haftalari interpolyatsiya qilingan, oxirgi 40 hafta). Prophet ishlatilmadi — 1.9 yillik tarixda yillik mavsumiylikni baholay olmaydi, vazifasi ETS bilan bir xil.
- (b) **LightGBM** global (barcha L1), L1 loss (median → WAPE ga mos), og'irlik = daraja, 3 seed o'rtachasi; `num_leaves=15, min_child_samples=30, lr=0.03, 600 daraxt`. GMV to'g'ridan-to'g'ri (`lgbm_cln`) va orders × AOV (`lgbm_cln_aov`).
- (c) **Ensemble** log-fazoda: 0.35·lgbm_cln + 0.35·lgbm_cln_aov + 0.30·ets.
- Top-down (platforma × ulush) varianti: alohida sinalmadi — global LightGBM barcha L1 larni birga o'rganadi va `tot_r_prev_g`, `ly_tot_*` orqali platforma signalini oladi.

### 4.4 Backtest natijalari (19 fold)
| Model | 19 fold o'rtacha | fold_2025_summer | fold_2026_recent | 9 "ly" fold* | eng yomon | bias GMV |
|---|---|---|---|---|---|---|
| baseline (4 hafta o'rtacha) | 0.1714 | 0.1558 | 0.1082 | 0.1912 | 0.2916 | −1.6% |
| naiv `cln` daraja | 0.1536 | 0.1387 | 0.1078 | 0.1721 | 0.2976 | −6.7% |
| ETS damped | 0.1637 | 0.1434 | 0.1172 | 0.1857 | 0.2712 | −2.0% |
| LightGBM, base = 4w o'rtacha | 0.1321 | 0.1641 | 0.1274 | 0.1280 | 0.1885 | −1.4% |
| LightGBM, base = cln | 0.1293 | 0.1682 | 0.1245 | 0.1245 | 0.1949 | −1.9% |
| LightGBM cln, orders × AOV | 0.1291 | 0.1729 | 0.1277 | 0.1229 | 0.1877 | −0.4% |
| LightGBM cln + AOV (50/50) | 0.1280 | 0.1698 | 0.1257 | — | 0.1912 | |
| **Ensemble (tanlangan)** | **0.1316** | **0.1566** | **0.1175** | 0.1321 | 0.1949 | |

\* kesim ≥ 2025-09-29 bo'lgan, o'tgan yilgi ma'lumot mavjud 9 fold (real test sharoitiga eng yaqin).

Tanlash asoslari: ensemble 19 fold o'rtachasida a'lo chegarasidan past (0.1316 ≤ 0.135) va LightGBM yolg'iz modellardan farqli o'laroq `fold_2025_summer` da baseline'dan yomon emas (0.157 vs 0.156; LightGBM 0.168–0.173). Sof LightGBM o'rtachada biroz yaxshiroq (0.128), lekin summer fold'da xavfliroq; test aynan yoz davri bo'lgani uchun barqarorlik tanlandi.

Ablatsiyalar: woy/oy olib tashlansa 0.132 → 0.138; momentum olib tashlansa 0.134; giperparametrlar (num_leaves 7–31, 300–1200 daraxt) 0.1285–0.1301 — sezgir emas. Faqat kampaniya multiplikatori (drift feature'larisiz) 0.146.

### 4.5 Xato tahlili
- **fold_2025_summer:** kategoriyalar har xil yo'nalishda harakatlangan (haqiqat/cln: Elektronika +15%, Maishiy texnika +21%, Kiyim −20%, Uy-ro'zg'or −10%), model esa deyarli bir xil +8% qo'shgan. Sabab: o'qitish davri (2024-10..2025-07) kuchli o'sish va qishki kampaniyalar davri, o'tgan yil ma'lumoti yo'q, woy 30–37 o'qitishda uchramagan. Kiyim va Bolalar bo'yicha orders xatosi eng katta (yozgi sale darajani ko'targan va Bolalar'ga ham "o'tgan" — L2 111 bolalar kiyimi 2025-01 da Kiyim → Bolalar ko'chirilgan).
- **Kampaniya mavsumlari:** eng yomon fold'lar 2025-09-29 (0.195) va 2025-10-27 (0.167) — 11.11/Black Friday uplift'ini va undan oldingi pasayishni (xaridorlar kutadi) to'liq ushlay olmaydi; bias −8..−10%.
- Kategoriyalar bo'yicha absolyut xatoning asosiy qismi Elektronika va Maishiy texnikada (GMV), Bolalar va Kiyimda (orders).

### 4.6 Test davri kampaniyalari (11.11 tahlili o'rniga)
Joriy raund testiga 11.11 tushmaydi. Test davridagi kampaniyalar bo'yicha prognoz (`outputs/forecast_ens_v1.csv`), bazaviy darajaga nisbat (2026 / 2025 o'sha haftalar):
- Bolalar (Maktabga 2026, 08-20..09-03): 08-24 haftasi **1.21** (o'tgan yil 1.20), 08-17: 1.09 (0.97), 08-31: 1.13 (1.05).
- Kiyim (yozgi sale tugagandan keyin): 0.84–0.87 (o'tgan yil 0.62–0.83) — model pasayishni o'tgan yilgidan yumshoqroq baholaydi.
- Oziq-ovqat (Flash 07-30, 08-15): 1.05 / 1.03.
Platforma: haftalik GMV 8.9–9.45 mlrd, o'tgan yilga nisbatan GMV +24%, orders +42% (iyun–iyul 2026 dagi haqiqiy YoY: GMV +25..30%, orders +35..42%).

### 4.7 p10/p90
Qoldiqlar `log(y/ŷ)` kategoriya bo'yicha 10/90 kvantillari (kam kuzatuvda globalga qisqartirilgan) + kenglik masshtabi. Fold'dan tashqari (expanding, faqat oldin yakunlangan fold'lar) tekshiruvda tarix ichidagi 0.80 kalibrlash 0.736 coverage berdi (fold ichidagi xatolar korrelyatsiyasi) → tarix ichida **0.87** ga kalibrlanadi: fold'dan tashqari coverage **0.805** (barcha; p10 dan past 9.1%, p90 dan yuqori 10.5%), 0.831 (ly fold'lar), median nisbiy kenglik 0.50. `ml.category_week_forecast` da p10/p90 ustunlari yo'q — intervallar faqat CSV va lokal hisobotda.

## 5. Bosqich 4 — Stsenariylar, testlar, monitoring

### 5.1 Stsenariylar (`python -m src.scenarios`, `outputs/scenarios.csv`)
TZ'dagi "marketing byudjeti −20 / 0 / +20%" va kanal samaradorligi stsenariylarini **bajarib bo'lmaydi**: bazada `marketing_spend_daily`, `marketing_plan_weekly` va `web_traffic_daily` jadvallari yo'q (§0, §3.5).

O'rniga test davridagi kampaniyalar intensivligi o'zgartirildi. Faqat kesimdan keyingi kampaniyalar o'zgaradi, shuning uchun o'qitish to'plami bir xil va modellar bir marta o'qitiladi. Bazaviy stsenariy `ens_v1` bilan aniq mos keladi.

| Stsenariy | 8 hafta GMV, mlrd | Δ GMV | Δ orders | Bolalar Δ GMV / orders | Oziq-ovqat Δ GMV / orders |
|---|---|---|---|---|---|
| Kalendar bo'yicha (bazaviy) | 73.11 | — | — | — | — |
| Chegirma ×0.8 (≈ −20%) | 73.08 | −0.04% | −0.3% | −0.3% / −0.5% | −0.5% / −1.0% |
| Chegirma ×1.2 (≈ +20%) | 73.22 | +0.15% | +0.8% | +1.5% / +2.7% | +1.0% / +1.9% |
| Maktabga 2026 yo'q | 72.98 | −0.19% | −0.8% | −2.4% / −4.7% | 0 / 0 |
| Test davrida kampaniya yo'q | 72.93 | −0.25% | −1.5% | −2.4% / −4.7% | −1.7% / −3.6% |

Xulosalar:
- Test davrida faqat kategoriyaga xos kichik kampaniyalar bor: Maktabga (Bolalar) va ikkita Flash (Oziq-ovqat). Shuning uchun platforma darajasida ta'sir 0.3% dan kam.
- Kampaniyalar buyurtmalarga GMV dan ~2 baravar kuchliroq ta'sir qiladi (AOV tushadi). Bu EDA bilan mos (§3.4).
- **Cheklov:** model kampaniyaga reaksiyasini EDA'dagi uplift'dan sustroq baholaydi. EDA bo'yicha Maktabga 2 hafta davomida +27% beradi, bu 8 haftada ≈ +7%; model esa +2.4% beradi. Ikki sabab bor:
  - ETS (ensemble'da 30%) kampaniyalarga reaksiya qilmaydi;
  - tarixda back_to_school faqat 1 marta kuzatilgan.
- Bular korrelyatsion baholar, sababiy emas.

### 5.2 Testlar (`pytest -q`, 22 test, hammasi o'tadi)
- `tests/test_sql_definitions.py`: haqiqiy `sql/02`, `sql/03` sintetik TEMP jadvallarda bajariladi (bazada doimiy hech narsa yaratilmaydi). Tekshiriladi:
  - cancelled chiqariladi, `' Cancelled '` kabi registr va bo'shliq farqlari bilan ham; returned qoladi;
  - orders `line_no = 1` qatorining L1 iga yoziladi, GMV har qatorning o'z L1 iga;
  - `(order_id, line_no)` dublikati bir marta hisoblanadi;
  - USD × fx;
  - QA chiqariladi;
  - UTC yakshanba kechqurun = Toshkent dushanba (hafta chegarasi);
  - `l1_asof` va `l1_cur` farqi.
- `tests/test_leakage.py`:
  - kesimdan keyingi haqiqat 50 baravar o'zgartirilsa ham feature'lar bir xil qoladi (vitrina → `daily_asof` → feature'lar);
  - kesimdan keyin tugaydigan hafta `AssertionError` beradi;
  - `announced_at > t0` kampaniya ko'rinmaydi;
  - o'qitish target'lari kesimgacha tugaydi;
  - real raund gorizonti to'g'ri;
  - kechikkan bekor qilishlar kesim paytida qayta qo'shiladi.
- `tests/test_submission.py`:
  - validatsiya: qatorlar soni, takroriy kalitlar, kalitlar mos emas, NULL, manfiy qiymatlar, p10 > pred;
  - score formulasi;
  - intervallar tartibi va kalibrlash.
- `tests/test_secrets.py`:
  - `.env` kuzatilmaydi va ignore qilingan;
  - `.env.example` qiymatlari bo'sh;
  - parol kuzatilayotgan fayllarda va **butun git tarixida** yo'q;
  - connection string kodga yozilmagan.

Test jarayonida topilgan xato tuzatildi: gorizontda e'lon qilingan kampaniya bo'lmasa, `features.weekly_campaign` yiqilardi. Real fold'larda bu holat uchramagan, natijalar o'zgarmadi.

### 5.3 Monitoring (`python -m src.monitor`, `outputs/monitor.json`)
- **Ma'lumot:**
  - `data_clock` va vitrinaning oxirgi kuni mosligi;
  - oxirgi 28 kun va oldingi 84 kun solishtiriladi: kunlik buyurtmalar, bekor qilish ulushi (oxirgi 3 tsenzurali kun chiqarilgan), USD ulushi;
  - yangi QA buyurtmalar;
  - L1 siz qatorlar.
  - Chegaralardan oshsa flag chiqadi. Joriy holat: flag yo'q (1 354 va 1 289 buyurtma/kun, bekor qilish 8.2% va 7.8%, USD 2.0%).
- **Prognozlar:** `ml.model_runs` dagi faqat o'z run'larimiz uchun haqiqat paydo bo'lgan haftalarda WAPE va score hisoblanadi (`eval.score_run` chaqirilmaydi). Joriy holat: "haqiqat kutilmoqda".
- **Run jurnali:** har `src.predict` ishga tushishi `logs/runs.jsonl` ga yoziladi. Unda vaqt, git commit, parametrlar, backtest, prognoz jami, YoY va score bo'ladi.

## 6. Yakuniy natija

| | Qiymat |
|---|---|
| Yakuniy run | **run_id = 37**, `ens_lgb_ets v1_ens_v1`, round 2, git `438deb7` |
| `eval.score_run(37)` | **score 0.1312**, status **excellent** |
| WAPE GMV / orders | 0.1448 / 0.1108 |
| Bias GMV / orders | −7.8% / −5.2% (prognoz biroz past) |
| Shu raund baseline | 0.1790; yaxshilanish **26.7%** |
| Chegaralar (relative) | pass 0.1611, excellent 0.1468 |
| Lokal backtest (19 fold) | 0.1316; leaderboard bilan farq 0.0004 |
| p10/p90 | fold'dan tashqari coverage 0.805 (faqat CSV da, bazada ustun yo'q) |
| `score_run` sarfi | 1 marta (run 37); baseline run 36 baholanmagan |

Leaderboard natijasi lokal backtest bilan deyarli bir xil chiqdi. Bu backtest sxemasi va leakage nazorati to'g'ri ekanini tasdiqlaydi.

Model test natijasiga qarab qayta sozlanmadi, chunki bu testga overfit bo'lardi.

Keyingi yaxshilash yo'nalishi: GMV bo'yicha −8% bias. Bu 2026 yoz o'sishi sekinlashuvining kutilganidan kamligi bo'lishi mumkin. Lekin uni tuzatish faqat yangi backtest dalili bilan mumkin.
