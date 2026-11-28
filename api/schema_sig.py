# api/schema_sig.py
"""
Prints a normalised fingerprint of the database schema (tables, columns, constraints, indexes).
Column ORDER is ignored. Run it against two databases and diff the output to see if they match:

    docker compose exec -T api python schema_sig.py > dev_schema.txt      # in the dev folder
    docker compose exec -T api python schema_sig.py > prod_schema.txt     # in the prod folder
    diff dev_schema.txt prod_schema.txt                                   # no output = identical

Read-only; it changes nothing.
"""
from sqlalchemy import text

from database import engine

with engine.connect() as c:
    tables = [r[0] for r in c.execute(text("select tablename from pg_tables where schemaname='public' order by 1"))]
    for t in tables:
        print(f"TABLE {t}")
        for r in c.execute(text(
                "select column_name, data_type, is_nullable, coalesce(column_default,'') "
                "from information_schema.columns where table_schema='public' and table_name=:t order by column_name"), {"t": t}):
            print(f"  col {r[0]} {r[1]} null={r[2]} default={r[3]}")
        for r in c.execute(text(
                "select conname, pg_get_constraintdef(oid) from pg_constraint "
                "where conrelid = ('public.'||:t)::regclass order by conname"), {"t": t}):
            print(f"  con {r[0]}: {r[1]}")
        for r in c.execute(text(
                "select indexname, indexdef from pg_indexes where schemaname='public' and tablename=:t order by indexname"), {"t": t}):
            print(f"  idx {r[0]}: {r[1]}")
