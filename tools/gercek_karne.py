"""
Gercek Model Karnesi (durust backtest)

Kosudan ONCE kaydedilmis tahminleri (public/data/tahmin_kayitlari/*.json, bkz. snapshot_predictions.js)
veritabanindaki resmi TJK sonuclariyla (yaris_sonuclari) karsilastirir. Hicbir deger elle girilmez;
sonucu olmayan kosu sayilmaz.

Olculenler:
  * Ayak bazinda: kazanan model siralamasinda kacinci? Top-1/2/3/4/5/6 isabet
  * Ayni olcumler AGF siralamasi ve ganyan favorisi icin (taban cizgisi). Model AGF'yi gecemiyorsa
    kupona bilgi katmiyor demektir.
  * Altili: her paket icin "her ayaga ilk N at" stratejisinin tutup tutmadigi ve maliyeti
    (model vs AGF).

Kullanim:
  python -X utf8 tools/gercek_karne.py            -> canli kayitlar, public/data/gercek_karne.json yazar
  python -X utf8 tools/gercek_karne.py --retro    -> data/retro_tahminler (sizinti riskli), sadece ekrana
"""
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RETRO = "--retro" in sys.argv
SNAP_DIR = ROOT / ("data/retro_tahminler" if RETRO else "public/data/tahmin_kayitlari")
DB = ROOT / "data" / "tjk_yaris_arsiv.db"
OUT = ROOT / "public" / "data" / "gercek_karne.json"
TOPS = [1, 2, 3, 4, 5, 6]


def norm(s):
    return (s or "").strip().casefold()


def load_winners():
    con = sqlite3.connect(DB)
    rows = con.execute(
        "SELECT tarih, sehir_adi, kosu_no, at_no FROM yaris_sonuclari WHERE sira = 1 AND at_no IS NOT NULL"
    ).fetchall()
    con.close()
    winners = defaultdict(set)  # olu basta birden fazla kazanan olabilir
    for tarih, sehir, kosu_no, at_no in rows:
        winners[(tarih, norm(sehir), int(kosu_no))].add(int(at_no))
    return winners


def rank_of(order, winner_set):
    for i, no in enumerate(order):
        if no in winner_set:
            return i + 1
    return None  # kazanan listede yok (kosmaz/ekleme) -> iskalama


def orders(rec):
    atlar = rec["atlar"]
    model = [a["no"] for a in sorted(atlar, key=lambda a: a["modelSira"])]
    agf = [a["no"] for a in sorted(atlar, key=lambda a: (-(a["agf"] or 0), a["no"]))]
    gny = [a["no"] for a in sorted(atlar, key=lambda a: (a["ganyan"] if a["ganyan"] else 1e9, a["no"]))]
    return {"model": model, "agf": agf, "ganyan": gny}


def pct(x, n):
    return round(100.0 * x / n, 1) if n else None


