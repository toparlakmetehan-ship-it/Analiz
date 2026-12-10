"""
Gercek DB Verilerinden v55 Zenginlestirici:
data/tjk_yaris_arsiv.db icindeki gecmis_yarislar (40.000+ start) tablosunu kullanarak:
1) Pist + Mesafe medyan hizina gore her atin son 5 kosusunun kronometrik hiz endeksini (speed_rating: 35-98) hesaplar.
2) Her jokey ve antrenorun gercek kazanma & tabela oranini Bayesian duzeltmeli hesaplar.
3) Her atin gercek Nemli/Islak/Sulu/Agir pist gecmisini (wetTrack) hesaplar.
4) Jokey Terfisi (jokey_upgrade): Bugunku jokeyin Bayesian kazanma oranini atin son kosusundaki jokeyle kiyaslar.
5) Ayni Mesafe Bandi (+-200m) gercek performansini (mesafe_bandi_stats) hesaplar.
6) Mukerrer kosu temizligi + isYoungHorse + pist_aptitude_analizi sozlesme duzeltmeleri yapar.
"""
import json
import os
import sqlite3
import statistics
import glob
from collections import defaultdict
from self_learn_weights import (
    build_galop_index,
    score_galop_for_race,
    build_closing_sprint_index,
    score_closing_sprint,
    build_pedigree_index,
    score_pedigree_db,
    detect_equipment_change,
    build_elo_timeline,
    compute_elo_ratings,
    elo_to_score,
    build_early_pace_and_unlucky_index,
    parse_date_key,
)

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


