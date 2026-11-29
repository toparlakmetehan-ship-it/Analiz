import sqlite3
import json

conn = sqlite3.connect('data/tjk_yaris_arsiv.db')
c = conn.cursor()

print("--- DISTINCT DATES IN accurace_race_cache ---")
c.execute("SELECT min(date_iso), max(date_iso), count(distinct date_iso), count(*) FROM accurace_race_cache")
print(c.fetchone())

print("\n--- SAMPLE ACCURACE ROW ---")
c.execute("SELECT date_iso, city_slug, race_no, payload_json FROM accurace_race_cache WHERE payload_json IS NOT NULL LIMIT 1")
row = c.fetchone()
if row:
    print(f"Date: {row[0]}, City: {row[1]}, Race: {row[2]}")
    try:
        p = json.loads(row[3])
        print("Payload keys:", list(p.keys()) if isinstance(p, dict) else len(p))
        if isinstance(p, dict):
            for k in list(p.keys())[:5]:
                print(f"  {k}: {str(p[k])[:100]}")
    except Exception as e:
        print("Payload parse error:", e)

print("\n--- DISTINCT DATES IN turev_kosu_tempolari ---")
c.execute("SELECT tarih, count(*) FROM turev_kosu_tempolari GROUP BY tarih ORDER BY tarih")
for r in c.fetchall():
    print(r)

print("\n--- DISTINCT DATES IN yaris_sonuclari ---")
c.execute("SELECT tarih, count(*) FROM yaris_sonuclari GROUP BY tarih ORDER BY tarih")
for r in c.fetchall():
    print(r)
