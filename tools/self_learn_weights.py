"""
Kendi Kendini Egiten (Self-Learning) 5-Katli Sifir-Sizintili CV Kalibrasyon Motoru (v61).
data/tjk_yaris_arsiv.db uzerindeki TUM sonuclanmis kosularda (her gun otomatik buyur):
  1) Tum Galop Dereceleri (1200, 1000, 800, 600, 400, 200m) + Galop Pisti x Kosu Pisti Uyumu + Tazelik + Negatif Split
  2) Accurace Son 400m / Son 800m Kapanis Sprint Hizi & Duzlukte Gecilen At Sayisi + yaris_sonuclari.son_800_saniye
  3) Form, Ayni Pist Hiz, Zirve Hiz, Jokey, Jokey Terfisi, Jokey x Antrenor Sinerji, Antrenor, Mesafe +-200m, HP, KGS, Ikramiye
  4) Canli Piyasa (AGF + Ganyan log-odds)
ozelliklerini STRICT point-in-time (dk < race_dk) hesaplayip 5-katli CV ile optimal agirliklari ogrenir
ve public/data/learned_weights.json dosyasina yazar.
"""
import json
import math
import os
import sqlite3
import statistics
from collections import defaultdict
from datetime import datetime

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
DB_PATH = os.path.join(ROOT_DIR, 'data', 'tjk_yaris_arsiv.db')
OUT_PATH = os.path.join(ROOT_DIR, 'public', 'data', 'learned_weights.json')


def norm_pist(p):
    p = (p or '').lower()
    if 'sentetik' in p:
        return 'sentetik'
    if 'çim' in p or 'cim' in p:
        return 'cim'
    return 'kum'


def norm_galop_pist(pist_turu, hipodrom):
    pt = (pist_turu or '').lower()
    hip = (hipodrom or '').lower()
    if 'sentetik' in pt:
        return 'sentetik'
    if 'çim' in pt or 'cim' in pt:
        return 'cim'
    if ('iç' in pt or 'ic' in pt) and ('istanbul' in hip or 'İstanbul' in (hipodrom or '')):
        return 'sentetik'
    if 'iç' in pt or 'ic' in pt:
        return 'kum_ic'
    return 'kaba_kum'


def norm_name(s):
    if not s:
        return ''
    tr_map = str.maketrans('çğıöşüÇĞİÖŞÜ', 'cgiosuCGIOSU')
    return ' '.join(s.translate(tr_map).upper().split())


def parse_date_key(t):
    t = (t or '').strip()
    if '-' in t and len(t) >= 10:
        return t[:10].replace('-', '')
    if '.' in t and len(t) >= 10:
        return t[6:10] + t[3:5] + t[0:2]
    return '00000000'


def parse_date_obj(t):
    dk = parse_date_key(t)
    if len(dk) == 8 and dk.isdigit() and dk != '00000000':
        try:
            return datetime.strptime(dk, '%Y%m%d')
        except Exception:
            return None
    return None


def parse_time_sec(val):
    """'0.50.60', '1.03.40', '00:24.60', '24.60' formatlarini saniyeye cevirir."""
    if not val:
        return None
    s = str(val).strip().replace(',', '.')
    if not s:
        return None
    try:
        if ':' in s:
            parts = s.split(':')
            if len(parts) == 2:
                return float(parts[0]) * 60.0 + float(parts[1])
            if len(parts) == 3:
                return float(parts[0]) * 3600.0 + float(parts[1]) * 60.0 + float(parts[2])
        parts = s.split('.')
        if len(parts) == 3:
            # M.SS.hh -> dakika, saniye, salise
            return float(parts[0]) * 60.0 + float(parts[1]) + float('0.' + parts[2])
        if len(parts) == 2:
            return float(s)
        return float(s)
    except Exception:
        return None


def parse_agf(raw, num):
    if num is not None and num > 0:
        return float(num)
    if not raw:
        return None
    s = str(raw).replace('%', '').split('(')[0].replace(',', '.').strip()
    try:
        v = float(s)
        return v if v > 0 else None
    except Exception:
        return None


