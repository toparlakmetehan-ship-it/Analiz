import sys
sys.path.append('.')
import shutil
import datetime
from tjk_scraper.scraper import TJKScraper, get_db_connection
from tjk_scraper.analytics import run_full_tactical_and_pace_pipeline

print("--- [1] Dosya Devri (Rollover) ---")
shutil.copy('public/data/bulten_bugun.json', 'public/data/bulten_dun.json')
print("23.11.2026 bulten_dun.json yapıldı.")

shutil.copy('public/data/bulten_yarin.json', 'public/data/bulten_bugun.json')
print("24.11.2026 bulten_bugun.json yapıldı (Adana & Antalya).")

scraper = TJKScraper(db_path='data/tjk_yaris_arsiv.db')
target_date_25 = datetime.date(2026, 11, 25)

conn = get_db_connection('data/tjk_yaris_arsiv.db')

print("\n--- [2] 25.11.2026 Programı Çekiliyor ---")
p_res = scraper.scrape_program_for_date(conn, target_date_25, day_label="yarin")
print("Scrape 25.11 Sonuç:", p_res)

print("\n--- [3] Taktik ve Tempo Motoru Çalıştırılıyor ---")
run_full_tactical_and_pace_pipeline(conn, ['2026-11-24', '2026-11-25'])

print("\n--- [4] bulten_yarin.json Senkronize Ediliyor ---")
scraper.sync_bulten_json_from_db(conn, '2026-11-25', 'public/data/bulten_yarin.json')
scraper.sync_bulten_json_from_db(conn, '2026-11-24', 'public/data/bulten_bugun.json')
print("Tamamlandı!")
