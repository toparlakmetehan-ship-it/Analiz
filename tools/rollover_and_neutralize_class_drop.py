import json
import os
import shutil

# 1. Update sinif_analizi inside a data object
def neutralize_sinif_analizi(data):
    count = 0
    for hip in data.get("hipodromlar", []):
        for kosu in hip.get("kosular", []):
            for at in kosu.get("atlar", []):
                sa = at.get("sinif_analizi")
                if sa:
                    sa["class_bonus"] = 0.0
                    tg = sa.get("en_ust_grup", "Grup")
                    t5 = sa.get("grup_tabela_sayisi", 0)
                    runs = sa.get("ust_grup_sayisi", 1)
                    if sa.get("sinif_dususu"):
                        sa["badge"] = f"💎 ÜST GRUP TECRÜBELİ ({tg} Koşmuş · Puan Nötr)"
                    else:
                        sa["badge"] = f"💎 ÜST GRUP DENEYİMİ ({tg} Yarışçısı · Puan Nötr)"
                    sa["aciklama"] = f"Safkan geçmişte {runs} kez elit açık/grup koşularda boy göstermiştir ({t5} kez ilk 5'te bitirdi). Kural gereği üst grupta koşmuş olmak tek başına puan avantajı sağlamaz; safkanın gerçek form ve tabela performansı esas alınır (Puan Nötr)."
                    count += 1
    return count

print("=== STEP 1: DATE ROLLOVER FOR 25 NOV 2026 ===")
# 24 Nov (Adana & Antalya) moves to bulten_dun.json
with open('public/data/bulten_bugun.json', 'r', encoding='utf-8') as f:
    bulten_24 = json.load(f)

bulten_24["seciliGun"] = "dun"
n_dun = neutralize_sinif_analizi(bulten_24)
with open('public/data/bulten_dun.json', 'w', encoding='utf-8') as f:
    json.dump(bulten_24, f, ensure_ascii=False, indent=2)
print(f"bulten_dun.json updated to 24.11.2026 ({n_dun} horses neutralized)")

# 25 Nov (Elazığ & İstanbul) moves to bulten_bugun.json
with open('public/data/bulten_yarin.json', 'r', encoding='utf-8') as f:
    bulten_25 = json.load(f)

bulten_25["seciliGun"] = "bugun"
n_bugun = neutralize_sinif_analizi(bulten_25)
with open('public/data/bulten_bugun.json', 'w', encoding='utf-8') as f:
    json.dump(bulten_25, f, ensure_ascii=False, indent=2)
print(f"bulten_bugun.json updated to 25.11.2026 ({n_bugun} horses neutralized)")

# Also neutralize bulten_yarin.json
with open('public/data/bulten_yarin.json', 'r', encoding='utf-8') as f:
    bulten_yarin = json.load(f)
n_yarin = neutralize_sinif_analizi(bulten_yarin)
with open('public/data/bulten_yarin.json', 'w', encoding='utf-8') as f:
    json.dump(bulten_yarin, f, ensure_ascii=False, indent=2)
print(f"bulten_yarin.json neutralized ({n_yarin} horses)")
