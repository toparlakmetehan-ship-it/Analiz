"""
Gercek DB Verilerinden Hiz Endeksi (Speed Rating) ve Jokey/Antrenor Performans Zenginlestirici.
data/tjk_yaris_arsiv.db icindeki gecmis_yarislar (26.000+ start) tablosunu kullanarak:
1) Pist + Mesafe medyan hizina gore her atin son 5 kosusunun kronometrik hiz endeksini (speed_rating: 35-98) hesaplar.
2) Her jokey ve antrenorun gercek kazanma/tabela oranini Bayesian duzeltmeli olarak hesaplar.
3) public/data/bulten_*.json dosyalarini gunceller.
"""
import json
import os
import sqlite3
import statistics
import glob

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
DB_PATH = os.path.join(ROOT_DIR, 'data', 'tjk_yaris_arsiv.db')


def norm_pist(p):
    p = (p or '').lower()
    if 'sentetik' in p:
        return 'sentetik'
    if 'çim' in p or 'cim' in p:
        return 'cim'
    return 'kum'


def norm_name(s):
    if not s:
        return ''
    tr_map = str.maketrans('çğıöşüÇĞİÖŞÜ', 'cgiosuCGIOSU')
    return ' '.join(s.translate(tr_map).upper().split())


def build_stats_from_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    # 1. Pist+Mesafe medyan hiz (m/sn)
    cur.execute("""
        SELECT pist_turu, mesafe, derece_saniye
        FROM gecmis_yarislar
        WHERE derece_saniye > 30 AND derece_saniye < 300 AND mesafe >= 800 AND mesafe <= 3200
    """)
    bucket_speeds = {}
    pist_speeds = {}
    for pist_raw, mesafe, sn in cur.fetchall():
        p = norm_pist(pist_raw)
        spd = mesafe / sn
        bucket_speeds.setdefault((p, int(mesafe)), []).append(spd)
        pist_speeds.setdefault(p, []).append(spd)

    median_bucket = {k: statistics.median(v) for k, v in bucket_speeds.items() if len(v) >= 5}
    median_pist = {k: statistics.median(v) for k, v in pist_speeds.items() if v}

    # 2. Jokey & Antrenor gercek oranlari (Bayesian duzeltmeli)
    cur.execute("""
        SELECT jokey_ad, antrenor_ad, sira
        FROM gecmis_yarislar
        WHERE sira IS NOT NULL AND sira > 0
    """)
    jockey_stats = {}
    trainer_stats = {}
    for j_ad, a_ad, sira in cur.fetchall():
        jn = norm_name(j_ad)
        if jn:
            st = jockey_stats.setdefault(jn, [0, 0, 0])  # runs, wins, top3
            st[0] += 1
            if sira == 1:
                st[1] += 1
            if sira <= 3:
                st[2] += 1
        an = norm_name(a_ad)
        if an:
            st = trainer_stats.setdefault(an, [0, 0, 0])
            st[0] += 1
            if sira == 1:
                st[1] += 1
            if sira <= 3:
                st[2] += 1

    jockey_rates = {}
    for jn, (runs, wins, top3) in jockey_stats.items():
        # Prior: %10 kazanma, %30 tabela (k=15 ornek agirligi)
        win_pct = round(((wins + 1.5) / (runs + 15.0)) * 100.0, 1)
        top3_pct = round(((top3 + 4.5) / (runs + 15.0)) * 100.0, 1)
        jockey_rates[jn] = {'win_pct': win_pct, 'top3_pct': top3_pct, 'runs': runs}

    trainer_rates = {}
    for an, (runs, wins, top3) in trainer_stats.items():
        win_pct = round(((wins + 1.5) / (runs + 15.0)) * 100.0, 1)
        trainer_rates[an] = {'win_pct': win_pct, 'runs': runs}

    # 3. At bazli son 5 gecerli kosunun speed_rating hesabi
    cur.execute("""
        SELECT a.at_adi, g.pist_turu, g.mesafe, g.derece_saniye, g.tarih
        FROM gecmis_yarislar g
        JOIN atlar a ON a.id = g.at_id
        WHERE g.derece_saniye > 30 AND g.derece_saniye < 300 AND g.mesafe >= 800 AND g.mesafe <= 3200
        ORDER BY substr(g.tarih,7,4)||substr(g.tarih,4,2)||substr(g.tarih,1,2) DESC
    """)
    horse_runs = {}
    for at_adi, pist_raw, mesafe, sn, tarih in cur.fetchall():
        hn = norm_name(at_adi)
        lst = horse_runs.setdefault(hn, [])
        if len(lst) >= 5:
            continue
        p = norm_pist(pist_raw)
        ref = median_bucket.get((p, int(mesafe))) or median_pist.get(p)
        if not ref:
            continue
        ratio = (mesafe / sn) / ref
        # 1.00 = 70 puan; her +%1 hiz = +8 puan
        rating = max(35.0, min(98.0, 70.0 + (ratio - 1.0) * 800.0))
        lst.append(rating)

    horse_speed = {}
    weights = [5, 4, 3, 2, 1]
    for hn, ratings in horse_runs.items():
        w = weights[:len(ratings)]
        avg_r = sum(r * wi for r, wi in zip(ratings, w)) / sum(w)
        horse_speed[hn] = int(round(avg_r))

    # 4. At bazli gercek islak / nemli / sulu / agir pist gecmisi (wetTrack)
    wet_keywords = ('nemli', 'ıslak', 'islak', 'sulu', 'yumuşak', 'yumusak', 'ağır', 'agir')
    cur.execute("""
        SELECT a.at_adi, g.pist_durumu, g.sira
        FROM gecmis_yarislar g
        JOIN atlar a ON a.id = g.at_id
        WHERE g.pist_durumu IS NOT NULL AND g.pist_durumu != '' AND g.sira IS NOT NULL AND g.sira > 0
    """)
    wet_counts = {}
    for at_adi, pd, sira in cur.fetchall():
        pdl = (pd or '').lower()
        if not any(kw in pdl for kw in wet_keywords):
            continue
        hn = norm_name(at_adi)
        st = wet_counts.setdefault(hn, [0, 0, 0])  # runs, wins, top3
        st[0] += 1
        if sira == 1:
            st[1] += 1
        if sira <= 3:
            st[2] += 1

    wet_stats = {}
    for hn, (runs, wins, top3) in wet_counts.items():
        is_monster = (runs >= 2 and (wins >= 1 or (top3 / runs) >= 0.5))
        is_hater = (runs >= 3 and top3 == 0)
        wet_stats[hn] = {
            'runs': runs,
            'wins': wins,
            'top3': top3,
            'isMudMonster': is_monster,
            'isMudHater': is_hater
        }

    conn.close()
    return horse_speed, jockey_rates, trainer_rates, wet_stats


