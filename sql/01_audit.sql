-- 01_audit.sql — data audit natijalari sandbox.mj_audit_* jadvallariga.
-- Faqat raw.* o'qiladi. Vaqt zonasi: Asia/Tashkent.

-- 1. Status hodisalari ------------------------------------------------------
drop table if exists sandbox.mj_audit_status;
create table sandbox.mj_audit_status as
select status, '[' || status || ']' as raw_value, lower(btrim(status)) as normalized,
       count(*) as n_events, count(distinct order_id) as n_orders
from raw.order_status_events group by 1;

drop table if exists sandbox.mj_audit_status_seq;
create table sandbox.mj_audit_status_seq as
select seq, count(*) as n_orders
from (select order_id, string_agg(status, '>' order by event_at, status) seq
      from raw.order_status_events group by 1) s
group by 1;

-- 2. Soatlik taqsimot (TZ tekshiruvi) ---------------------------------------
drop table if exists sandbox.mj_audit_tz_hours;
create table sandbox.mj_audit_tz_hours as
select h, sum(tk) as n_tashkent, sum(utc) as n_utc from (
  select extract(hour from created_at at time zone 'Asia/Tashkent')::int h, 1 tk, 0 utc from raw.orders
  union all
  select extract(hour from created_at at time zone 'UTC')::int, 0, 1 from raw.orders) s
group by 1;

-- 3. Kategoriya ierarxiyasi (vaqtli) -----------------------------------------
drop table if exists sandbox.mj_audit_hierarchy;
create table sandbox.mj_audit_hierarchy as
select t.l2_id, c2.l2_name, t.l1_id, c1.l1_name, t.valid_from, t.valid_to,
       (select count(*) from raw.products p where p.l2_id = t.l2_id) as n_products
from raw.category_tree t
left join raw.categories_l1 c1 using (l1_id)
left join raw.categories_l2 c2 using (l2_id);

-- 4. Kampaniyalar (mavjud bo'lmagan L1 belgilanadi) --------------------------
drop table if exists sandbox.mj_audit_campaigns;
create table sandbox.mj_audit_campaigns as
select m.*, (m.l1_id is null) as is_all_categories,
       (m.l1_id is not null and c.l1_id is null) as is_unknown_l1,
       (m.start_date - m.announced_at) as lead_days
from raw.marketing_calendar m left join raw.categories_l1 c using (l1_id);

-- 5. Yig'ma tekshiruvlar ----------------------------------------------------
drop table if exists sandbox.mj_audit_checks;
create table sandbox.mj_audit_checks(check_name text, value numeric, note text);

insert into sandbox.mj_audit_checks
select 'orders_total', count(*), null from raw.orders
union all select 'orders_dup_order_id', count(*) - count(distinct order_id), null from raw.orders
union all select 'items_total', count(*), null from raw.order_items
union all select 'items_dup_order_line', count(*) - count(distinct (order_id, line_no)), 'aynan bir xil qatorlar' from raw.order_items
union all select 'items_dup_order_line_nonidentical', count(*), 'bir xil kalit, har xil qiymat'
  from (select order_id, line_no from raw.order_items group by 1, 2
        having count(distinct (product_id, qty, unit_price, discount_amount)) > 1) s
union all select 'orders_without_line1', count(*), null
  from raw.orders o where not exists (select 1 from raw.order_items i where i.order_id = o.order_id and i.line_no = 1)
union all select 'orders_without_items', count(*), null
  from raw.orders o where not exists (select 1 from raw.order_items i where i.order_id = o.order_id)
union all select 'orders_without_status_events', count(*), null
  from raw.orders o where not exists (select 1 from raw.order_status_events e where e.order_id = o.order_id)
union all select 'items_orphan_order', count(*), null
  from raw.order_items i where not exists (select 1 from raw.orders o where o.order_id = i.order_id)
union all select 'items_orphan_product', count(*), null
  from raw.order_items i where not exists (select 1 from raw.products p where p.product_id = i.product_id)
union all select 'products_without_l2_tree', count(*), null
  from raw.products p where not exists (select 1 from raw.category_tree t where t.l2_id = p.l2_id)
union all select 'items_qty_le0', count(*) filter (where qty <= 0), null from raw.order_items
union all select 'items_price_le0', count(*) filter (where unit_price <= 0), null from raw.order_items
union all select 'items_discount_gt_gross', count(*) filter (where discount_amount > qty * unit_price), null from raw.order_items
union all select 'items_price_99999000', count(*) filter (where unit_price = 99999000), 'QA placeholder narx' from raw.order_items
union all select 'orders_cancelled_any', count(distinct order_id), 'kamida bitta cancelled hodisa'
  from raw.order_status_events where lower(btrim(status)) = 'cancelled'
union all select 'orders_cancel_then_paid', count(*), 'cancelled dan keyin paid — cancelled deb hisoblanadi'
  from (select order_id from raw.order_status_events group by 1
        having max(event_at) filter (where status = 'paid') > min(event_at) filter (where status = 'cancelled')) s
union all select 'cancel_max_days_after_created', max(extract(epoch from e.event_at - o.created_at) / 86400), 'cancel kechikishi (kun)'
  from raw.orders o join raw.order_status_events e using (order_id) where e.status = 'cancelled'
union all select 'orders_returned', count(distinct order_id), 'TZ bo''yicha chiqarilmaydi'
  from raw.order_status_events where status = 'returned'
union all select 'orders_usd', count(*), 'unit_price USD da' from raw.orders where currency = 'USD'
union all select 'fx_missing_days', count(*), null
  from generate_series((select min(created_at at time zone 'Asia/Tashkent')::date from raw.orders),
                       (select max(created_at at time zone 'Asia/Tashkent')::date from raw.orders), '1 day') d
  where not exists (select 1 from raw.fx_rates f where f.rate_date = d::date)
union all select 'customers_qa', count(*), 'email_domain = qa.internal' from raw.customers where email_domain = 'qa.internal'
union all select 'orders_qa', count(*), null
  from raw.orders o join raw.customers c using (customer_id) where c.email_domain = 'qa.internal'
union all select 'orders_week_differs_utc_vs_tashkent',
  count(*) filter (where date_trunc('week', created_at at time zone 'Asia/Tashkent') <> date_trunc('week', created_at at time zone 'UTC')), null
  from raw.orders
union all select 'products_launch_after_asof', count(*), 'kelajak ma''lumoti — feature sifatida ishlatilmaydi'
  from raw.products where launch_date > (select as_of from raw.current_round)
union all select 'campaigns_unknown_l1', count(*), 'l1_id 12/13 — categories_l1 da yo''q'
  from sandbox.mj_audit_campaigns where is_unknown_l1;