def parse_mesafe(val):
    if isinstance(val, (int, float)):
        return int(val)
    s = ''.join(ch for ch in str(val or '') if ch.isdigit())
    return int(s) if s else 0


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

    # 2. Jokey, Antrenor & Jokey x Antrenor Ekip Sinerjisi (Bayesian duzeltmeli)
    cur.execute("""
        SELECT jokey_ad, antrenor_ad, sira
        FROM gecmis_yarislar
        WHERE sira IS NOT NULL AND sira > 0
    """)
    jockey_stats = {}
    trainer_stats = {}
    jt_stats = {}
    for j_ad, a_ad, sira in cur.fetchall():
        jn = norm_name(j_ad)
        an = norm_name(a_ad)
        if jn:
            st = jockey_stats.setdefault(jn, [0, 0, 0])  # runs, wins, top3
            st[0] += 1
            if sira == 1:
                st[1] += 1
            if sira <= 3:
                st[2] += 1
        if an:
            st = trainer_stats.setdefault(an, [0, 0, 0])
            st[0] += 1
            if sira == 1:
                st[1] += 1
            if sira <= 3:
                st[2] += 1
        if jn and an:
            st = jt_stats.setdefault((jn, an), [0, 0, 0])
            st[0] += 1
            if sira == 1:
                st[1] += 1
            if sira <= 3:
                st[2] += 1

    jockey_rates = {}
    for jn, (runs, wins, top3) in jockey_stats.items():
        win_pct = round(((wins + 1.5) / (runs + 15.0)) * 100.0, 1)
        top3_pct = round(((top3 + 4.5) / (runs + 15.0)) * 100.0, 1)
        jockey_rates[jn] = {'win_pct': win_pct, 'top3_pct': top3_pct, 'runs': runs}

    trainer_rates = {}
    for an, (runs, wins, top3) in trainer_stats.items():
        win_pct = round(((wins + 1.5) / (runs + 15.0)) * 100.0, 1)
        top3_pct = round(((top3 + 4.5) / (runs + 15.0)) * 100.0, 1)
        trainer_rates[an] = {'win_pct': win_pct, 'top3_pct': top3_pct, 'runs': runs}

    jt_rates = {}
    for pair, (runs, wins, top3) in jt_stats.items():
        win_pct = round(((wins + 1.0) / (runs + 10.0)) * 100.0, 1)
        jt_rates[pair] = {'win_pct': win_pct, 'runs': runs, 'wins': wins}

    # 3. At bazli tum gecmis kosular (tarih sirali: en yeni ilk)
    cur.execute("""
        SELECT a.at_adi, g.pist_turu, g.pist_durumu, g.mesafe, g.derece_saniye, g.sira, g.jokey_ad, g.tarih, g.ikramiye, g.taki
        FROM gecmis_yarislar g
        JOIN atlar a ON a.id = g.at_id
        ORDER BY substr(g.tarih,7,4)||substr(g.tarih,4,2)||substr(g.tarih,1,2) DESC
    """)
    horse_speed_runs = defaultdict(list)
    horse_surf_speeds = defaultdict(lambda: defaultdict(list))  # hn -> pist -> list of ratings
    horse_purse_logs = defaultdict(list)
    horse_last_jockey = {}
    horse_last_taki = {}
    horse_dist_hist = defaultdict(list)  # hn -> list of (mesafe, sira)
    wet_counts = {}
    wet_keywords = ('nemli', 'ıslak', 'islak', 'sulu', 'yumuşak', 'yumusak', 'ağır', 'agir')

    for at_adi, pist_raw, pd, mesafe, sn, sira, j_ad, tarih, ikramiye, taki in cur.fetchall():
        hn = norm_name(at_adi)
        if not hn:
            continue

        # Son jokey (en yeni kosu)
        if hn not in horse_last_jockey and j_ad:
            jn = norm_name(j_ad)
            if jn:
                horse_last_jockey[hn] = jn

        # Son kosudaki taki (taki degisikligi dedektoru icin)
        if hn not in horse_last_taki:
            horse_last_taki[hn] = taki or ''

        # Mesafe gecmisi
        if mesafe and sira is not None and sira > 0:
            horse_dist_hist[hn].append((int(mesafe), int(sira)))

        # Ikramiye sinif gucu (ilk 4'te bitirdigi son 8 kosu)
        if ikramiye and ikramiye > 0 and sira is not None and 1 <= sira <= 4 and len(horse_purse_logs[hn]) < 8:
            import math
            horse_purse_logs[hn].append(math.log10(max(10000.0, float(ikramiye))))

        # Speed rating (son 5 gecerli derece + ayni pist hiz endeksi)
        if sn and 30 < sn < 300 and mesafe and 800 <= mesafe <= 3200:
            p = norm_pist(pist_raw)
            ref = median_bucket.get((p, int(mesafe))) or median_pist.get(p)
            if ref:
                ratio = (mesafe / sn) / ref
                rating = max(35.0, min(98.0, 70.0 + (ratio - 1.0) * 800.0))
                if len(horse_speed_runs[hn]) < 5:
                    horse_speed_runs[hn].append(rating)
                if len(horse_surf_speeds[hn][p]) < 4:
                    horse_surf_speeds[hn][p].append(rating)

        # Islak/Nemli/Agir pist gecmisi
        if pd and sira is not None and sira > 0:
            pdl = pd.lower()
            if any(kw in pdl for kw in wet_keywords):
                st = wet_counts.setdefault(hn, [0, 0, 0])
                st[0] += 1
                if sira == 1:
                    st[1] += 1
                if sira <= 3:
                    st[2] += 1

    horse_speed = {}
    horse_peak_speed = {}
    weights = [5, 4, 3, 2, 1]
    for hn, ratings in horse_speed_runs.items():
        if not ratings:
            continue
        w = weights[:len(ratings)]
        avg_r = sum(r * wi for r, wi in zip(ratings, w)) / sum(w)
        horse_speed[hn] = int(round(avg_r))
        horse_peak_speed[hn] = int(round(max(ratings)))

    horse_surf_speed_avg = {}
    w4 = [4, 3, 2, 1]
    for hn, pmap in horse_surf_speeds.items():
        horse_surf_speed_avg[hn] = {}
        for p, rlist in pmap.items():
            if rlist:
                ww = w4[:len(rlist)]
                horse_surf_speed_avg[hn][p] = int(round(sum(r * wi for r, wi in zip(rlist, ww)) / sum(ww)))

    horse_purse_score = {}
    for hn, plogs in horse_purse_logs.items():
        if plogs:
            horse_purse_score[hn] = int(round(min(99.0, max(40.0, (statistics.mean(plogs) - 4.0) * 40.0 + 30.0))))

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

    galop_by_horse, med_split, med_by_dist = build_galop_index(cur)
    closing_runs, med400, med800 = build_closing_sprint_index(cur)
    sire_all, sire_pist, mare_all, mare_pist = build_pedigree_index(cur)
    elo_timeline = build_elo_timeline(cur)
    elo_ratings = compute_elo_ratings(elo_timeline)
    early_pos_hist, unlucky_events = build_early_pace_and_unlucky_index(cur)

    conn.close()
    return (
        horse_speed, horse_peak_speed, horse_surf_speed_avg, horse_purse_score,
        jockey_rates, trainer_rates, jt_rates, wet_stats, horse_last_jockey, horse_last_taki, horse_dist_hist,
        galop_by_horse, med_split, med_by_dist, closing_runs, med400, med800,
        sire_all, sire_pist, mare_all, mare_pist, elo_ratings, early_pos_hist, unlucky_events
    )


