import json

with open('public/data/tutan_altililar.json', 'r', encoding='utf-8') as f:
    ta = json.load(f)

print('Özet istatistikler:', json.dumps(ta.get('ozetIstatistikler'), ensure_ascii=False, indent=2))
print('\nTutan kuponlar:')
for k in ta.get('tutanKuponlar', []):
    print(f"- {k.get('tarih')} | {k.get('sehir')} | İkramiye: {k.get('ikramiye')} ₺ | Kupon Tutarı: {k.get('kuponTutari')} ₺ | Bankolar: {k.get('bankolar')}")
