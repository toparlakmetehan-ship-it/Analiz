"""
Olasilik Motoru + Akilli Altili Kuponu

1) OLASILIK: Her kosu icin her atin kazanma olasiligi.
   AGF varsa (yaris gunu):  p_i ~ exp( a * log(pAGF_i) + b * z_i )
   AGF yoksa (bir gun once): p_i ~ exp( c * z_i )
   pAGF_i : AGF yuzdesi (yoksa ganyan'dan 1/ganyan), normalize
   z_i    : modelin royalScore'unun kosu ici standartlastirilmis hali
   a, b, c gercek sonuclardan en yuksek olabilirlikle ogrenilir ve a=1, b=0, c=0.5 onsel degerine
   dogru cekilir (az veride asiri uyumu engeller). b=0 demek "model AGF'ye bilgi katmiyor" demektir.

2) KUPON: Butce sabitken altiliyi tutturma olasiligini (ayaklarin kapsanan olasiliklarinin
   carpimi) en cok artiran ati, maliyet artisina gore secerek tek tek ekler (acgozlu optimizasyon).
   Net ayakta tek at, belirsiz ayakta cok at oynanir.

Kullanim:
  python -X utf8 tools/olasilik_kupon.py            -> parametreleri ogrenir, bugun/yarin icin
                                                      public/data/akilli_kupon.json yazar
  python -X utf8 tools/olasilik_kupon.py --retro    -> parametreleri retro (sizinti riskli) veride
                                                      de ogrenip ekrana yazar (dosya yazmaz)
"""
import json
import math
import sqlite3
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SNAP_DIR = ROOT / "public" / "data" / "tahmin_kayitlari"
RETRO_DIR = ROOT / "data" / "retro_tahminler"
DB = ROOT / "data" / "tjk_yaris_arsiv.db"
OUT = ROOT / "public" / "data" / "akilli_kupon.json"

# Baslangic (onsel) degerleri: 16-20.11 retro verisinden (45 kosu) ogrenildi. Bu bultenler kosudan sonra
# yeniden uretilmis olabilecegi icin canli veri biriktikce (PRIOR_STRENGTH'i asan kosu sayisinda) ogrenilen
# degerler bunlarin yerini alir. Retro: log-loss sadece AGF 2.277 -> AGF+model 2.236.
PRIOR = {"a": 0.92, "b": 0.14, "c": 0.52}
PRIOR_STRENGTH = 30.0   # onsele cekme gucu (kosu sayisi cinsinden kabaca)
BUTCELER = [100, 250, 500, 1000, 2500]
MIN_P = 0.003


def norm(s):
    return (s or "").strip().casefold()


# ── Veri ────────────────────────────────────────────────────────────────
def load_winners():
    con = sqlite3.connect(DB)
    rows = con.execute(
        "SELECT tarih, sehir_adi, kosu_no, at_no FROM yaris_sonuclari WHERE sira = 1 AND at_no IS NOT NULL"
    ).fetchall()
    con.close()
    w = defaultdict(set)
    for t, s, k, a in rows:
        w[(t, norm(s), int(k))].add(int(a))
    return w


def load_snapshots(directory):
    out = []
    for f in sorted(Path(directory).glob("*.json")) if Path(directory).exists() else []:
        store = json.loads(f.read_text(encoding="utf-8"))
        for rec in store.get("kosular", {}).values():
            out.append((store["tarih"], rec))
    return out


def labelled(snaps, winners):
    """Sonucu belli kosular: (tarih, rec, kazanan_set)"""
    res = []
    for tarih, rec in snaps:
        w = winners.get((tarih, norm(rec["sehir"]), int(rec["kosuNo"])))
        if w and any(a["no"] in w for a in rec["atlar"]):
            res.append((tarih, rec, w))
    return res


# ── Ozellikler ve olasilik ──────────────────────────────────────────────
def features(rec):
    atlar = rec["atlar"]
    sc = [a.get("royalScore") for a in atlar]
    vals = [s for s in sc if isinstance(s, (int, float))]
    mu = sum(vals) / len(vals) if vals else 0.0
    sd = math.sqrt(sum((s - mu) ** 2 for s in vals) / len(vals)) if len(vals) > 1 else 0.0
    z = [((s - mu) / sd if sd > 0 and isinstance(s, (int, float)) else 0.0) for s in sc]

    agf = [a.get("agf") or 0 for a in atlar]
    gny = [a.get("ganyan") or 0 for a in atlar]
    market = None
    if sum(agf) >= 50:  # AGF yayinlanmis
        market = [max(x, 0.0) for x in agf]
    elif sum(1 for g in gny if g > 1) >= len(atlar) * 0.6:
        market = [1.0 / g if g > 1 else 0.0 for g in gny]
    if market is not None:
        tot = sum(market)
        market = [max(m / tot, MIN_P) for m in market]
        tot = sum(market)
        market = [m / tot for m in market]
    return z, market


