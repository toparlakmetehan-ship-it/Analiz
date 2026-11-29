import requests
from bs4 import BeautifulSoup
import json

headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
url = 'https://www.tjk.org/TR/YarisSever/Info/Sehir/GunlukYarisSonuclari?SehirId=3&QueryParameter_Tarih=23%2F11%2F2026&SehirAdi=Bursa'
r = requests.get(url, headers=headers, timeout=10)
soup = BeautifulSoup(r.text, 'html.parser')

print('Status code:', r.status_code)
tables = soup.find_all('table')
print(f'Total tables: {len(tables)}')

results_by_race = {}

# Check for gunlukYarisSonuclariTable or tablesorter
for t in tables:
    rows = t.find_all('tr')
    # Find which race this is
    prev = t.find_previous(['h3', 'h4', 'div', 'span'])
    prev_txt = prev.get_text(strip=True) if prev else ''
    
    first_few = []
    for row in rows[1:6]:
        cells = [c.get_text(strip=True) for c in row.find_all(['td', 'th'])]
        if len(cells) >= 3:
            first_few.append(cells[:5])
    if first_few:
        print(f"Table header/prev: {prev_txt[:40]}")
        for f in first_few[:3]:
            print("   ", f)