def main():
    winners = load_winners()
    snaps = sorted(SNAP_DIR.glob("*.json")) if SNAP_DIR.exists() else []
    races = []
    for f in snaps:
        store = json.loads(f.read_text(encoding="utf-8"))
        for key, rec in store.get("kosular", {}).items():
            w = winners.get((store["tarih"], norm(rec["sehir"]), int(rec["kosuNo"])))
            if not w:
                continue
            o = orders(rec)
            races.append({
                "tarih": store["tarih"], "sehir": rec["sehir"], "kosuNo": rec["kosuNo"],
                "atSayisi": rec["atSayisi"], "kazanan": sorted(w), "birimFiyat": rec.get("birimFiyat") or 1.0,
                "paketler": rec.get("altiliPaketleri", []), "modelVersiyon": rec.get("modelVersiyon"),
                "orders": o,
                "sira": {k: rank_of(v, w) for k, v in o.items()},
            })

    n = len(races)
    summary = {}
    for src in ("model", "agf", "ganyan"):
        summary[src] = {f"top{t}": pct(sum(1 for r in races if r["sira"][src] and r["sira"][src] <= t), n) for t in TOPS}
    model_better = sum(1 for r in races if (r["sira"]["model"] or 99) < (r["sira"]["agf"] or 99))
    agf_better = sum(1 for r in races if (r["sira"]["agf"] or 99) < (r["sira"]["model"] or 99))

    # Altili paketleri: (tarih, sehir, paketNo) -> {ayakNo: race}
    pk = defaultdict(dict)
    for r in races:
        for p in r["paketler"]:
            pk[(r["tarih"], r["sehir"], p["paketNo"])][p["ayakNo"]] = r
    altili = []
    for (tarih, sehir, pno), legs in sorted(pk.items()):
        if sorted(legs) != [1, 2, 3, 4, 5, 6]:
            continue  # sonucu/kaydi eksik ayak varsa degerlendirme
        legs = [legs[i] for i in range(1, 7)]
        row = {"tarih": tarih, "sehir": sehir, "paketNo": pno,
               "modelSiralari": [l["sira"]["model"] for l in legs],
               "agfSiralari": [l["sira"]["agf"] for l in legs], "strateji": {}}
        for src in ("model", "agf"):
            for N in range(1, 7):
                hit = all(l["sira"][src] and l["sira"][src] <= N for l in legs)
                combos = 1
                for l in legs:
                    combos *= min(N, l["atSayisi"])
                row["strateji"][f"{src}_top{N}"] = {"tuttu": hit, "maliyetTL": round(combos * legs[0]["birimFiyat"], 2)}
        altili.append(row)

    strat_summary = {}
    for src in ("model", "agf"):
        for N in range(1, 7):
            k = f"{src}_top{N}"
            hits = sum(1 for a in altili if a["strateji"][k]["tuttu"])
            cost = sum(a["strateji"][k]["maliyetTL"] for a in altili)
            strat_summary[k] = {"tutan": hits, "paket": len(altili), "toplamMaliyetTL": round(cost, 2)}

    result = {
        "aciklama": "Kosudan once kaydedilmis tahminlerin resmi TJK sonuclariyla karsilastirilmasi. Elle girilmis veri yoktur.",
        "sizintiRiski": RETRO,
        "guncellemeZamani": datetime.now().isoformat(timespec="seconds"),
        "kosuSayisi": n,
        "gunSayisi": len({r["tarih"] for r in races}),
        "ayakIsabet": summary,
        "modelVsAgf": {"modelDahaIyi": model_better, "agfDahaIyi": agf_better, "esit": n - model_better - agf_better},
        "altiliPaketSayisi": len(altili),
        "altiliStratejiOzeti": strat_summary,
        "altililar": altili,
        "kosular": [{k: v for k, v in r.items() if k not in ("orders", "paketler")} for r in races],
    }

    print(f"Gercek karne {'(RETRO - SIZINTI RISKLI)' if RETRO else ''}: {n} kosu, {result['gunSayisi']} gun, {len(altili)} altili paketi")
    if n:
        print(f"{'':8}" + "".join(f"{'top'+str(t):>8}" for t in TOPS))
        for src in ("model", "agf", "ganyan"):
            print(f"{src:8}" + "".join(f"{summary[src]['top'+str(t)]:>7}%" for t in TOPS))
        print(f"Kazanan model siralamasinda AGF'den daha yukarida: {model_better} | AGF daha yukarida: {agf_better} | esit: {n - model_better - agf_better}")
    if altili:
        print("Altili 'her ayaga ilk N' stratejisi (tutan/paket, toplam maliyet):")
        for N in range(1, 7):
            m, a = strat_summary[f"model_top{N}"], strat_summary[f"agf_top{N}"]
            print(f"  N={N}: model {m['tutan']}/{m['paket']} ({m['toplamMaliyetTL']:.0f} TL) | agf {a['tutan']}/{a['paket']} ({a['toplamMaliyetTL']:.0f} TL)")

    if not RETRO:
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
