-- 03_mart_daily.sql — kun × L1 vitrina (TZ ta'rifi, tozalangan ma'lumot).
--   gmv   = Σ(qty·unit_price − discount) UZS, cancelled bo'lmagan buyurtmalarning barcha qatorlari,
--           har qator o'z mahsulotining L1 (l1_cur) ga
--   orders = buyurtmalar soni, kategoriya = line_no = 1 qatorining L1
--   QA buyurtmalar chiqarilgan.
-- *_all ustunlar cancelled'ni ham o'z ichiga oladi; mj_mart_daily_cancel bilan birga
-- istalgan kesim uchun "o'sha paytda ma'lum bo'lgan" qiymatni tiklash mumkin.

drop table if exists sandbox.mj_mart_daily;
create table sandbox.mj_mart_daily as
with g as (
  select local_date, l1_cur as l1_id,
         sum(gmv_uzs) filter (where cancel_at is null) as gmv,
         sum(qty)     filter (where cancel_at is null) as items,
         count(*)     filter (where cancel_at is null) as lines,
         sum(gmv_uzs) as gmv_all
  from sandbox.mj_lines_clean where not is_qa
  group by 1, 2
), o as (
  select local_date, l1_cur as l1_id,
         count(*) filter (where cancel_at is null) as orders,
         count(*) as orders_all
  from sandbox.mj_lines_clean where not is_qa and line_no = 1
  group by 1, 2
), grid as (
  select d::date as local_date, c.l1_id
  from generate_series((select min(local_date) from sandbox.mj_lines_clean),
                       (select max(local_date) from sandbox.mj_lines_clean), '1 day') d
  cross join raw.categories_l1 c
)
select grid.local_date, date_trunc('week', grid.local_date)::date as week_start, grid.l1_id,
       coalesce(g.gmv, 0) as gmv, coalesce(o.orders, 0) as orders,
       coalesce(g.items, 0) as items, coalesce(g.lines, 0) as lines,
       coalesce(g.gmv, 0) / nullif(o.orders, 0) as aov,
       coalesce(g.gmv_all, 0) as gmv_all, coalesce(o.orders_all, 0) as orders_all
from grid
left join g using (local_date, l1_id)
left join o using (local_date, l1_id);

-- Bekor qilingan buyurtmalar bekor qilinish kuniga ko'ra (backtestda kesim simulyatsiyasi uchun)
drop table if exists sandbox.mj_mart_daily_cancel;
create table sandbox.mj_mart_daily_cancel as
select local_date, l1_cur as l1_id,
       (cancel_at at time zone 'Asia/Tashkent')::date as cancel_date,
       sum(gmv_uzs) as gmv_cancelled,
       count(*) filter (where line_no = 1) as orders_cancelled_line1
from sandbox.mj_lines_clean
where not is_qa and cancel_at is not null
group by 1, 2, 3;
-- E'tibor: orders_cancelled_line1 — line_no=1 qatori shu L1 da bo'lgan bekor qilingan buyurtmalar.

drop table if exists sandbox.mj_mart_weekly;
create table sandbox.mj_mart_weekly as
select week_start, l1_id,
       sum(gmv) as gmv, sum(orders) as orders, sum(items) as items, sum(lines) as lines,
       sum(gmv) / nullif(sum(orders), 0) as aov,
       count(*) as n_days
from sandbox.mj_mart_daily
group by 1, 2;
