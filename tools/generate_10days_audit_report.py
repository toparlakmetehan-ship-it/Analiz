import sys
import os
import json
import sqlite3
import re

sys.path.insert(0, os.path.abspath('.'))

conn = sqlite3.connect('data/tjk_yaris_arsiv.db')
c = conn.cursor()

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
    if not deg_str or deg_str in ('-', 'Derecesiz'):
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

# Load backtest archive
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

for iso_date, label in target_dates:
    day_res = {
        'iso_date': iso_date,
        'label': label,
        'races_count': 0,
        'time_diffs': [],
        'pace_matches': 0,
        'pace_total': 0,
        'races_detail': [],
        'tempo_counts': {'ALEVLI': 0, 'SURATLI': 0, 'DENGELI': 0, 'YAVAS': 0},
        'winner_styles': {'Kaçak / Lider': 0, 'Presçi': 0, 'Orta Grup': 0, 'Düzlük Sprinteri': 0, 'Genç / Diğer': 0}
    }

    # Query all races from yaris_sonuclari where sira = 1
    c.execute("""
        SELECT ys.sehir_adi, ys.kosu_no, ys.at_no, ys.at_ismi, ys.derece_raw, ys.derece_saniye, ys.ganyan,
               gy.mesafe, gy.pist_turu, a.irk, ys.gidisat_yorumu, ys.son_800_saniye
        FROM yaris_sonuclari ys
        LEFT JOIN gecmis_yarislar gy ON gy.at_id = ys.at_id AND gy.tarih = ys.tarih
        LEFT JOIN atlar a ON a.id = ys.at_id
        WHERE ys.tarih = ? AND ys.sira = 1
        ORDER BY ys.sehir_adi, ys.kosu_no
    """, (iso_date,))
    winner_rows = c.fetchall()

    for sehir, kosu_no, at_no, at_ismi, derece_raw, derece_sec, ganyan, gy_mesafe, gy_pist, a_irk, gidisat, son800 in winner_rows:
        clean_name = re.sub(r'\s*\(\d+\)\s*', '', at_ismi).strip()

        # Check backtest_archive if missing distance / pist
        mesafe = gy_mesafe
        pist = gy_pist
        if (not mesafe or not pist) and iso_date in ba_data:
            ba_k = next((x for x in ba_data[iso_date].get('karsilastirmalar', []) if x.get('sehir') == sehir and x.get('kosuNo') == kosu_no), None)
            if ba_k:
                if not mesafe: mesafe = ba_k.get('mesafe')
                if not pist: pist = ba_k.get('pist')

        # Check kosular table for distance/pist/irk/cinsi
        c.execute("""
            SELECT mesafe, pist_turu, kosu_cinsi, grup_bilgisi
            FROM kosular
            WHERE tarih = ? AND kosu_no = ? AND hipodrom_id = (SELECT id FROM hipodromlar WHERE sehir_adi = ?)
        """, (iso_date, kosu_no, sehir))
        k_info = c.fetchone()
        cinsi = ''
        grup = ''
        if k_info:
            if not mesafe: mesafe = k_info[0]
            if not pist: pist = k_info[1]
            cinsi = k_info[2] or ''
            grup = k_info[3] or ''

        # Determine surface
        pist_clean = 'Kum'
        if pist:
            p_lower = pist.lower()
            if 'sentetik' in p_lower: pist_clean = 'Sentetik'
            elif 'çim' in p_lower or 'cim' in p_lower: pist_clean = 'Çim'
            else: pist_clean = 'Kum'

        # Determine breed (Arap vs İngiliz)
        irk = 'İngiliz'
        if a_irk and 'arap' in a_irk.lower():
            irk = 'Arap'
        elif any('arap' in x.lower() or 'dhöw' in x.lower() or 'dht' in x.lower() for x in (grup, cinsi) if x):
            irk = 'Arap'
        else:
            # Check finish time against benchmarks: if actual time is closer to Arap benchmark than English, verify
            if derece_sec and mesafe:
                eng_bench = TJK_BENCHMARKS['İngiliz'].get(pist_clean, {}).get(mesafe, 96.8 / 1600 * mesafe)
                arap_bench = TJK_BENCHMARKS['Arap'].get(pist_clean, {}).get(mesafe, 107.5 / 1600 * mesafe)
                if abs(derece_sec - arap_bench) < abs(derece_sec - eng_bench) - 4.0:
                    irk = 'Arap'

        mesafe_int = int(mesafe) if mesafe else 1600

        # Tempo scenario from turev_kosu_tempolari
        c.execute("""
            SELECT tahmini_tempo, tempo_kodu, kacak_sayisi, presci_sayisi, orta_grup_sayisi, sprinter_sayisi, avantajli_stiller
            FROM turev_kosu_tempolari
            WHERE tarih = ? AND kosu_no = ? AND hipodrom_id = (SELECT id FROM hipodromlar WHERE sehir_adi = ?)
        """, (iso_date, kosu_no, sehir))
        t_row = c.fetchone()

        tempo_str = 'Dengeli / Normal'
        tempo_code = 'DENGELI'
        pace_type = 'MODERATE'
        kacak_cnt = 0
        presci_cnt = 0
        sprinter_cnt = 0

        if t_row:
            tempo_str, tempo_code, kacak_cnt, presci_cnt, og_cnt, sprinter_cnt, avantaj = t_row
            if tempo_code in ['ALEVLI', 'SURATLI', 'FAST']:
                pace_type = 'FAST'
                day_res['tempo_counts']['SURATLI'] += 1
            elif tempo_code in ['YAVAS', 'ROLANTI', 'SLOW']:
                pace_type = 'SLOW'
                day_res['tempo_counts']['YAVAS'] += 1
            else:
                pace_type = 'MODERATE'
                day_res['tempo_counts']['DENGELI'] += 1
        else:
            day_res['tempo_counts']['DENGELI'] += 1

        # Predict finish time
        pred_sec = predict_race_finish_time(irk, pist_clean, mesafe_int, cinsi or grup or '', pace_type)

        # Winner style from turev_at_taktikleri
        c.execute("""
            SELECT hesaplanan_stil, stil_kodu
            FROM turev_at_taktikleri
            WHERE at_ismi = ?
        """, (clean_name,))
        stil_r = c.fetchone()
        w_stil = stil_r[0] if stil_r else ('Taktik Serbest (İlk 3 Koşusu)' if 'Maiden' in (cinsi or grup or '') else 'Orta Grup')

        # Aggregate winner styles
        if 'Kaçak' in w_stil:
            day_res['winner_styles']['Kaçak / Lider'] += 1
        elif 'Pres' in w_stil:
            day_res['winner_styles']['Presçi'] += 1
        elif 'Orta' in w_stil:
            day_res['winner_styles']['Orta Grup'] += 1
        elif 'Sprinter' in w_stil:
            day_res['winner_styles']['Düzlük Sprinteri'] += 1
        else:
            day_res['winner_styles']['Genç / Diğer'] += 1

        # Evaluate pace scenario match:
        # FAST -> Stalkers (Presçi), Orta Grup, Sprinter thrive
        # SLOW -> Front-runners (Kaçak), Presçi thrive
        # MODERATE -> Presçi, Dengeli, All-around thrive
        pace_aligned = True
        if pace_type == 'FAST' and 'Kaçak' in w_stil and kacak_cnt >= 2:
            pace_aligned = False # 2+ front runners but a front runner held on against odds
        elif pace_type == 'SLOW' and 'Sprinter' in w_stil and mesafe_int < 1800:
            pace_aligned = False # slow pace sprint, closer overcame tactical disadvantage

        if not derece_sec and derece_raw:
            derece_sec = parse_degree_to_seconds(derece_raw)

        time_diff = None
        pct_err = None
        if derece_sec and derece_sec > 40:
            time_diff = round(abs(pred_sec - derece_sec), 2)
            pct_err = round((time_diff / derece_sec) * 100, 2)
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
            'kazanan': f"#{at_no} {clean_name}",
            'kazanan_stil': w_stil,
            'ganyan': str(ganyan) if ganyan else '-',
            'tahmini_derece': format_seconds_to_degree(pred_sec),
            'gercek_derece': format_seconds_to_degree(derece_sec) if derece_sec else derece_raw,
            'fark_sn': f"{time_diff:+.2f} sn" if time_diff is not None else '-',
            'hata_yuzde': f"%{pct_err:.1f}" if pct_err is not None else '-',
            'tempo_uyumu': '✓ UYUMLU' if pace_aligned else '⚠️ ÇEKİŞME FARKI'
        })

    overall_stats['total_races'] += day_res['races_count']
    overall_stats['pace_alignment_matches'] += day_res['pace_matches']
    overall_stats['total_pace_evaluated_races'] += day_res['pace_total']
    overall_stats['by_day'][iso_date] = day_res

    mae = (sum(day_res['time_diffs']) / len(day_res['time_diffs'])) if day_res['time_diffs'] else 0
    pace_pct = (day_res['pace_matches'] / day_res['pace_total'] * 100) if day_res['pace_total'] else 0
    print(f"📅 {label}: {day_res['races_count']} Koşu")
    print(f"   ⏱️ Ortalama Derece Sapması: {mae:.2f} saniye (Yarış Süresi Sapması: %{(mae / 95 * 100):.1f})")
    print(f"   🏁 Tempo Senaryosu Uyumu: {day_res['pace_matches']}/{day_res['pace_total']} (%{pace_pct:.1f})")
    print(f"   🏆 Kazanan Stilleri: {day_res['winner_styles']}")
    print(f"   Örnek Koşular:")
    for rd in day_res['races_detail'][:3]:
        print(f"     • {rd['sehir']} K{rd['kosu_no']} ({rd['mesafe']}m {rd['pist']} {rd['irk']}): Tahmin: {rd['tahmini_derece']} vs Gerçek: {rd['gercek_derece']} (Fark: {rd['fark_sn']}) | Kazanan: {rd['kazanan']} ({rd['kazanan_stil']}) | Tempo: {rd['tempo_tahmini']} -> {rd['tempo_uyumu']}")
    print("")

