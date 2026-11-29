import sqlite3
import json

conn = sqlite3.connect('data/tjk_yaris_arsiv.db')
c = conn.cursor()
c.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = [row[0] for row in c.fetchall()]
print('Tables in DB:', tables)

for t in tables:
    c.execute(f"PRAGMA table_info({t})")
    cols = [col[1] for col in c.fetchall()]
    c.execute(f"SELECT count(*) FROM {t}")
    cnt = c.fetchone()[0]
    print(f"\nTable {t} ({cnt} rows), Columns: {cols[:8]}...")
    if 'tarih' in cols:
        c.execute(f"SELECT min(tarih), max(tarih) FROM {t}")
        print(f"  Tarih range in {t}: {c.fetchone()}")