def deduplicate_races(hip):
    """Ayni kosu_no ile mukerrer dusen kosulari temizler (kronolojik ve benzersiz at sayisina gore)."""
    kosular = hip.get('kosular', [])
    if len(kosular) <= 1:
        return 0
    seen = {}
    deduped = []
    removed = 0
    for k in kosular:
        kno = k.get('kosu_no') or k.get('no')
        if kno is None:
            deduped.append(k)
            continue
        # Atlar icindeki mukerrer at numaralarini da temizle
        atlar = k.get('atlar', [])
        if atlar:
            seen_at = set()
            clean_atlar = []
            for a in atlar:
                ano = a.get('no')
                aname = norm_name(a.get('isim'))
                key = (ano, aname)
                if key not in seen_at:
                    seen_at.add(key)
                    clean_atlar.append(a)
            k['atlar'] = clean_atlar

        if kno not in seen:
            seen[kno] = len(deduped)
            deduped.append(k)
        else:
            # Iki kayit varsa: diger kosularla kronolojik saati uyan ve daha tutarli olani tut
            prev_idx = seen[kno]
            prev = deduped[prev_idx]
            prev_saat = str(prev.get('saat') or '')
            cur_saat = str(k.get('saat') or '')
            # Eger prev_saat diger kosularin saat dizisine uymuyorsa (orn. 18:30, 15:00, 19:00, 19:30) cur daha dogru
            # Basit kural: daha fazla gercek ganyan/agf verisi olan veya sonraki kosuyla saat uyumu olan kalsin
            prev_real_gan = sum(1 for a in prev.get('atlar', []) if a.get('ganyan') and str(a.get('ganyan')) != '3.50')
            cur_real_gan = sum(1 for a in k.get('atlar', []) if a.get('ganyan') and str(a.get('ganyan')) != '3.50')
            if cur_saat > prev_saat and cur_real_gan >= prev_real_gan:
                deduped[prev_idx] = k
            removed += 1

    if removed > 0:
        deduped.sort(key=lambda x: int(x.get('kosu_no') or x.get('no') or 0))
        hip['kosular'] = deduped
    return removed


def deduplicate_horses_across_day(data):
    """Ayni gun icinde bir atin yanlislikla iki farkli kosuya karismasini (scraper sizmasi) temizler."""
    # Once tum atlarin hangi kosularda gectigini bul
    horse_occurrences = defaultdict(list)  # hn -> list of (hip_idx, kosu_idx, at_idx, no_count_in_race)
    for hi, hip in enumerate(data.get('hipodromlar', [])):
        for ki, kosu in enumerate(hip.get('kosular', [])):
            no_counts = defaultdict(int)
            for a in kosu.get('atlar', []):
                no_counts[a.get('no')] += 1
            for ai, a in enumerate(kosu.get('atlar', [])):
                hn = norm_name(a.get('isim'))
                if hn:
                    horse_occurrences[hn].append((hi, ki, ai, no_counts[a.get('no')], len(kosu.get('atlar', []))))

    to_remove = defaultdict(set)  # (hi, ki) -> set of ai
    for hn, occs in horse_occurrences.items():
        if len(occs) <= 1:
            continue
        # En guvenilir kaydi sec: ayni kosuda numarasi cakismayan (no_count==1) ve daha normal at sayisina sahip (>=5) kosu
        occs_sorted = sorted(occs, key=lambda x: (x[3] > 1, x[4] < 5, x[0], x[1]))
        # Ilkini tut, kalanlari kaldir
        for hi, ki, ai, _, _ in occs_sorted[1:]:
            to_remove[(hi, ki)].add(ai)

    # Ayrica ayni kosuda hala ayni 'no' ile iki farkli at varsa, ikincisini kaldir
    for hi, hip in enumerate(data.get('hipodromlar', [])):
        for ki, kosu in enumerate(hip.get('kosular', [])):
            rem = to_remove.get((hi, ki), set())
            kept = [a for idx, a in enumerate(kosu.get('atlar', [])) if idx not in rem]
            seen_no = set()
            final_atlar = []
            for a in kept:
                ano = a.get('no')
                if ano is not None and ano in seen_no:
                    continue
                seen_no.add(ano)
                final_atlar.append(a)
            kosu['atlar'] = final_atlar


