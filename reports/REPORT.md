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
