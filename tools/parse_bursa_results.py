import json
from bs4 import BeautifulSoup

import os

html_path = 'bursa_city_results.html'
if not os.path.exists(html_path):
    html_path = r'C:\Users\DELL\Desktop\METEHAN\bursa_city_results.html'

with open(html_path, 'r', encoding='utf-8', errors='ignore') as f:
    soup = BeautifulSoup(f.read(), 'html.parser')

with open('public/data/bulten_bugun.json', 'r', encoding='utf-8') as f:
    bulten = json.load(f)

# Find Bursa in bulten
bursa_bulten = next((h for h in bulten['hipodromlar'] if 'Bursa' in h.get('sehir', '') or 'Bursa' in h.get('isim', '')), None)

print("=== BURSA 23.11.2026 RESMİ YARIŞ SONUÇLARI VE MODEL KIYASLAMASI ===")

tables = soup.find_all('table')

race_count = 0
for t in tables:
    rows = t.find_all('tr')
    if len(rows) < 2:
        continue
    # check header for 'At İsmi' or 'Sıra'
    headers = [th.get_text(strip=True) for th in rows[0].find_all(['th', 'td'])]
    if not any('At İsmi' in h for h in headers):
        continue
    
    race_count += 1
    # Find race title
    prev = t.find_previous(['h3', 'h4', 'div'])
    race_title = prev.get_text(strip=True) if prev else f"{race_count}. Koşu"
    
    finishing_order = []
    for r in rows[1:]:
        cols = [td.get_text(strip=True) for td in r.find_all('td')]
        if len(cols) >= 6:
            sira = cols[0]
            at_adi = cols[1]
            jokey = cols[3] if len(cols) > 3 else ''
            derece = cols[4] if len(cols) > 4 else ''
            ganyan = cols[5] if len(cols) > 5 else ''
            finishing_order.append({
                'sira': sira,
                'at_adi': at_adi,
                'jokey': jokey,
                'derece': derece,
                'ganyan': ganyan
            })
    
    if finishing_order:
        print(f"\n🏁 {race_title[:50]}")
        # Top 4 finishers
        for f in finishing_order[:4]:
            print(f"   {f['sira']}. {f['at_adi']} (Ganyan: {f['ganyan']})")
        
        # Now compare with model predictions for this race
        if bursa_bulten and race_count <= len(bursa_bulten['kosular']):
            b_race = bursa_bulten['kosular'][race_count - 1]
            horses = sorted(b_race['atlar'], key=lambda x: (x.get('handikap_puani') or 0), reverse=True)
            print("   --- Model Puan Sıralaması (İlk 3 At):")
            for h in horses[:3]:
                print(f"      #{h['no']} {h['isim']} - HP: {h.get('handikap_puani')}, Stil: {h.get('kosu_stili')}, AGF: {h.get('agf_orani')}%")
