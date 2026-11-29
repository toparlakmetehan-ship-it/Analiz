import sys
import os
sys.path.insert(0, os.path.abspath('.'))

from datetime import date, timedelta
from tjk_scraper.scraper import TJKScraper
import sqlite3

scraper = TJKScraper(db_path='data/tjk_yaris_arsiv.db')
conn = sqlite3.connect('data/tjk_yaris_arsiv.db')
c = conn.cursor()

dates_to_check = [date(2026, 11, d) for d in range(14, 24)]

for d in dates_to_check:
    iso = d.strftime('%Y-%m-%d')
    c.execute("SELECT count(*) FROM yaris_sonuclari WHERE tarih=?", (iso,))
    cnt = c.fetchone()[0]
    print(f"Checking {iso}: currently {cnt} results in DB")
    if cnt == 0:
        print(f"  --> Fetching official results for {iso}...")
        try:
            res = scraper.scrape_and_save_race_results(d)
            print(f"  Result: {res}")
        except Exception as e:
            print(f"  Error fetching {iso}: {e}")
    else:
        print(f"  Already populated ({cnt} rows).")
