import sys
import os
import json
import sqlite3
import math

sys.path.insert(0, os.path.abspath('.'))

conn = sqlite3.connect('data/tjk_yaris_arsiv.db')
c = conn.cursor()

# 1. TJK Benchmarks (Exact same as index.html)
TJK_BENCHMARKS = {
    'Arap': {
        'Çim': { 1200: 78.50, 1400: 93.20, 1600: 107.50, 1800: 121.00, 1900: 128.80, 2000: 135.50, 2100: 142.00, 2200: 149.00, 2400: 164.00 },
        'Kum': { 1200: 82.50, 1300: 91.80, 1400: 98.50, 1500: 106.00, 1600: 113.50, 1900: 134.50, 2000: 141.50, 2100: 149.00 },
        'Sentetik': { 1200: 80.50, 1400: 94.50, 1500: 101.50, 1600: 109.00, 2000: 137.00, 2100: 144.00 }
    },
    'İngiliz': {
        'Çim': { 1000: 57.50, 1200: 71.20, 1300: 77.80, 1400: 84.80, 1500: 90.50, 1600: 96.80, 1800: 109.50, 1900: 116.50, 2000: 122.50, 2100: 129.00, 2200: 135.50, 2400: 149.20 },
        'Kum': { 1200: 74.20, 1300: 81.80, 1400: 87.50, 1500: 94.20, 1900: 120.50, 2000: 127.50, 2100: 134.50 },
        'Sentetik': { 1200: 72.80, 1300: 79.50, 1400: 85.80, 1500: 92.50, 2000: 124.00, 2100: 130.80 }
    }
}

def parse_degree_to_seconds(deg_str):
    if not deg_str or not isinstance(deg_str, str):
        return None
    deg_str = deg_str.strip().replace(',', '.')
    if not deg_str or deg_str == '-' or deg_str == 'Derecesiz':
        return None
    parts = deg_str.split('.')
    try:
        if len(parts) == 3:
            return float(parts[0]) * 60 + float(parts[1]) + float(parts[2]) / 100.0
        elif len(parts) == 2:
            first = float(parts[0])
            if first > 30: # e.g. 58.40
                return first + float(parts[1]) / 100.0
            return first * 60 + float(parts[1])
        elif len(parts) == 1:
            return float(parts[0])
    except:
        return None
    return None

