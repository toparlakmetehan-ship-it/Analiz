import json

with open('public/data/bulten_bugun.json', 'r', encoding='utf-8') as f:
    d = json.load(f)

bursa = next(h for h in d['hipodromlar'] if 'Bursa' in h.get('sehir', ''))

for k in bursa['kosular'][:6]:
    k_no = k['kosu_no']
    print(f"\n=== KOŞU {k_no} ({k.get('mesafe')}m {k.get('pist')} - {k.get('grup_sinifi')}) ===")
    for h in k['atlar']:
        print(f"   #{h['no']} {h['isim']} | Jokey: {h.get('jokey')} | HP: {h.get('handikap_puani')} | Stil: {h.get('kosu_stili')} | Kilo: {h.get('siklet')} | Son: {h.get('son_yarislar')}")