def softmax(xs):
    m = max(xs)
    e = [math.exp(x - m) for x in xs]
    t = sum(e)
    return [v / t for v in e]


def probs(rec, params):
    z, market = features(rec)
    if market is not None:
        u = [params["a"] * math.log(m) + params["b"] * zi for m, zi in zip(market, z)]
        kaynak = "AGF+model"
    else:
        u = [params["c"] * zi for zi in z]
        kaynak = "model"
    return softmax(u), kaynak


# ── Ogrenme (penalize edilmis en buyuk olabilirlik, basit izgara + inceltme) ──
def fit(samples):
    with_m = [(features(r), w, r) for _, r, w in samples]
    m_set = [(z, m, [a["no"] in w for a in r["atlar"]]) for (z, m), w, r in with_m if m is not None]
    all_set = [(z, [a["no"] in w for a in r["atlar"]]) for (z, m), w, r in with_m]

    def ll_m(a, b):
        s = 0.0
        for z, m, win in m_set:
            p = softmax([a * math.log(mi) + b * zi for mi, zi in zip(m, z)])
            s += math.log(max(sum(pi for pi, wi in zip(p, win) if wi), 1e-9))
        return s - PRIOR_STRENGTH * ((a - PRIOR["a"]) ** 2 + (b - PRIOR["b"]) ** 2)

    def ll_c(c):
        s = 0.0
        for z, win in all_set:
            p = softmax([c * zi for zi in z])
            s += math.log(max(sum(pi for pi, wi in zip(p, win) if wi), 1e-9))
        return s - PRIOR_STRENGTH * (c - PRIOR["c"]) ** 2

    def grid_min(f, ranges, steps=3):
        best = None
        rng = [list(r) for r in ranges]
        for _ in range(steps):
            pts = [[lo + (hi - lo) * i / 20 for i in range(21)] for lo, hi in rng]
            cands = [(x,) for x in pts[0]] if len(pts) == 1 else [(x, y) for x in pts[0] for y in pts[1]]
            best = max(cands, key=lambda c: f(*c))
            rng = [(v - (hi - lo) / 10, v + (hi - lo) / 10) for v, (lo, hi) in zip(best, rng)]
        return best

    a, b = grid_min(ll_m, [(0.3, 1.7), (-1.0, 1.0)]) if m_set else (PRIOR["a"], PRIOR["b"])
    (c,) = grid_min(ll_c, [(0.0, 2.0)]) if all_set else (PRIOR["c"],)

    def logloss_market_only():
        s = 0.0
        for z, m, win in m_set:
            s += math.log(max(sum(pi for pi, wi in zip(m, win) if wi), 1e-9))
        return -s / len(m_set) if m_set else None

    def logloss(a_, b_):
        if not m_set:
            return None
        s = 0.0
        for z, m, win in m_set:
            p = softmax([a_ * math.log(mi) + b_ * zi for mi, zi in zip(m, z)])
            s += math.log(max(sum(pi for pi, wi in zip(p, win) if wi), 1e-9))
        return -s / len(m_set)

    return {
        "a": round(a, 3), "b": round(b, 3), "c": round(c, 3),
        "agfliKosu": len(m_set), "toplamKosu": len(all_set),
        "logLossSadeceAgf": round(logloss_market_only(), 4) if m_set else None,
        "logLossAgfModel": round(logloss(a, b), 4) if m_set else None,
        "ogrenmeZamani": datetime.now().isoformat(timespec="seconds"),
    }


# ── Kupon optimizasyonu ─────────────────────────────────────────────────
def optimize(legs, budget, unit):
    """legs: her ayak icin [(at_no, p), ...] (p azalan). Doner: secimler, maliyet, tutma olasiligi."""
    legs = [sorted(l, key=lambda x: -x[1]) for l in legs]
    n = [1] * len(legs)
    cover = [l[0][1] for l in legs]
    cost = lambda nn: math.prod(nn) * unit
    while True:
        best, best_ratio = None, 0.0
        for i, l in enumerate(legs):
            if n[i] >= len(l):
                continue
            nn = n[:]
            nn[i] += 1
            if cost(nn) > budget:
                continue
            gain = math.log((cover[i] + l[n[i]][1]) / cover[i])
            ratio = gain / math.log(nn[i] / n[i])
            if ratio > best_ratio:
                best, best_ratio = i, ratio
        if best is None:
            break
        cover[best] += legs[best][n[best]][1]
        n[best] += 1
    secim = [[no for no, _ in l[:k]] for l, k in zip(legs, n)]
    return secim, round(cost(n), 2), math.prod(cover)