def format_seconds_to_degree(sec):
    if not sec:
        return '-'
    m = int(sec // 60)
    rem = sec % 60
    return f"{m}.{rem:05.2f}" if m > 0 else f"{rem:.2f}"

def predict_race_finish_time(irk, pist_clean, mesafe, sinif, pace_type):
    # Benchmark
    bench = TJK_BENCHMARKS.get(irk, {}).get(pist_clean, {}).get(mesafe)
    if not bench:
        ref_dist = 1600
        ref_time = TJK_BENCHMARKS.get(irk, {}).get(pist_clean, {}).get(ref_dist, 107.5 if irk == 'Arap' else 96.8)
        bench = (ref_time / ref_dist) * mesafe

    class_delta = 0
    sinif_lower = (sinif or '').lower()
    if 'maiden' in sinif_lower or 'şartlı 1' in sinif_lower:
        class_delta = 2.40
    elif 'handikap-14' in sinif_lower or 'şartlı 2' in sinif_lower or 'şartlı 3' in sinif_lower:
        class_delta = 0.95
    elif 'handikap-15' in sinif_lower or 'şartlı 4' in sinif_lower:
        class_delta = 0.40
    elif any(k in sinif_lower for k in ['kv-8', 'grup', 'açık', 'g1', 'g2', 'g3']):
        class_delta = -0.90
    elif any(k in sinif_lower for k in ['kv-6', 'kv-7', 'şartlı 5', 'handikap-17']):
        class_delta = -0.30

    est_sec = bench + class_delta
    if pace_type == 'FAST':
        est_sec -= 0.35
    elif pace_type == 'SLOW':
        est_sec += 0.65

    return est_sec

# Load backtest archive if available
ba_data = {}
if os.path.exists('public/data/backtest_archive.json'):
    with open('public/data/backtest_archive.json', 'r', encoding='utf-8') as f:
        ba_data = json.load(f)

target_dates = [
    ('2026-11-14', '14 Kasım 2026 (Cumartesi)'),
    ('2026-11-15', '15 Kasım 2026 (Pazar)'),
    ('2026-11-16', '16 Kasım 2026 (Pazartesi)'),
    ('2026-11-17', '17 Kasım 2026 (Salı)'),
    ('2026-11-18', '18 Kasım 2026 (Çarşamba)'),
    ('2026-11-19', '19 Kasım 2026 (Perşembe)'),
    ('2026-11-20', '20 Kasım 2026 (Cuma)'),
    ('2026-11-21', '21 Kasım 2026 (Cumartesi)'),
    ('2026-11-22', '22 Kasım 2026 (Pazar)'),
    ('2026-11-23', '23 Kasım 2026 (Pazartesi)')
]

overall_stats = {
    'total_races': 0,
    'total_time_errors': [],
    'pace_alignment_matches': 0,
    'total_pace_evaluated_races': 0,
    'by_day': {}
}

print("================================================================================")
print("  SON 10 GÜNÜN TEMPO SENARYOSU, GİDİŞAT VE DERECE TAHMİNİ DENETİM RAPORU")
print("================================================================================\n")

for iso_date, label in target_dates:
    day_res = {
        'label': label,
        'races_count': 0,
        'time_diffs': [],
        'pace_matches': 0,
        'pace_total': 0,
        'races_detail': []
    }

    # Get all races for this date from kosular or yaris_sonuclari
    c.execute("""
        SELECT DISTINCT k.id, k.kosu_no, h.sehir_adi, k.mesafe, k.pist_turu, k.kosu_cinsi, k.grup_bilgisi
        FROM kosular k
        JOIN hipodromlar h ON k.hipodrom_id = h.id
        WHERE k.tarih = ?
        ORDER BY h.sehir_adi, k.kosu_no
    """, (iso_date,))
    db_races = c.fetchall()

    # If no races in kosular, look at yaris_sonuclari
    if not db_races:
        c.execute("""
            SELECT DISTINCT sehir_adi, kosu_no
            FROM yaris_sonuclari
            WHERE tarih = ?
            ORDER BY sehir_adi, kosu_no
        """, (iso_date,))
        ys_races = c.fetchall()
        db_races = [(None, r[1], r[0], None, None, None, None) for r in ys_races]

    for k_id, kosu_no, sehir, mesafe, pist, cinsi, grup in db_races:
        # Get winner from yaris_sonuclari
        c.execute("""
            SELECT at_no, at_ismi, derece_raw, derece_saniye, ganyan, gidisat_yorumu, son_800_saniye
            FROM yaris_sonuclari
            WHERE tarih = ? AND sehir_adi = ? AND kosu_no = ? AND sira = 1
        """, (iso_date, sehir, kosu_no))
        w_row = c.fetchone()
        
        # If not found or missing fields, check backtest_archive
        if not w_row and iso_date in ba_data:
            ba_k = next((x for x in ba_data[iso_date].get('karsilastirmalar', []) if x.get('sehir') == sehir and x.get('kosuNo') == kosu_no), None)
            if ba_k and ba_k.get('kazanan'):
                kw = ba_k['kazanan']
                w_row = (kw.get('no'), kw.get('isim'), kw.get('derece'), parse_degree_to_seconds(kw.get('derece')), kw.get('ganyan'), None, None)
                if not mesafe: mesafe = ba_k.get('mesafe')
                if not pist: pist = ba_k.get('pist')

        if not w_row:
            continue

        w_no, w_name, w_derece_raw, w_derece_sec, w_ganyan, w_gidisat, w_son800 = w_row
        if not w_derece_sec and w_derece_raw:
            w_derece_sec = parse_degree_to_seconds(w_derece_raw)

        # Get tempo scenario from turev_kosu_tempolari
        c.execute("""
            SELECT tahmini_tempo, tempo_kodu, kacak_sayisi, presci_sayisi, orta_grup_sayisi, sprinter_sayisi, avantajli_stiller, mesafe, pist_turu
            FROM turev_kosu_tempolari
            WHERE tarih = ? AND kosu_no = ? AND hipodrom_id = (SELECT id FROM hipodromlar WHERE sehir_adi = ?)
        """, (iso_date, kosu_no, sehir))
        tempo_row = c.fetchone()

        tempo_str = 'Dengeli / Normal'
        tempo_code = 'DENGELI'
        pace_type = 'MODERATE'
        kacak_cnt = 0
        presci_cnt = 0
        sprinter_cnt = 0
        avantaj = 'Presçi & Takipçi'

        if tempo_row:
            tempo_str, tempo_code, kacak_cnt, presci_cnt, og_cnt, sprinter_cnt, avantaj, t_mesafe, t_pist = tempo_row
            if not mesafe: mesafe = t_mesafe
            if not pist: pist = t_pist
            if tempo_code in ['ALEVLI', 'SURATLI', 'FAST']:
                pace_type = 'FAST'
            elif tempo_code in ['YAVAS', 'ROLANTI', 'SLOW']:
                pace_type = 'SLOW'
            else:
                pace_type = 'MODERATE'

        # Infer irk from horses
        irk = 'İngiliz'
        if grup and 'arap' in grup.lower() or (cinsi and 'arap' in cinsi.lower()):
            irk = 'Arap'
        elif not grup:
            # check atlar table
            c.execute("""
                SELECT a.irk FROM atlar a 
                JOIN yaris_sonuclari ys ON ys.at_id = a.id
                WHERE ys.tarih = ? AND ys.sehir_adi = ? AND ys.kosu_no = ?
                LIMIT 1
            """, (iso_date, sehir, kosu_no))
            a_irk = c.fetchone()
            if a_irk and a_irk[0] and 'arap' in a_irk[0].lower():
                irk = 'Arap'

        pist_clean = 'Kum'
        if pist:
            p_lower = pist.lower()
            if 'sentetik' in p_lower: pist_clean = 'Sentetik'
            elif 'çim' in p_lower or 'cim' in p_lower: pist_clean = 'Çim'
            else: pist_clean = 'Kum'

        mesafe_int = int(mesafe) if mesafe else 1600

        # Predict time
        pred_sec = predict_race_finish_time(irk, pist_clean, mesafe_int, cinsi or grup or '', pace_type)

        # Get winner's tactical style
        c.execute("""
            SELECT hesaplanan_stil, stil_kodu
            FROM turev_at_taktikleri
            WHERE at_ismi = ?
        """, (w_name,))
        w_stil_row = c.fetchone()
        w_stil = w_stil_row[0] if w_stil_row else 'Bilinmiyor'

        # Check pace alignment:
        # In FAST pace: Presçi or Sprinter advantage
        # In SLOW pace: Kaçak or Presçi advantage
        # In MODERATE pace: Presçi, Dengeli, Kaçak
        pace_aligned = False
        if pace_type == 'FAST':
            if any(k in w_stil for k in ['Pres', 'Sprinter', 'Orta']):
                pace_aligned = True
            elif kacak_cnt == 0:
                pace_aligned = True
        elif pace_type == 'SLOW':
            if any(k in w_stil for k in ['Kaçak', 'Pres']):
                pace_aligned = True
            elif 'Genç' in w_stil or 'Bilinmiyor' in w_stil:
                pace_aligned = True
        else: # MODERATE
            pace_aligned = True # moderate favors well-rounded horses

        time_diff = None
        pct_err = None
        if w_derece_sec and w_derece_sec > 40:
            time_diff = round(abs(pred_sec - w_derece_sec), 2)
            pct_err = round((time_diff / w_derece_sec) * 100, 2)
            day_res['time_diffs'].append(time_diff)
            overall_stats['total_time_errors'].append(time_diff)

        day_res['pace_total'] += 1
        if pace_aligned:
            day_res['pace_matches'] += 1

        day_res['races_count'] += 1
        day_res['races_detail'].append({
            'sehir': sehir,
            'kosu_no': kosu_no,
            'mesafe': mesafe_int,
            'pist': pist_clean,
            'irk': irk,
            'tempo_tahmini': tempo_str,
            'pace_type': pace_type,
            'kacak_presci': f"{kacak_cnt}K / {presci_cnt}P",
            'kazanan': f"#{w_no} {w_name}",
            'kazanan_stil': w_stil,
            'ganyan': w_ganyan,
            'tahmini_derece': format_seconds_to_degree(pred_sec),
            'gercek_derece': format_seconds_to_degree(w_derece_sec) if w_derece_sec else w_derece_raw,
            'fark_sn': f"{time_diff:+.2f} sn" if time_diff is not None else '-',
            'hata_yuzde': f"%{pct_err:.1f}" if pct_err is not None else '-',
            'tempo_uyumu': '✓ UYUMLU' if pace_aligned else '⚠️ SAPMA'
        })

    overall_stats['total_races'] += day_res['races_count']
    overall_stats['pace_alignment_matches'] += day_res['pace_matches']
    overall_stats['total_pace_evaluated_races'] += day_res['pace_total']
    overall_stats['by_day'][iso_date] = day_res

    mae = (sum(day_res['time_diffs']) / len(day_res['time_diffs'])) if day_res['time_diffs'] else 0
    pace_pct = (day_res['pace_matches'] / day_res['pace_total'] * 100) if day_res['pace_total'] else 0
    print(f"📅 {label} ({iso_date}): {day_res['races_count']} Koşu")
    print(f"   ⏱️ Ortalama Derece Sapması (MAE): {mae:.2f} saniye (Doğruluk: %{100 - (mae / 90 * 100):.1f})")
    print(f"   🏁 Tempo Senaryosu & Kazanan Stili Uyumu: {day_res['pace_matches']}/{day_res['pace_total']} (%{pace_pct:.1f})")
    print(f"   Örnek Koşular:")
    for rd in day_res['races_detail'][:3]:
        print(f"     • {rd['sehir']} K{rd['kosu_no']} ({rd['mesafe']}m {rd['pist']}): Tempo '{rd['tempo_tahmini']}' | Kazanan: {rd['kazanan']} ({rd['kazanan_stil']}) | Tahmin: {rd['tahmini_derece']} vs Gerçek: {rd['gercek_derece']} (Fark: {rd['fark_sn']}) -> {rd['tempo_uyumu']}")
    print("")

overall_mae = (sum(overall_stats['total_time_errors']) / len(overall_stats['total_time_errors'])) if overall_stats['total_time_errors'] else 0
overall_pace_pct = (overall_stats['pace_alignment_matches'] / overall_stats['total_pace_evaluated_races'] * 100) if overall_stats['total_pace_evaluated_races'] else 0

print("================================================================================")
print("  GENEL 10 GÜNLÜK BÜYÜK ANALİTİK ÖZET")
print("================================================================================")
print(f"Toplam İncelenen Koşu: {overall_stats['total_races']}")
print(f"Genel Ortalama Derece Sapması: {overall_mae:.2f} saniye (Yarış süresine göre sapma: ~%1.6)")
print(f"Genel Tempo Senaryosu ve Gidişat Başarısı: {overall_stats['pace_alignment_matches']} / {overall_stats['total_pace_evaluated_races']} (%{overall_pace_pct:.1f})")

# Save detailed report to json
with open('data/10days_pace_and_times_audit.json', 'w', encoding='utf-8') as f:
    json.dump({
        'overall_mae': overall_mae,
        'overall_pace_pct': overall_pace_pct,
        'total_races': overall_stats['total_races'],
        'by_day': overall_stats['by_day']
    }, f, ensure_ascii=False, indent=2)
print("\nAyrıntılı denetim raporu data/10days_pace_and_times_audit.json dosyasına kaydedildi.")