def build_galop_index(cur):
    """Tum idman_pist_kayitlari kayitlarindan (pist, split_m) medyan hizlari ve at bazli tam galop skorunu kurar."""
    cur.execute("""
        SELECT tarih, at_adi, idman_tarihi, pist_turu, idman_turu, idman_hipodromu,
               d_1200, d_1000, d_800, d_600, d_400, d_200, son_400_hiz_kmh
        FROM idman_pist_kayitlari
    """)
    rows = cur.fetchall()
    split_speeds = defaultdict(list)  # (gpist, dist) -> [m/sn]
    parsed_rows = []
    dists = [(1200, 6), (1000, 7), (800, 8), (600, 9), (400, 10), (200, 11)]

    for r in rows:
        tarih, at_adi, id_tar, pt, ituru, ihip = r[0], r[1], r[2], r[3], r[4], r[5]
        hn = norm_name(at_adi)
        if not hn:
            continue
        gp = norm_galop_pist(pt, ihip)
        splits = {}
        for dm, col_idx in dists:
            sec = parse_time_sec(r[col_idx])
            if sec and (dm / 22.0) <= sec <= (dm / 9.0):  # mantikli galop hizi (9 - 22 m/sn)
                splits[dm] = sec
                split_speeds[(gp, dm)].append(dm / sec)
        if not splits:
            continue
        parsed_rows.append({
            'race_dk': parse_date_key(tarih),
            'idman_dk': parse_date_key(id_tar) if id_tar else parse_date_key(tarih),
            'idman_tarihi': id_tar or tarih,
            'hn': hn,
            'gpist': gp,
            'pist_raw': pt or '',
            'hip': norm_name(ihip),
            'idman_turu': (ituru or '').lower(),
            'splits': splits,
        })

    med_split = {k: statistics.median(v) for k, v in split_speeds.items() if len(v) >= 5}
    med_by_dist = {}
    for dm, _ in dists:
        all_v = [spd for (gp, d), vals in split_speeds.items() if d == dm for spd in vals]
        if all_v:
            med_by_dist[dm] = statistics.median(all_v)

    by_horse = defaultdict(list)
    for pr in parsed_rows:
        by_horse[pr['hn']].append(pr)
    for hn in by_horse:
        by_horse[hn].sort(key=lambda x: x['idman_dk'], reverse=True)

    return by_horse, med_split, med_by_dist