def enrich_file(path, horse_speed, jockey_rates, trainer_rates, wet_stats):
    if not os.path.exists(path):
        return 0
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    updated = 0
    for hip in data.get('hipodromlar', []):
        for kosu in hip.get('kosular', []):
            for at in kosu.get('atlar', []):
                hn = norm_name(at.get('isim'))
                jn = norm_name(at.get('jokey'))
                an = norm_name(at.get('antrenor'))
                if hn in horse_speed:
                    at['speed_rating'] = horse_speed[hn]
                    updated += 1
                if jn in jockey_rates:
                    at['jokey_kazanma_orani'] = jockey_rates[jn]['win_pct']
                    at['jokey_tabela_orani'] = jockey_rates[jn]['top3_pct']
                if an in trainer_rates:
                    at['antrenor_kazanma_orani'] = trainer_rates[an]['win_pct']
                if hn in wet_stats:
                    at['wetTrack'] = wet_stats[hn]
                # pist_aptitude_analizi synStats/dirtStats/turfStats eksik olmasin
                apt = at.get('pist_aptitude_analizi')
                if apt and isinstance(apt, dict):
                    for stat_key in ('synStats', 'dirtStats', 'turfStats'):
                        if not apt.get(stat_key) or not isinstance(apt[stat_key].get('runs'), (int, float)):
                            apt.setdefault(stat_key, {'runs': 0, 'wins': 0, 'top4': 0})
                            if not isinstance(apt[stat_key].get('runs'), (int, float)):
                                apt[stat_key]['runs'] = 0
                            apt[stat_key].setdefault('wins', 0)
                            apt[stat_key].setdefault('top4', 0)
                # isYoungHorse fix: 3+ geçmiş koşusu olan at genç sayılamaz
                if at.get('isYoungHorse'):
                    son_yar = str(at.get('son_yarislar') or '')
                    toplam = at.get('toplam_kosu')
                    # Format: '473242' gibi her karakter 1 koşu (sıra no)
                    # veya '|' ile ayrılmış veya newline ile ayrılmış
                    if '|' in son_yar:
                        past_count = len([x for x in son_yar.split('|') if x.strip()])
                    elif '\n' in son_yar:
                        past_count = len([ln for ln in son_yar.strip().splitlines() if ln.strip()])
                    else:
                        # Her rakam/karakter bir koşu (örn: '473242')
                        past_count = len(son_yar.strip())
                    if toplam is not None:
                        past_count = max(past_count, int(toplam))
                    if past_count >= 3:
                        at['isYoungHorse'] = False

    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return updated


def main():
    horse_speed, jockey_rates, trainer_rates, wet_stats = build_stats_from_db()
    print(f"DB Analizi: {len(horse_speed)} at hiz endeksi, {len(jockey_rates)} jokey, {len(trainer_rates)} antrenor, {len(wet_stats)} islak pist kaydi hesaplandi.")
    targets = [
        os.path.join(ROOT_DIR, 'public', 'data', 'bulten_bugun.json'),
        os.path.join(ROOT_DIR, 'public', 'data', 'bulten_yarin.json'),
        os.path.join(ROOT_DIR, 'public', 'data', 'bulten_dun.json'),
    ]
    # Arsiv bultenlerini de zenginlestir (scorecard dogru olcsun)
    targets.extend(sorted(glob.glob(os.path.join(ROOT_DIR, 'public', 'data', 'bulten_2026_11_*.json'))))
    for t in targets:
        cnt = enrich_file(t, horse_speed, jockey_rates, trainer_rates, wet_stats)
        print(f"  {os.path.basename(t)}: {cnt} at speed_rating ile guncellendi.")


if __name__ == '__main__':
    main()