def enrich_file(path, horse_speed, horse_peak_speed, horse_surf_speed_avg, horse_purse_score,
                jockey_rates, trainer_rates, jt_rates, wet_stats, horse_last_jockey, horse_last_taki, horse_dist_hist,
                galop_by_horse, med_split, med_by_dist, closing_runs, med400, med800,
                sire_all, sire_pist, mare_all, mare_pist, elo_ratings, early_pos_hist, unlucky_events):
    if not os.path.exists(path):
        return 0, 0
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    updated = 0
    dedup_removed = 0
    race_tarih = data.get('tarih') or ''
    race_dk = parse_date_key(race_tarih) if race_tarih else '99999999'
    for hip in data.get('hipodromlar', []):
        dedup_removed += deduplicate_races(hip)
    deduplicate_horses_across_day(data)
    for hip in data.get('hipodromlar', []):
        hip_sehir = hip.get('sehir') or hip.get('isim') or ''
        for kosu in hip.get('kosular', []):
            race_mesafe = parse_mesafe(kosu.get('mesafe'))
            race_pist = norm_pist(kosu.get('pist') or kosu.get('pist_turu'))

            # v64: Gercek 100m Ilk-400 Tempo Carpismasi (Yalniz Kacak vs Kacak Intihari)
            race_front_hns = set()
            horse_avg_ep = {}
            for _a in kosu.get('atlar', []):
                _hn = norm_name(_a.get('isim'))
                ep_list = [pos for dk, pos in early_pos_hist.get(_hn, []) if dk < race_dk][:4]
                if ep_list:
                    avg_ep = statistics.mean(ep_list)
                    horse_avg_ep[_hn] = round(avg_ep, 2)
                    if avg_ep <= 2.3:
                        race_front_hns.add(_hn)
            n_front = len(race_front_hns)

            for at in kosu.get('atlar', []):
                hn = norm_name(at.get('isim'))
                jn = norm_name(at.get('jokey'))
                an = norm_name(at.get('antrenor'))
                if hn in horse_speed:
                    at['speed_rating'] = horse_speed[hn]
                    updated += 1
                if hn in horse_peak_speed:
                    at['peak_speed_rating'] = horse_peak_speed[hn]
                surf_map = horse_surf_speed_avg.get(hn)
                if surf_map and race_pist in surf_map:
                    at['surface_speed_rating'] = surf_map[race_pist]
                if hn in horse_purse_score:
                    at['purse_class_score'] = horse_purse_score[hn]
                if jn in jockey_rates:
                    at['jokey_kazanma_orani'] = jockey_rates[jn]['win_pct']
                    at['jokey_tabela_orani'] = jockey_rates[jn]['top3_pct']
                if an in trainer_rates:
                    at['antrenor_kazanma_orani'] = trainer_rates[an]['win_pct']
                    at['antrenor_tabela_orani'] = trainer_rates[an]['top3_pct']
                if jn and an and (jn, an) in jt_rates:
                    jti = jt_rates[(jn, an)]
                    at['jt_synergy'] = {
                        'win_pct': jti['win_pct'],
                        'runs': jti['runs'],
                        'wins': jti['wins'],
                        'isHotCombo': (jti['runs'] >= 5 and jti['win_pct'] >= 16.0)
                    }
                if hn in wet_stats:
                    at['wetTrack'] = wet_stats[hn]

                # v61: Tam Galop Analizi (1200/1000/800/600/400/200m + Galop Pisti x Kosu Pisti Uyumu + Negatif Split + Tazelik)
                g_cands = [g for g in galop_by_horse.get(hn, []) if g['idman_dk'] <= race_dk]
                if g_cands:
                    _, g_meta = score_galop_for_race(g_cands[0], race_pist, hip_sehir, race_tarih, med_split, med_by_dist)
                    if g_meta:
                        at['galop_analizi'] = g_meta

                # v61: Accurace Son 400m/800m Kapanis Sprint Hizi
                _, c_meta = score_closing_sprint(hn, race_dk, closing_runs, med400, med800)
                if c_meta:
                    at['closing_sprint'] = c_meta

                # v63: Gercek DB Orijin (Baba & Kisrak Babasi pist bazli Bayesian skoru)
                _, ped_meta = score_pedigree_db(at.get('baba'), at.get('kisrak_babasi'), race_pist, sire_all, sire_pist, mare_all, mare_pist)
                if ped_meta and (ped_meta['babaRuns'] > 0 or ped_meta['kisrakBabasiRuns'] > 0):
                    at['pedigree_db'] = ped_meta

                # v63: Taki Degisikligi Dedektoru (Ilk Kez KG / DB / SKG vb.)
                if hn in horse_last_taki:
                    td = detect_equipment_change(at.get('takilar'), horse_last_taki[hn])
                    if td and td.get('badge'):
                        at['taki_degisikligi'] = td
                    else:
                        at.pop('taki_degisikligi', None)

                # v64: Multi-Horse Elo Guc Reytingi (5950+ kronolojik kosudan)
                if hn in elo_ratings:
                    raw_elo = round(elo_ratings[hn], 1)
                    at['elo_rating'] = {
                        'elo': raw_elo,
                        'score': elo_to_score(raw_elo)
                    }

                # v64: Gercek 100m Ilk-400 Tempo Carpismasi
                p_sim_delta = 0.0
                p_sim_badge = None
                if n_front == 1 and hn in race_front_hns and race_mesafe <= 1700:
                    p_sim_delta = 3.0
                    p_sim_badge = '👑 Yalnız Kaçak'
                elif n_front >= 3:
                    if hn in race_front_hns:
                        p_sim_delta = -2.0
                        p_sim_badge = '💥 Kaçak İntiharı'
                    elif horse_avg_ep.get(hn, 0) >= 5.5:
                        p_sim_delta = 2.0
                        p_sim_badge = '⚡ Tempo Avcısı'
                if p_sim_badge:
                    at['early_pace_sim'] = {
                        'delta': p_sim_delta,
                        'badge': p_sim_badge,
                        'frontCount': n_front,
                        'avgPos400': horse_avg_ep.get(hn)
                    }
                else:
                    at.pop('early_pace_sim', None)

                # v64: Gizli Sanssiz At Radari (Accurace son 400m + gec cikis — sadece bilgi/rozet, suni puan sisirmez)
                ue_list = [e for e in unlucky_events.get(hn, []) if e[0] < race_dk][:1]
                if ue_list:
                    at['unlucky_loser'] = {
                        'badge': '🕵️ Şanssız',
                        'reason': ue_list[0][2]
                    }
                else:
                    at.pop('unlucky_loser', None)

                # v64: Hedef Kosu (Ahir Niyeti / Intent Carpani: 3+ bagimsiz niyet sinyali ayni anda!)
                intent_signals = []
                if at.get('jokey_upgrade') and at['jokey_upgrade'].get('isUpgrade'):
                    intent_signals.append('Jokey Terfisi')
                if at.get('galop_analizi') and at['galop_analizi'].get('score', 0) >= 74 and (at['galop_analizi'].get('daysAgo') or 99) <= 7:
                    intent_signals.append('Keskin Taze Galop')
                if at.get('taki_degisikligi') and at['taki_degisikligi'].get('delta', 0) >= 2:
                    intent_signals.append(at['taki_degisikligi']['badge'])
                if at.get('mesafe_bandi_stats') and at['mesafe_bandi_stats'].get('isMesafeUzman'):
                    intent_signals.append('Mesafe Uzmanı')
                kgs_val = at.get('dinlenme_gunu') or 0
                if 14 <= kgs_val <= 32:
                    intent_signals.append('Optimum Dinlenme')
                if len(intent_signals) >= 3:
                    at['hedef_kosu'] = {
                        'count': len(intent_signals),
                        'signals': intent_signals,
                        'isHedef': True,
                        'bonus': 2.5 if len(intent_signals) >= 4 else 1.5
                    }
                else:
                    at.pop('hedef_kosu', None)

                # Jokey Terfisi (Jokey Upgrade) sinyali
                if jn and hn in horse_last_jockey:
                    prev_jn = horse_last_jockey[hn]
                    cur_r = jockey_rates.get(jn, {}).get('win_pct', 10.0)
                    prev_r = jockey_rates.get(prev_jn, {}).get('win_pct', 10.0)
                    delta = round(cur_r - prev_r, 1)
                    if prev_jn != jn and abs(delta) >= 3.5:
                        at['jokey_upgrade'] = {
                            'delta': delta,
                            'isUpgrade': delta >= 4.0,
                            'isDowngrade': delta <= -4.0,
                            'curWinPct': cur_r,
                            'prevWinPct': prev_r,
                            'prevJokey': prev_jn
                        }
                    else:
                        at.pop('jokey_upgrade', None)

                # Ayni Mesafe Bandi (+-200m) gercek performansi
                if race_mesafe >= 800 and hn in horse_dist_hist:
                    d_runs = [s for m, s in horse_dist_hist[hn] if abs(m - race_mesafe) <= 200]
                    n_d = len(d_runs)
                    if n_d > 0:
                        w_d = sum(1 for s in d_runs if s == 1)
                        t3_d = sum(1 for s in d_runs if s <= 3)
                        d_score = int(round(min(99.0, max(40.0, 35.0 + ((t3_d + 1.5) / (n_d + 5.0)) * 75.0 + ((w_d + 0.5) / (n_d + 5.0)) * 65.0))))
                        at['mesafe_bandi_stats'] = {
                            'mesafe': race_mesafe,
                            'runs': n_d,
                            'wins': w_d,
                            'top3': t3_d,
                            'score': d_score,
                            'isMesafeUzman': (n_d >= 2 and (w_d >= 1 or (t3_d / n_d) >= 0.5)),
                            'isMesafeZayif': (n_d >= 3 and t3_d == 0)
                        }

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

                # isYoungHorse fix: 3+ gecmis kosusu olan at genc sayilamaz
                if at.get('isYoungHorse'):
                    son_yar = str(at.get('son_yarislar') or '')
                    toplam = at.get('toplam_kosu')
                    if '|' in son_yar:
                        past_count = len([x for x in son_yar.split('|') if x.strip()])
                    elif '\n' in son_yar:
                        past_count = len([ln for ln in son_yar.strip().splitlines() if ln.strip()])
                    else:
                        past_count = len(son_yar.strip())
                    if toplam is not None:
                        past_count = max(past_count, int(toplam))
                    if past_count >= 3:
                        at['isYoungHorse'] = False

    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return updated, dedup_removed