def score_galop_for_race(galop_rec, race_pist, race_sehir, race_date_str, med_split, med_by_dist):
    """Tum dereceleri (1200..200m) kendi pist medyanina gore skorlar + pist uyumu + negatif split + tazelik."""
    if not galop_rec:
        return 62.0, None
    gp = galop_rec['gpist']
    splits = galop_rec['splits']
    # Agirlikli coklu-derece hiz endeksi (uzun dereceler dayaniklilik, 400m keskinlik verir)
    dist_weights = {1200: 1.4, 1000: 1.4, 800: 1.3, 600: 1.2, 400: 1.1, 200: 0.7}
    num = 0.0
    den = 0.0
    for dm, sec in splits.items():
        ref = med_split.get((gp, dm)) or med_by_dist.get(dm)
        if not ref:
            continue
        spd = dm / sec
        ratio = spd / ref
        # 1.00 = 68 puan, her +%1 hiz = +6.5 puan
        sc = max(35.0, min(98.0, 68.0 + (ratio - 1.0) * 650.0))
        w = dist_weights.get(dm, 1.0)
        num += sc * w
        den += w
    base_sc = (num / den) if den > 0 else 62.0

    # Kalite Kapisi (Quality Gate): Sadece medyanin uzerinde IYI galop yapan atlar pozitif pist/tazelik bonusu alir!
    # Yavas/kotu galoba sirf ayni pistte veya taze diye bedava puan eklenmez.
    if base_sc >= 74.0:
        quality_mult = 1.0      # Keskin / cok iyi galop -> tam bonus
    elif base_sc >= 68.0:
        quality_mult = 0.5      # Ortalama ustu iyi galop -> yarim bonus
    else:
        quality_mult = 0.0      # Medyan alti / zayif galop -> SIFIR pozitif bonus!

    # Negatif split (son 400m'de hizlanma bonusu — yalnizca genel galop iyi ise gecerli)
    kick_bonus = 0.0
    if quality_mult > 0:
        if 800 in splits and 400 in splits and splits[800] > splits[400] + 15.0:
            first_400 = splits[800] - splits[400]
            diff = first_400 - splits[400]
            if diff >= 0.8:
                kick_bonus = min(5.0, diff * 1.8) * quality_mult
        elif 600 in splits and 400 in splits and splits[600] > splits[400] + 6.0:
            first_200_pace = (splits[600] - splits[400]) * 2.0
            if first_200_pace - splits[400] >= 0.6:
                kick_bonus = 2.5 * quality_mult

    # Pist Uyumu (Galop Pisti x Bugunku Kosu Pisti & Hipodrom)
    pist_bonus = 0.0
    pist_match_label = 'Normal'
    rp = norm_pist(race_pist)
    if rp == 'kum':
        if gp == 'kaba_kum':
            if quality_mult > 0:
                pist_bonus += 4.0 * quality_mult
                pist_match_label = f'İyi Kaba Kum Galobu (+{4.0 * quality_mult:.1f})'
            elif base_sc < 58.0:
                pist_bonus -= 2.0
                pist_match_label = 'Yavaş Kaba Kum Galobu (-2.0)'
            else:
                pist_match_label = 'Sıradan Kaba Kum Galobu (0)'
        elif gp == 'kum_ic':
            if quality_mult > 0:
                pist_bonus += 2.0 * quality_mult
                pist_match_label = f'İyi İç Kum Galobu (+{2.0 * quality_mult:.1f})'
            else:
                pist_match_label = 'Sıradan İç Kum Galobu (0)'
        elif gp == 'sentetik':
            pist_bonus -= 3.5
            pist_match_label = 'Sentetik->Kaba Kum Dikkat (-3.5)'
    elif rp == 'sentetik':
        if gp == 'sentetik':
            if quality_mult > 0:
                pist_bonus += 4.0 * quality_mult
                pist_match_label = f'İyi Sentetik Galobu (+{4.0 * quality_mult:.1f})'
            elif base_sc < 58.0:
                pist_bonus -= 2.0
                pist_match_label = 'Yavaş Sentetik Galobu (-2.0)'
        elif gp == 'kaba_kum':
            if quality_mult > 0:
                pist_bonus += 2.5 * quality_mult
                pist_match_label = f'Güçlü Kaba Kum->Sentetik (+{2.5 * quality_mult:.1f})'
    elif rp == 'cim':
        if gp == 'cim':
            if quality_mult > 0:
                pist_bonus += 4.5 * quality_mult
                pist_match_label = f'İyi Çim Galobu (+{4.5 * quality_mult:.1f})'
        elif gp == 'kaba_kum':
            if quality_mult > 0:
                pist_bonus += 1.5 * quality_mult
                pist_match_label = f'İyi Kaba Kum Kondisyon (+{1.5 * quality_mult:.1f})'

    # Ayni hipodromda idman bonusu (sadece iyi galopta)
    if quality_mult > 0 and race_sehir and galop_rec['hip'] and galop_rec['hip'] == norm_name(race_sehir):
        pist_bonus += 1.5 * quality_mult

    # Idman tazeligi (2-6 gun once = sadece iyi galopta bonus; >15 gun bayat idman ceza)
    fresh_bonus = 0.0
    d_race = parse_date_obj(race_date_str)
    d_idman = parse_date_obj(galop_rec['idman_tarihi'])
    days_ago = None
    if d_race and d_idman:
        days_ago = (d_race - d_idman).days
        if quality_mult > 0:
            if 2 <= days_ago <= 6:
                fresh_bonus = 2.5 * quality_mult
            elif 7 <= days_ago <= 10:
                fresh_bonus = 1.0 * quality_mult
        if days_ago > 15:
            fresh_bonus = -2.0

    # Coklu derece derinligi (800m+ uzun ve IYI galop yapmis at kondisyonludur)
    depth_bonus = (1.5 * quality_mult) if (quality_mult > 0 and any(d >= 800 for d in splits)) else 0.0

    final_sc = max(35.0, min(99.0, base_sc + kick_bonus + pist_bonus + fresh_bonus + depth_bonus))
    meta = {
        'score': int(round(final_sc)),
        'galopPisti': gp,
        'pistRaw': galop_rec['pist_raw'],
        'hipodrom': galop_rec['hip'],
        'splitCount': len(splits),
        'splits': {str(k): round(v, 2) for k, v in sorted(splits.items(), reverse=True)},
        'kickBonus': round(kick_bonus, 1),
        'pistUyum': pist_match_label,
        'daysAgo': days_ago,
        'idmanTarihi': galop_rec['idman_tarihi'],
    }
    return final_sc, meta


