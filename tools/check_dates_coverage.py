import sqlite3
import json
import os
import glob

conn = sqlite3.connect('data/tjk_yaris_arsiv.db')
c = conn.cursor()

print("=== CHECKING ALL DATES IN DB ===")
c.execute("SELECT DISTINCT tarih FROM kosular ORDER BY tarih")
kosular_dates = [r[0] for r in c.fetchall()]
print("kosular dates:", kosular_dates)

c.execute("SELECT DISTINCT tarih FROM yaris_sonuclari ORDER BY tarih")
ys_dates = [r[0] for r in c.fetchall()]
print("yaris_sonuclari dates:", ys_dates)

c.execute("SELECT DISTINCT date_iso FROM accurace_race_cache ORDER BY date_iso DESC LIMIT 20")
acc_dates = [r[0] for r in c.fetchall()]
print("accurace recent dates:", acc_dates)

c.execute("SELECT DISTINCT tarih FROM turev_kosu_tempolari ORDER BY tarih")
tempo_dates = [r[0] for r in c.fetchall()]
print("turev_kosu_tempolari dates:", tempo_dates)

print("\n=== CHECKING BULTEN FILES ===")
bulten_files = glob.glob('public/data/bulten_*.json')
for bf in bulten_files:
    print(bf, os.path.getsize(bf))

print("\n=== CHECKING BACKTEST ARCHIVE DATES ===")
if os.path.exists('public/data/backtest_archive.json'):
    with open('public/data/backtest_archive.json', 'r', encoding='utf-8') as f:
        ba = json.load(f)
        print("backtest_archive dates:", sorted(list(ba.keys())))
