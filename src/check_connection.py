"""Ulanish tekshiruvi: python -m src.check_connection  (credential chiqarmaydi)."""
from src.db import query_df

if __name__ == "__main__":
    print(query_df("select current_database() db, current_user usr, version() v").to_string(index=False))
    print(query_df("""
        select table_schema, table_name, column_name, data_type
        from information_schema.columns
        where table_schema in ('raw','sandbox','ml')
        order by table_schema, table_name, ordinal_position""").to_string(index=False))