def build_closing_sprint_index(cur):
    """Accurace 100m ara-pozisyon cache (5219 kayit) + yaris_sonuclari.son_800_saniye'den gercek kapanis sprint hizi cikarir."""
    closing_runs = defaultdict(list)  # hn -> list of (dk, speed_400_or_800_mps, pos_gain)
    all_400_speeds = []
    all_800_speeds = []

    cur.execute("SELECT date_iso, payload_json FROM accurace_race_cache WHERE status='OK' AND payload_json IS NOT NULL")
    for date_iso, payload_str in cur.fetchall():
        dk = parse_date_key(date_iso)
        try:
            p = json.loads(payload_str)
        except Exception:
            continue
        dist = int(p.get('distance') or 0)
        if dist < 800:
            continue
        for h in p.get('horses', []):
            hn = norm_name(h.get('name'))
            if not hn:
                continue
            cps = h.get('checkpoints') or []
            if len(cps) < 4:
                continue
            by_m = {}
            for cp in cps:
                m = int(cp.get('meter') or 0)
                t_sec = parse_time_sec(cp.get('time'))
                pos = cp.get('position')
                if m > 0 and t_sec:
                    by_m[m] = (t_sec, int(pos) if pos else None)
            max_m = max(by_m.keys()) if by_m else 0
            if max_m < 800:
                continue
            t_end, p_end = by_m[max_m]
            # Son 400m kapanis hizi + duzlukte gecilen at sayisi
            m_400 = max_m - 400
            if m_400 in by_m:
                dt4 = t_end - by_m[m_400][0]
                if 19.0 <= dt4 <= 34.0:
                    spd4 = 400.0 / dt4
                    all_400_speeds.append(spd4)
                    pg = (by_m[m_400][1] - p_end) if (by_m[m_400][1] and p_end) else 0
                    closing_runs[hn].append((dk, '400', spd4, pg))
            # Son 800m kapanis hizi
            m_800 = max_m - 800
            if m_800 in by_m:
                dt8 = t_end - by_m[m_800][0]
                if 42.0 <= dt8 <= 65.0:
                    spd8 = 800.0 / dt8
                    all_800_speeds.append(spd8)
                    closing_runs[hn].append((dk, '800', spd8, 0))

    # Ek kaynak: yaris_sonuclari.son_800_saniye (2304 kayit)
    cur.execute("SELECT tarih, at_ismi, son_800_saniye FROM yaris_sonuclari WHERE son_800_saniye > 40 AND son_800_saniye < 65")
    for tarih, at_ismi, s800 in cur.fetchall():
        clean_name = (at_ismi or '').split('(')[0].strip()
        hn = norm_name(clean_name)
        if not hn:
            continue
        spd8 = 800.0 / float(s800)
        all_800_speeds.append(spd8)
        closing_runs[hn].append((parse_date_key(tarih), '800', spd8, 0))

    med400 = statistics.median(all_400_speeds) if all_400_speeds else 15.6
    med800 = statistics.median(all_800_speeds) if all_800_speeds else 15.2
    for hn in closing_runs:
        closing_runs[hn].sort(key=lambda x: x[0], reverse=True)
    return closing_runs, med400, med800


def score_closing_sprint(hn, before_dk, closing_runs, med400, med800):
    recs = [r for r in closing_runs.get(hn, []) if r[0] < before_dk][:4]
    if not recs:
        return 65.0, None
    scores = []
    gains = []
    for _, kind, spd, pg in recs:
        ref = med400 if kind == '400' else med800
        ratio = spd / ref
        sc = max(35.0, min(98.0, 66.0 + (ratio - 1.0) * 600.0 + min(4.0, max(-3.0, pg * 0.8))))
        scores.append(sc)
        if kind == '400':
            gains.append(pg)
    ws = [4, 3, 2, 1][:len(scores)]
    avg_sc = sum(s * w for s, w in zip(scores, ws)) / sum(ws)
    avg_gain = round(statistics.mean(gains), 1) if gains else 0.0
    return avg_sc, {'score': int(round(avg_sc)), 'samples': len(scores), 'avgStretchGain': avg_gain}