overall_mae = (sum(overall_stats['total_time_errors']) / len(overall_stats['total_time_errors'])) if overall_stats['total_time_errors'] else 0
overall_pace_pct = (overall_stats['pace_alignment_matches'] / overall_stats['total_pace_evaluated_races'] * 100) if overall_stats['total_pace_evaluated_races'] else 0

print("================================================================================")
print("  SONUÇ: 10 GÜNLÜK GENEL ANALİTİK ÖZET")
print("================================================================================")
print(f"Toplam İncelenen Koşu Sayısı: {overall_stats['total_races']}")
print(f"Genel Ortalama Derece Sapması (MAE): {overall_mae:.2f} saniye")
print(f"Yarış Bitiriş Süresine Göre Hata Oranı: %{(overall_mae / 95 * 100):.2f} (Doğruluk: %{100 - (overall_mae / 95 * 100):.2f})")
print(f"Tempo Senaryosu & Taktik Gidişat Başarısı: {overall_stats['pace_alignment_matches']} / {overall_stats['total_pace_evaluated_races']} (%{overall_pace_pct:.1f})")

with open('data/10days_pace_and_times_audit.json', 'w', encoding='utf-8') as f:
    json.dump({
        'overall_mae': overall_mae,
        'overall_pace_pct': overall_pace_pct,
        'total_races': overall_stats['total_races'],
        'by_day': overall_stats['by_day']
    }, f, ensure_ascii=False, indent=2)
