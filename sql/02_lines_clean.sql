-- 02_lines_clean.sql — tozalangan qator darajasidagi jadval (bir marta materializatsiya).
-- Tozalash qarorlari (REPORT.md ga qarang):
--   * (order_id, line_no) aynan dublikat qatorlar -> bittasi qoldiriladi (DISTINCT ON)
--   * status: lower(btrim()) bilan normalizatsiya; buyurtma "cancelled" = kamida bitta cancelled hodisa
--     (cancelled dan keyin paid bo'lgan 46 holat ham cancelled). returned/refunded chiqarilmaydi (TZ).
--   * cancel_at saqlanadi: backtestda kesim paytida ma'lum bo'lgan bekor qilishlarni simulyatsiya qilish uchun
--   * USD buyurtmalar: unit_price va discount_amount * usd_uzs (buyurtma Toshkent kunidagi kurs)
--   * QA buyurtmalar (customers.email_domain = 'qa.internal') -> is_qa = true, vitrinadan chiqariladi
--   * L1: l1_asof — buyurtma sanasida amal qilgan bog'lanish; l1_cur — kesim (as_of) sanasidagi bog'lanish
--     (category_tree intervali [valid_from, valid_to) ). Modellash l1_cur bo'yicha (tarix qayta tiklangan).
--   * hafta/kun: created_at AT TIME ZONE 'Asia/Tashkent'

drop table if exists sandbox.mj_lines_clean;
create table sandbox.mj_lines_clean as
with asof as (select as_of from raw.current_round),
cancel as (
  select order_id, min(event_at) as cancel_at
  from raw.order_status_events
  where lower(btrim(status)) = 'cancelled'
  group by 1
),
items as (
  select distinct on (order_id, line_no) order_id, line_no, product_id, qty, unit_price, discount_amount
  from raw.order_items
  order by order_id, line_no
)
select i.order_id, i.line_no, o.created_at,
       (o.created_at at time zone 'Asia/Tashkent')::date as local_date,
       date_trunc('week', o.created_at at time zone 'Asia/Tashkent')::date as week_start,
       o.customer_id, o.channel, o.payment_method, o.region, o.currency, o.promo_code,
       i.product_id, p.l2_id,
       ta.l1_id as l1_asof,
       tc.l1_id as l1_cur,
       i.qty,
       case when o.currency = 'USD' then f.usd_uzs else 1 end as fx,
       (i.qty * i.unit_price - i.discount_amount)
         * case when o.currency = 'USD' then f.usd_uzs else 1 end as gmv_uzs,
       c.cancel_at,
       (cu.email_domain = 'qa.internal') as is_qa
from items i
join raw.orders o using (order_id)
join raw.products p using (product_id)
join raw.customers cu on cu.customer_id = o.customer_id
left join raw.fx_rates f on f.rate_date = (o.created_at at time zone 'Asia/Tashkent')::date
left join cancel c using (order_id)
left join raw.category_tree ta
  on ta.l2_id = p.l2_id
 and (o.created_at at time zone 'Asia/Tashkent')::date >= ta.valid_from
 and (ta.valid_to is null or (o.created_at at time zone 'Asia/Tashkent')::date < ta.valid_to)
cross join asof
left join raw.category_tree tc
  on tc.l2_id = p.l2_id
 and asof.as_of >= tc.valid_from
 and (tc.valid_to is null or asof.as_of < tc.valid_to);

create index on sandbox.mj_lines_clean (local_date);
analyze sandbox.mj_lines_clean;