def main():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    galop_by_horse, med_split, med_by_dist = build_galop_index(cur)
    closing_runs, med400, med800 = build_closing_sprint_index(cur)

    # Historical race rows
    cur.execute("""
        SELECT g.at_id, g.tarih, g.pist_turu, g.mesafe, g.derece_saniye, g.sira,
               g.jokey_ad, g.antrenor_ad, g.ikramiye
        FROM gecmis_yarislar g
    """)
    all_hist = []
    hist_by_at = defaultdict(list)
    bucket_speeds = defaultdict(list)
    pist_speeds = defaultdict(list)
    for at_id, tarih, pist, mesafe, sn, sira, j_ad, a_ad, ikr in cur.fetchall():
        dk = parse_date_key(tarih)
        p = norm_pist(pist)
        jn, an = norm_name(j_ad), norm_name(a_ad)
        rec = {
            'dk': dk, 'pist': p, 'mesafe': int(mesafe or 0),
            'sn': float(sn) if sn and 30 < sn < 300 else None,
            'sira': int(sira) if sira and sira > 0 else None,
            'jokey': jn, 'antrenor': an,
            'ikramiye': float(ikr) if ikr and ikr > 0 else None,
        }
        hist_by_at[at_id].append(rec)
        if rec['sira']:
            all_hist.append((dk, jn, an, rec['sira']))
        if rec['sn'] and 800 <= rec['mesafe'] <= 3200:
            spd = rec['mesafe'] / rec['sn']
            bucket_speeds[(p, rec['mesafe'])].append(spd)
            pist_speeds[p].append(spd)

    all_hist.sort(key=lambda x: x[0])
    for aid in hist_by_at:
        hist_by_at[aid].sort(key=lambda x: x['dk'], reverse=True)
    median_bucket = {k: statistics.median(v) for k, v in bucket_speeds.items() if len(v) >= 5}
    median_pist = {k: statistics.median(v) for k, v in pist_speeds.items() if v}

    def get_speed(r):
        if r['sn'] and 800 <= r['mesafe'] <= 3200:
            ref = median_bucket.get((r['pist'], r['mesafe'])) or median_pist.get(r['pist'])
            if ref:
                return max(35.0, min(98.0, 70.0 + ((r['mesafe'] / r['sn']) / ref - 1.0) * 800.0))
        return None

    cur.execute("""
        SELECT k.id, k.tarih, h.sehir_adi, k.kosu_no, k.mesafe, k.pist_turu,
               p.at_id, a.at_adi, p.jokey_ad, p.antrenor_ad, p.handikap_puani,
               p.agf_orani, p.agf_raw, p.ganyan_oran, p.son_6_yaris, p.kgs, y.sira
        FROM kosular k
        JOIN hipodromlar h ON h.id = k.hipodrom_id
        JOIN program_kayitlari p ON p.kosu_id = k.id
        JOIN atlar a ON a.id = p.at_id
        JOIN yaris_sonuclari y ON y.tarih = k.tarih AND y.kosu_no = k.kosu_no AND y.at_id = p.at_id
        WHERE y.sira IS NOT NULL AND y.sira > 0
    """)
    races_dict = defaultdict(list)
    for row in cur.fetchall():
        (kid, tarih, sehir, kno, mesafe, pist, at_id, at_adi, j_ad, a_ad, hp,
         p_agf, p_agf_raw, p_gan, son6, kgs, y_sira) = row
        races_dict[(kid, tarih, sehir, kno)].append({
            'tarih': tarih, 'dk': parse_date_key(tarih), 'sehir': sehir,
            'mesafe': int(mesafe or 1400), 'pist': norm_pist(pist),
            'at_id': at_id, 'hn': norm_name(at_adi),
            'jokey': norm_name(j_ad), 'antrenor': norm_name(a_ad),
            'hp': float(hp or 0), 'p_agf': parse_agf(p_agf_raw, p_agf),
            'p_gan': float(p_gan) if p_gan and p_gan > 1.0 else None,
            'son6': (son6 or '').strip(), 'kgs': int(kgs) if kgs and kgs > 0 else 21,
            'sira': int(y_sira)
        })
    conn.close()

    races = [h for _, h in sorted(races_dict.items(), key=lambda x: x[0][1])
             if len(h) >= 5 and any(x['sira'] == 1 for x in h)]

    # Strict point-in-time feature extraction
    j_cnt = defaultdict(lambda: [0, 0, 0])
    t_cnt = defaultdict(lambda: [0, 0, 0])
    jt_cnt = defaultdict(lambda: [0, 0, 0])
    ptr = 0
    n_hist = len(all_hist)

    FEATS = ['form', 'surf_speed', 'peak_speed', 'jokey', 'jt_syn', 'trainer', 'hp', 'dist', 'kgs', 'purse', 'galop_full', 'closing_sprint', 'market']

    for horses in races:
        r_dk = horses[0]['dk']
        while ptr < n_hist and all_hist[ptr][0] < r_dk:
            _, jn, an, sira = all_hist[ptr]
            if jn:
                j_cnt[jn][0] += 1; j_cnt[jn][1] += (sira == 1); j_cnt[jn][2] += (sira <= 3)
            if an:
                t_cnt[an][0] += 1; t_cnt[an][1] += (sira == 1); t_cnt[an][2] += (sira <= 3)
            if jn and an:
                jt_cnt[(jn, an)][0] += 1; jt_cnt[(jn, an)][1] += (sira == 1); jt_cnt[(jn, an)][2] += (sira <= 3)
            ptr += 1

        r_mesafe, r_pist, r_sehir, r_tar = horses[0]['mesafe'], horses[0]['pist'], horses[0]['sehir'], horses[0]['tarih']
        hps = [h['hp'] for h in horses if h['hp'] > 0]
        med_hp = statistics.median(hps) if hps else 45.0
        max_hp, min_hp = (max(hps), min(hps)) if hps else (60.0, 30.0)

        real_agfs = [h['p_agf'] for h in horses if h['p_agf'] and not (h['p_agf'] == 10.0 and h['p_gan'] == 3.5)]
        has_agf = len(real_agfs) >= len(horses) * 0.7 and len(set(real_agfs)) > 1
        real_gans = [h['p_gan'] for h in horses if h['p_gan'] and h['p_gan'] != 3.5]
        has_gan = len(real_gans) >= len(horses) * 0.7 and len(set(real_gans)) > 1

        raw_mp = []
        for h in horses:
            if has_agf and has_gan:
                raw_mp.append(0.60 * (h['p_agf'] or 2.0) + 0.40 * (100.0 / h['p_gan'] if h['p_gan'] else 2.0))
            elif has_agf:
                raw_mp.append(h['p_agf'] or 2.0)
            elif has_gan:
                raw_mp.append(100.0 / h['p_gan'] if h['p_gan'] else 2.0)
            else:
                raw_mp.append(None)
        sum_mp = sum(x for x in raw_mp if x is not None)

        for idx, h in enumerate(horses):
            past = [r for r in hist_by_at.get(h['at_id'], []) if r['dk'] < r_dk]
            digits = ''.join(ch for ch in h['son6'] if ch.isdigit())
            if digits:
                rec = list(reversed(digits[-5:]))
                ws = [5, 4, 3, 2, 1][:len(rec)]
                pmap = {'1': 100, '2': 86, '3': 74, '4': 62, '5': 48}
                f_form = sum(pmap.get(c, 22) * w for c, w in zip(rec, ws)) / sum(ws)
            else:
                f_form = 52.0

            spds = [s for r in past[:8] if (s := get_speed(r)) is not None][:5]
            f_speed = sum(s * w for s, w in zip(spds, [5, 4, 3, 2, 1])) / sum([5, 4, 3, 2, 1][:len(spds)]) if spds else 65.0
            f_peak = max(spds) if spds else 65.0
            surf_spds = [s for r in past if r['pist'] == r_pist and (s := get_speed(r)) is not None][:4]
            f_surf = sum(s * w for s, w in zip(surf_spds, [4, 3, 2, 1])) / sum([4, 3, 2, 1][:len(surf_spds)]) if surf_spds else f_speed

            good_p = [math.log10(max(10000.0, r['ikramiye'])) for r in past[:8] if r['ikramiye'] and r['sira'] and r['sira'] <= 4]
            f_purse = min(99.0, max(40.0, (statistics.mean(good_p) - 4.0) * 40.0 + 30.0)) if good_p else 58.0

            rj, wj, t3j = j_cnt[h['jokey']]
            f_jokey = min(99.0, max(40.0, 38.0 + ((wj + 1.5) / (rj + 15.0) * 100) * 2.3 + ((t3j + 4.5) / (rj + 15.0) * 100) * 0.55))
            rt, wt, t3t = t_cnt[h['antrenor']]
            f_trainer = min(99.0, max(40.0, 40.0 + ((wt + 1.5) / (rt + 15.0) * 100) * 2.1 + ((t3t + 4.5) / (rt + 15.0) * 100) * 0.50))
            rjt, wjt, _ = jt_cnt[(h['jokey'], h['antrenor'])]
            f_jt = min(99.0, max(40.0, 45.0 + ((wjt + 1.0) / (rjt + 10.0) * 100) * 2.5))

            d_runs = [r for r in past if abs(r['mesafe'] - r_mesafe) <= 200 and r['sira']]
            dn = len(d_runs); dw = sum(1 for r in d_runs if r['sira'] == 1); dt3 = sum(1 for r in d_runs if r['sira'] <= 3)
            f_dist = min(99.0, max(40.0, 35.0 + ((dt3 + 1.5) / (dn + 5.0)) * 75.0 + ((dw + 0.5) / (dn + 5.0)) * 65.0))

            eff_hp = h['hp'] if h['hp'] > 0 else med_hp
            f_hp = 35.0 + ((eff_hp - min_hp) / max(1.0, max_hp - min_hp)) * 60.0 if max_hp > min_hp else 65.0
            kgs = h['kgs']
            f_kgs = 95.0 if 14 <= kgs <= 35 else (82.0 if 7 <= kgs < 14 else (72.0 if 35 < kgs <= 60 else (58.0 if 60 < kgs <= 120 else 45.0)))

            # NEW 1: Full-Split Surface-Aware Galop (strictly <= race_dk)
            g_cands = [g for g in galop_by_horse.get(h['hn'], []) if g['idman_dk'] <= r_dk]
            f_galop, _ = score_galop_for_race(g_cands[0] if g_cands else None, r_pist, r_sehir, r_tar, med_split, med_by_dist)

            # NEW 2: Accurace + son_800 Closing Sprint (strictly < race_dk)
            f_close, _ = score_closing_sprint(h['hn'], r_dk, closing_runs, med400, med800)

            if raw_mp[idx] is not None and sum_mp > 0:
                p_norm = max(0.01, raw_mp[idx] / sum_mp)
                f_mkt = min(99.0, max(35.0, 67.0 + math.log(p_norm / 0.10) * 16.5))
            else:
                f_mkt = 65.0

            h['f'] = {
                'form': f_form, 'surf_speed': f_surf, 'peak_speed': f_peak,
                'jokey': f_jokey, 'jt_syn': f_jt, 'trainer': f_trainer,
                'hp': f_hp, 'dist': f_dist, 'kgs': f_kgs, 'purse': f_purse,
                'galop_full': f_galop, 'closing_sprint': f_close, 'market': f_mkt
            }

        # Within-race Z-score
        for fn in FEATS:
            vals = [h['f'][fn] for h in horses]
            mu = statistics.mean(vals)
            sd = statistics.pstdev(vals)
            for h in horses:
                h.setdefault('z', {})[fn] = (h['f'][fn] - mu) / sd if sd > 1e-6 else 0.0

    # Standalone power of new features
    print(f"=== SELF-LEARNING v61 ({len(races)} Real Races, Zero Leakage) ===")
    for k in ['galop_full', 'closing_sprint']:
        t1 = t3 = t5 = 0
        for horses in races:
            ranked = sorted(horses, key=lambda h: h['f'][k], reverse=True)
            wi = next(i for i, h in enumerate(ranked) if h['sira'] == 1)
            if wi == 0: t1 += 1
            if wi < 3: t3 += 1
            if wi < 5: t5 += 1
        n = len(races)
        print(f"  Standalone {k:15s}: Top-1 {t1/n*100:5.1f}% | Top-3 {t3/n*100:5.1f}% | Top-5 {t5/n*100:5.1f}%")

    # 5-Fold Out-of-Sample CV (Pure-Sport & Hybrid)
    def fit_z(trn, flist, l2=0.35, lr=0.05, steps=350):
        d = len(flist)
        w = [0.05] * d
        for _ in range(steps):
            grad = [0.0] * d
            for horses in trn:
                xs = [[h['z'][f] for f in flist] for h in horses]
                logits = [sum(w[j] * x[j] for j in range(d)) for x in xs]
                mx = max(logits)
                exps = [math.exp(z - mx) for z in logits]
                se = sum(exps)
                wi = next(i for i, h in enumerate(horses) if h['sira'] == 1)
                for i, x in enumerate(xs):
                    diff = (exps[i] / se) - (1.0 if i == wi else 0.0)
                    for j in range(d):
                        grad[j] += diff * x[j]
            n = len(trn)
            for j in range(d):
                w[j] = max(0.0, w[j] - lr * (grad[j] / n + l2 * w[j]))
        return w

    def run_cv(flist):
        t1 = t2 = t3 = t5 = t6 = 0
        ll = 0.0
        ws = []
        for fold in range(5):
            val = [r for i, r in enumerate(races) if i % 5 == fold]
            trn = [r for i, r in enumerate(races) if i % 5 != fold]
            w = fit_z(trn, flist)
            ws.append(w)
            for horses in val:
                xs = [[h['z'][f] for f in flist] for h in horses]
                logits = [sum(w[j] * x[j] for j in range(len(w))) for x in xs]
                mx = max(logits)
                exps = [math.exp(z - mx) for z in logits]
                se = sum(exps)
                wi = next(i for i, h in enumerate(horses) if h['sira'] == 1)
                ll -= math.log(max(1e-9, exps[wi] / se))
                order = sorted(range(len(horses)), key=lambda i: logits[i], reverse=True)
                rk = order.index(wi)
                if rk == 0: t1 += 1
                if rk < 2: t2 += 1
                if rk < 3: t3 += 1
                if rk < 5: t5 += 1
                if rk < 6: t6 += 1
        n = len(races)
        avg_w = [statistics.mean(fw[j] for fw in ws) for j in range(len(flist))]
        sw = sum(avg_w) or 1.0
        norm_w = {f: round(aw / sw, 4) for f, aw in zip(flist, avg_w)}
        return {
            'races': n,
            'top1': round(t1 / n * 100, 1),
            'top2': round(t2 / n * 100, 1),
            'top3': round(t3 / n * 100, 1),
            'top5': round(t5 / n * 100, 1),
            'top6': round(t6 / n * 100, 1),
            'logLoss': round(ll / n, 4),
            'weights': norm_w
        }

    sport_feats = [f for f in FEATS if f != 'market']
    res_sport = run_cv(sport_feats)
    res_hybrid = run_cv(FEATS)

    print(f"  Pure-Sport 5-Fold CV : Top-1 {res_sport['top1']}% | Top-3 {res_sport['top3']}% | Top-5 {res_sport['top5']}% | Top-6 {res_sport['top6']}% | LogLoss {res_sport['logLoss']}")
    print(f"  Hybrid     5-Fold CV : Top-1 {res_hybrid['top1']}% | Top-3 {res_hybrid['top3']}% | Top-5 {res_hybrid['top5']}% | Top-6 {res_hybrid['top6']}% | LogLoss {res_hybrid['logLoss']}")
    print("  Learned Sport Weights:", res_sport['weights'])

    payload = {
        'version': 'v61-self-learning',
        'updatedAt': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
        'trainedRaces': len(races),
        'pureSportCV': res_sport,
        'hybridCV': res_hybrid,
        # Frontend calculatePowerIndex tarafindan okunan normalize agirliklar (toplam 1.00)
        'sportWeights': res_sport['weights'],
        'marketBlendWeight': 0.42,
        'dpTemperature': 8.0
    }
    with open(OUT_PATH, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"Saved learned weights to {OUT_PATH}")


if __name__ == '__main__':
    main()
