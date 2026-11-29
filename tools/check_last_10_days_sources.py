import sqlite3
import json
import os

target_dates = [
    '2026-11-14',
    '2026-11-15',
    '2026-11-16',
    '2026-11-17',
    '2026-11-18',
    '2026-11-19',
    '2026-11-20',
    '2026-11-21',
    '2026-11-22',
    '2026-11-23'
]

conn = sqlite3.connect('data/tjk_yaris_arsiv.db')
c = conn.cursor()

# Check backtest_archive
ba_dates = {}
if os.path.exists('public/data/backtest_archive.json'):
    with open('public/data/backtest_archive.json', 'r', encoding='utf-8') as f:
        ba_data = json.load(f)
        for d in target_dates:
            if d in ba_data:
                ba_dates[d] = len(ba_data[d].get('karsilastirmalar', []))

print("Backtest Archive counts per date:")
for d in target_dates:
    print(f"  {d}: {ba_dates.get(d, 0)} races")

print("\nyaris_sonuclari counts per date in DB:")
for d in target_dates:
    c.execute("SELECT count(*), count(distinct kosu_no), count(distinct sehir_adi) FROM yaris_sonuclari WHERE tarih=?", (d,))
    cnt, kosu_cnt, sehir_cnt = c.fetchone()
    print(f"  {d}: {cnt} horse-results, {kosu_cnt} races, {sehir_cnt} cities")

print("\nturev_kosu_tempolari counts per date in DB:")
for d in target_dates:
    c.execute("SELECT count(*) FROM turev_kosu_tempolari WHERE tarih=?", (d,))
    print(f"  {d}: {c.fetchone()[0]} predicted tempo races")