def main():
    (
        horse_speed, horse_peak_speed, horse_surf_speed_avg, horse_purse_score,
        jockey_rates, trainer_rates, jt_rates, wet_stats, horse_last_jockey, horse_last_taki, horse_dist_hist,
        galop_by_horse, med_split, med_by_dist, closing_runs, med400, med800,
        sire_all, sire_pist, mare_all, mare_pist, elo_ratings, early_pos_hist, unlucky_events
    ) = build_stats_from_db()
    print(f"DB Analizi (v64): {len(horse_speed)} hiz, {len(elo_ratings)} Elo, {len(jt_rates)} ekip, {len(galop_by_horse)} tam galop, {len(early_pos_hist)} 100m-tempo.")
    targets = [
        os.path.join(ROOT_DIR, 'public', 'data', 'bulten_bugun.json'),
        os.path.join(ROOT_DIR, 'public', 'data', 'bulten_yarin.json'),
        os.path.join(ROOT_DIR, 'public', 'data', 'bulten_dun.json'),
    ]
    targets.extend(sorted(glob.glob(os.path.join(ROOT_DIR, 'public', 'data', 'bulten_2026_11_*.json'))))
    for t in targets:
        cnt, rem = enrich_file(
            t, horse_speed, horse_peak_speed, horse_surf_speed_avg, horse_purse_score,
            jockey_rates, trainer_rates, jt_rates, wet_stats, horse_last_jockey, horse_last_taki, horse_dist_hist,
            galop_by_horse, med_split, med_by_dist, closing_runs, med400, med800,
            sire_all, sire_pist, mare_all, mare_pist, elo_ratings, early_pos_hist, unlucky_events
        )
        extra = f" ({rem} mukerrer kosu temizlendi)" if rem else ""
        print(f"  {os.path.basename(t)}: {cnt} at guncellendi{extra}.")


if __name__ == '__main__':
    main()