def packages(snaps):
    """(tarih, sehir, paketNo) -> {ayakNo: rec}"""
    pk = defaultdict(dict)
    for tarih, rec in snaps:
        for p in rec.get("altiliPaketleri", []):
            pk[(tarih, rec["sehir"], p["paketNo"])][p["ayakNo"]] = rec
    return {k: [v[i] for i in range(1, 7)] for k, v in pk.items() if sorted(v) == [1, 2, 3, 4, 5, 6]}


def clean(rec):
    """Ayni at iki kez listelenmisse tekini birakir. Farkli atlar ayni numaradaysa veri hatasi doner."""
    seen, atlar = set(), []
    for a in rec["atlar"]:
        key = (a["no"], norm(a.get("isim")))
        if key not in seen:
            seen.add(key)
            atlar.append(a)
    nums = [a["no"] for a in atlar]
    conflict = sorted({n for n in nums if nums.count(n) > 1})
    return {**rec, "atlar": atlar}, conflict


def build_coupons(pkgs, params):
    out = []
    for (tarih, sehir, pno), legs in sorted(pkgs.items()):
        cleaned = [clean(r) for r in legs]
        hatalar = [f"{r['kosuNo']}. koşuda farklı atlar aynı numarada: {c}" for (r, c) in cleaned if c]
        if hatalar:
            out.append({"tarih": tarih, "sehir": sehir, "paketNo": pno, "kosular": [r["kosuNo"] for r in legs],
                        "veriHatasi": hatalar, "kuponlar": []})
            continue
        legs = [r for r, _ in cleaned]
        leg_probs, kaynaklar = [], []
        for rec in legs:
            p, src = probs(rec, params)
            leg_probs.append(sorted(zip([a["no"] for a in rec["atlar"]], p), key=lambda x: -x[1]))
            kaynaklar.append(src)
        unit = legs[0].get("birimFiyat") or 1.0
        kuponlar = []
        for B in BUTCELER:
            secim, maliyet, ptut = optimize(leg_probs, B, unit)
            kuponlar.append({"butceTL": B, "maliyetTL": maliyet, "tutmaOlasiligi": round(ptut, 5), "ayaklar": secim})
        out.append({
            "tarih": tarih, "sehir": sehir, "paketNo": pno,
            "kosular": [r["kosuNo"] for r in legs],
            "olasilikKaynagi": kaynaklar,
            "ayakOlasiliklari": [[{"no": no, "p": round(p, 4)} for no, p in lp[:8]] for lp in leg_probs],
            "kuponlar": kuponlar,
        })
    return out


def main():
    winners = load_winners()
    live = load_snapshots(SNAP_DIR)
    train = labelled(live, winners)
    if "--retro" in sys.argv:
        retro = labelled(load_snapshots(RETRO_DIR), winners)
        pr = fit(retro)
        print("RETRO (sizinti riskli) ogrenme:", json.dumps(pr, ensure_ascii=False))
        print("  log-loss: sadece AGF", pr["logLossSadeceAgf"], "| AGF+model", pr["logLossAgfModel"], "(dusuk = iyi)")
    params = fit(train)
    print("Canli ogrenme:", json.dumps(params, ensure_ascii=False))

    today = date.today().isoformat()
    upcoming = [(t, r) for t, r in live if t >= today]
    kup = build_coupons(packages(upcoming), params)
    if "--retro" not in sys.argv:
        OUT.write_text(json.dumps({
            "aciklama": "Olasilik motoru (AGF + model) ve butceye gore tutma olasiligini en yukseltan altili kuponlari. Garanti degildir.",
            "guncellemeZamani": datetime.now().isoformat(timespec="seconds"),
            "parametreler": params,
            "paketler": kup,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
    for p in kup:
        if p.get("veriHatasi"):
            print(f"{p['tarih']} {p['sehir']} {p['paketNo']}. altili | KUPON YOK, veri hatasi: {'; '.join(p['veriHatasi'])}")
            continue
        k = next(x for x in p["kuponlar"] if x["butceTL"] == 500)
        print(f"{p['tarih']} {p['sehir']} {p['paketNo']}. altili | 500 TL: {k['maliyetTL']} TL, tutma ~%{100*k['tutmaOlasiligi']:.1f} | "
              + " / ".join(",".join(map(str, a)) for a in k["ayaklar"]))


if __name__ == "__main__":
    main()
