-- 04_baseline.sql — TZ baseline (oxirgi 4 to'liq hafta o'rtachasi), bazadagi haqiqiy sxemaga moslangan.
-- Ataylab "naiv": dublikat qatorlar, QA buyurtmalar, USD narxlar tozalanmaydi (TZ baseline kabi).
-- Moslashtirish: status ustuni yo'q -> cancelled = order_status_events da 'cancelled' hodisasi bor;
--               L1 = category_tree ning joriy (valid_to is null) bog'lanishi.
-- Parametrlar: %(team)s, %(git_commit)s
WITH r AS (SELECT round_id, as_of FROM raw.current_round),
run AS (
  INSERT INTO ml.model_runs(student_name, model_name, model_version, params, train_from, train_to, git_commit, round_id)
  SELECT %(team)s, 'last_4w_mean', 'naive_v1',
         jsonb_build_object('window_weeks', 4, 'cleaning', false),
         (date_trunc('week', r.as_of + 1) - interval '28 days')::date, (date_trunc('week', r.as_of + 1) - interval '1 day')::date,
         %(git_commit)s, r.round_id
  FROM r
  RETURNING run_id, train_from, train_to
), w AS (
  SELECT t.l1_id l1, date_trunc('week', o.created_at AT TIME ZONE 'Asia/Tashkent')::date wk,
         sum(oi.qty * oi.unit_price - oi.discount_amount) gmv,
         count(DISTINCT o.order_id) FILTER (WHERE oi.line_no = 1) n
  FROM raw.orders o JOIN raw.order_items oi USING (order_id)
  JOIN raw.products p USING (product_id)
  JOIN raw.category_tree t ON t.l2_id = p.l2_id AND t.valid_to IS NULL
  CROSS JOIN run
  WHERE NOT EXISTS (SELECT 1 FROM raw.order_status_events e WHERE e.order_id = o.order_id AND e.status = 'cancelled')
    AND (o.created_at AT TIME ZONE 'Asia/Tashkent')::date BETWEEN run.train_from AND run.train_to
  GROUP BY 1, 2
), b AS (SELECT l1, avg(gmv) g, avg(n) n FROM w GROUP BY 1)
INSERT INTO ml.category_week_forecast(run_id, l1_id, week_start, gmv_pred, orders_pred)
SELECT run.run_id, k.l1_id, k.week_start, b.g, b.n
FROM run, raw.test_keys k JOIN b ON b.l1 = k.l1_id
RETURNING run_id;
