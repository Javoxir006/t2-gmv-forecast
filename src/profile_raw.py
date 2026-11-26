"""raw jadvallar profili: qator soni, NULL ulushi, sana oralig'i -> sandbox.mj_audit_profile."""
import pandas as pd
from src.db import query_df, cursor

TABLES = ["orders", "order_items", "order_status_events", "products", "categories_l1", "categories_l2",
          "category_tree", "customers", "fx_rates", "holidays", "marketing_calendar", "test_keys"]


def profile() -> pd.DataFrame:
    cols = query_df("""select table_name, column_name, data_type from information_schema.columns
                       where table_schema='raw' order by table_name, ordinal_position""")
    out = []
    for t in TABLES:
        c = cols[cols.table_name == t]
        parts = ["count(*) n"]
        for _, r in c.iterrows():
            cn = r.column_name
            parts.append(f'avg(("{cn}" is null)::int) "null__{cn}"')
            if r.data_type in ("date", "timestamp with time zone", "timestamp without time zone", "integer", "bigint", "numeric"):
                expr = f'"{cn}" at time zone \'Asia/Tashkent\'' if "with time zone" in r.data_type else f'"{cn}"'
                parts.append(f'min({expr})::text "min__{cn}"')
                parts.append(f'max({expr})::text "max__{cn}"')
            if r.data_type == "text":
                parts.append(f'count(distinct "{cn}") "nd__{cn}"')
        row = query_df(f"select {', '.join(parts)} from raw.{t}").iloc[0]
        for _, r in c.iterrows():
            cn = r.column_name
            out.append(dict(table_name=t, column_name=cn, data_type=r.data_type, n_rows=int(row.n),
                            null_share=float(row[f"null__{cn}"] or 0),
                            min_val=row.get(f"min__{cn}"), max_val=row.get(f"max__{cn}"),
                            n_distinct=row.get(f"nd__{cn}")))
    return pd.DataFrame(out)


if __name__ == "__main__":
    df = profile()
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 200)
    print(df.to_string(index=False))
    with cursor(commit=True) as cur:
        cur.execute("""drop table if exists sandbox.mj_audit_profile;
            create table sandbox.mj_audit_profile(table_name text, column_name text, data_type text, n_rows bigint,
              null_share float8, min_val text, max_val text, n_distinct bigint)""")
        from psycopg2.extras import execute_values
        execute_values(cur, "insert into sandbox.mj_audit_profile values %s",
                       [tuple(None if pd.isna(v) else (int(v) if k == "n_distinct" else v) for k, v in r.items())
                        for r in df.to_dict("records")])
    print("saved sandbox.mj_audit_profile")
