"""
5 Yillik (32.300+ Kosu / 315.000+ Start) LightGBM Canli Puanlama Koprusu (v68).
data/tarihsel/model_lgb.txt ve data/tarihsel/tarihsel.db kullanarak
public/data/bulten_bugun.json ve public/data/bulten_yarin.json icindeki her at icin
5 yillik gercek LightGBM kazanma olasiligi (lgbm_5y_prob) ve skorunu (lgbm_5y_score: 35-99) hesaplar.
"""
import json
import math
import os
import re
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
HIST_DB = ROOT / "data" / "tarihsel" / "tarihsel.db"
MODEL_PATH = ROOT / "data" / "tarihsel" / "model_lgb.txt"
META_PATH = ROOT / "data" / "tarihsel" / "model_meta.json"

FEATURES = [
    "n_kosu", "kazanma_orani", "ilk3_orani", "son_sira_pct", "ort_sira_pct_3", "ort_sira_pct_5",
    "ort_fark_3", "son_fark", "gun_ara", "hiz_son", "hiz_ort3", "hiz_en_iyi5", "hiz_ort3_rel",
    "ayni_pist_n", "ayni_pist_kazanma", "ayni_mesafe_sira_pct", "mesafe_degisim",
    "siklet", "siklet_rel", "siklet_degisim", "hp", "hp_rel", "hp_degisim", "yas", "erkek",
    "start", "start_pct", "at_sayisi", "mesafe", "pist_kod", "irk_arap",
    "jokey_kazanma", "jokey_n", "antrenor_kazanma", "antrenor_n", "jokey_degisti",
    "son_ganyan_log",
]
PIST_MAP = {"Kum": 0.0, "Çim": 1.0, "Sentetik": 2.0}
SEHIR_TO_ID = {
    "ADANA": 1, "IZMIR": 2, "ISTANBUL": 3, "BURSA": 4, "ANKARA": 5,
    "SANLIURFA": 6, "ELAZIG": 7, "DIYARBAKIR": 8, "KOCAELI": 9, "ANTALYA": 10
}


def norm_name(s):
    if not s:
        return ""
    tr = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    return " ".join(str(s).translate(tr).upper().split())


def norm_pist_title(p):
    pl = (p or "").lower()
    if "sentetik" in pl:
        return "Sentetik"
    if "çim" in pl or "cim" in pl:
        return "Çim"
    return "Kum"


def parse_int(val, default=0):
    s = re.sub(r"[^0-9]", "", str(val or ""))
    return int(s) if s else default


def parse_float(val, default=np.nan):
    if val is None:
        return default
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(val))
    return float(m.group().replace(",", ".")) if m else default


def parse_date_obj(t):
    t = (t or "").strip()
    try:
        if "." in t and len(t) >= 10:
            return datetime.strptime(t[:10], "%d.%m.%Y")
        if "-" in t and len(t) >= 10:
            return datetime.strptime(t[:10], "%Y-%m-%d")
    except Exception:
        pass
    return datetime.now()


def build_5y_lookups():
    con = sqlite3.connect(HIST_DB)
    cur = con.cursor()

    # 1. Standart sure: (sehir_id, pist, mesafe) kazanan ortalama derecesi
    cur.execute("""
        SELECT k.sehir_id, k.pist, k.mesafe, AVG(s.derece_sn), COUNT(*)
        FROM sonuc s JOIN kosu k ON k.id = s.kosu
        WHERE s.sira = 1 AND s.derece_sn IS NOT NULL AND s.derece_sn > 20
        GROUP BY k.sehir_id, k.pist, k.mesafe
        HAVING COUNT(*) >= 3
    """)
    std_sure = {(sid, pist, int(mes or 0)): float(avg_sn) for sid, pist, mes, avg_sn, _ in cur.fetchall()}

    # 2. Jokey ve Antrenor 5 yillik oranlari (prior_n=30)
    cur.execute("SELECT jokey, COUNT(*), SUM(CASE WHEN sira=1 THEN 1 ELSE 0 END) FROM sonuc WHERE jokey IS NOT NULL GROUP BY jokey")
    j_stats = {}
    for j, cnt, wins in cur.fetchall():
        jn = norm_name(j)
        if jn:
            prev = j_stats.get(jn, [0, 0])
            j_stats[jn] = [prev[0] + cnt, prev[1] + (wins or 0)]

    cur.execute("SELECT antrenor, COUNT(*), SUM(CASE WHEN sira=1 THEN 1 ELSE 0 END) FROM sonuc WHERE antrenor IS NOT NULL GROUP BY antrenor")
    t_stats = {}
    for a, cnt, wins in cur.fetchall():
        an = norm_name(a)
        if an:
            prev = t_stats.get(an, [0, 0])
            t_stats[an] = [prev[0] + cnt, prev[1] + (wins or 0)]

    # 3. At bazli 5 yillik gecmis (sadece son 15 kosu + toplam ozet)
    cur.execute("""
        SELECT s.at_isim, k.tarih, k.sehir_id, k.pist, k.mesafe, k.at_sayisi,
               s.sira, s.derece_sn, s.fark_boy, s.siklet, s.hp, s.jokey, s.ganyan
        FROM sonuc s JOIN kosu k ON k.id = s.kosu
        WHERE s.at_isim IS NOT NULL
        ORDER BY k.tarih ASC, k.kosu_no ASC
    """)
    horse_hist = defaultdict(list)
    for row in cur.fetchall():
        at_isim, tarih, sid, pist, mes, n_at, sira, dsn, fark, sik, hp, jok, gan = row
        hn = norm_name(at_isim)
        if not hn:
            continue
        mes_i = int(mes or 0)
        ss = std_sure.get((sid, pist, mes_i))
        hiz = ((ss - dsn) / mes_i * 1000.0) if (ss and dsn and mes_i > 0) else np.nan
        sira_pct = ((sira - 1) / max(1, (n_at or 10) - 1)) if sira else np.nan
        fark_c = 0.0 if sira == 1 else (min(30.0, float(fark)) if fark is not None else np.nan)
        horse_hist[hn].append({
            "tarih": tarih,
            "pist": pist,
            "mesafe": mes_i,
            "sira": sira,
            "sira_pct": sira_pct,
            "fark": fark_c,
            "hiz": hiz,
            "siklet": float(sik) if sik is not None else np.nan,
            "hp": float(hp) if hp is not None else np.nan,
            "jokey": norm_name(jok),
            "ganyan": float(gan) if gan and gan > 1.0 else np.nan,
        })
    con.close()
    return horse_hist, j_stats, t_stats


def score_bulten_file(path, model, horse_hist, j_stats, t_stats):
    if not os.path.exists(path):
        return 0
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    race_date = parse_date_obj(data.get("tarih"))
    race_iso = race_date.strftime("%Y-%m-%d")
    scored_horses = 0

    for hip in data.get("hipodromlar", []):
        sehir_norm = norm_name(hip.get("sehir") or hip.get("isim"))
        sid = next((v for k, v in SEHIR_TO_ID.items() if k in sehir_norm), 0)
        for kosu in hip.get("kosular", []):
            atlar = kosu.get("atlar", [])
            if not atlar:
                continue
            mesafe = parse_int(kosu.get("mesafe"), 1400)
            pist = norm_pist_title(kosu.get("pist") or kosu.get("pist_turu"))
            pist_kod = PIST_MAP.get(pist, 0.0)
            cins_txt = (kosu.get("grup_sinifi") or kosu.get("kosu_cinsi") or "").lower()
            irk_arap = 1.0 if "arap" in cins_txt else 0.0
            n_at = len(atlar)

            rows = []
            for at in atlar:
                hn = norm_name(at.get("isim"))
                jn = norm_name(at.get("jokey"))
                an = norm_name(at.get("antrenor"))
                # Sadece bugunden onceki kosular (sifir sizinti)
                past = [r for r in horse_hist.get(hn, []) if r["tarih"] < race_iso]
                n_kosu = len(past)
                wins = sum(1 for r in past if r["sira"] == 1)
                ilk3 = sum(1 for r in past if r["sira"] and r["sira"] <= 3)
                kazanma_orani = (wins + 0.1) / (n_kosu + 1.0)
                ilk3_orani = (ilk3 + 0.3) / (n_kosu + 1.0)

                last = past[-1] if past else None
                sp_all = [r["sira_pct"] for r in past if not math.isnan(r["sira_pct"])]
                son_sira_pct = sp_all[-1] if sp_all else np.nan
                ort_sira_pct_3 = float(np.mean(sp_all[-3:])) if sp_all else np.nan
                ort_sira_pct_5 = float(np.mean(sp_all[-5:])) if sp_all else np.nan

                f_all = [r["fark"] for r in past if not math.isnan(r["fark"])]
                son_fark = f_all[-1] if f_all else np.nan
                ort_fark_3 = float(np.mean(f_all[-3:])) if f_all else np.nan

                if last:
                    try:
                        gun_ara = float((race_date - datetime.strptime(last["tarih"], "%Y-%m-%d")).days)
                    except Exception:
                        gun_ara = parse_float(at.get("dinlenme_gunu"), 21.0)
                else:
                    gun_ara = parse_float(at.get("dinlenme_gunu"), np.nan)

                h_all = [r["hiz"] for r in past if not math.isnan(r["hiz"])]
                hiz_son = h_all[-1] if h_all else np.nan
                hiz_ort3 = float(np.mean(h_all[-3:])) if h_all else np.nan
                hiz_en_iyi5 = float(np.max(h_all[-5:])) if h_all else np.nan

                p_past = [r for r in past if r["pist"] == pist]
                ayni_pist_n = len(p_past)
                ayni_pist_kazanma = (sum(1 for r in p_past if r["sira"] == 1) + 0.1) / (ayni_pist_n + 1.0)

                mb = mesafe // 400
                m_past = [r["sira_pct"] for r in past if (r["mesafe"] // 400) == mb and not math.isnan(r["sira_pct"])]
                ayni_mesafe_sira_pct = float(np.mean(m_past)) if m_past else np.nan

                siklet = parse_float(at.get("siklet"), 56.0)
                hp = parse_float(at.get("handikap"), np.nan)
                mesafe_degisim = (mesafe - last["mesafe"]) if last else np.nan
                siklet_degisim = (siklet - last["siklet"]) if (last and not math.isnan(last["siklet"])) else np.nan
                hp_degisim = (hp - last["hp"]) if (last and not math.isnan(hp) and not math.isnan(last["hp"])) else np.nan
                jokey_degisti = (1.0 if (last and jn != last["jokey"]) else 0.0) if n_kosu > 0 else np.nan
                son_ganyan_log = math.log(max(1.01, last["ganyan"])) if (last and not math.isnan(last["ganyan"])) else np.nan

                yas_txt = str(at.get("yas") or "")
                yas = parse_float(yas_txt, 4.0)
                erkek = 1.0 if any(c in yas_txt.lower() for c in ("e", "a")) and "k" not in yas_txt.lower() else 0.0
                start = parse_float(at.get("kulvar") or at.get("start_no") or at.get("no"), 5.0)
                start_pct = (start - 1.0) / max(1.0, n_at - 1.0)

                jc, jw = j_stats.get(jn, [0, 0])
                jokey_kazanma = (jw + 30.0 * 0.10) / (jc + 30.0)
                tc, tw = t_stats.get(an, [0, 0])
                antrenor_kazanma = (tw + 30.0 * 0.10) / (tc + 30.0)

                rows.append({
                    "n_kosu": n_kosu, "kazanma_orani": kazanma_orani, "ilk3_orani": ilk3_orani,
                    "son_sira_pct": son_sira_pct, "ort_sira_pct_3": ort_sira_pct_3, "ort_sira_pct_5": ort_sira_pct_5,
                    "ort_fark_3": ort_fark_3, "son_fark": son_fark, "gun_ara": gun_ara,
                    "hiz_son": hiz_son, "hiz_ort3": hiz_ort3, "hiz_en_iyi5": hiz_en_iyi5, "hiz_ort3_rel": np.nan,
                    "ayni_pist_n": ayni_pist_n, "ayni_pist_kazanma": ayni_pist_kazanma,
                    "ayni_mesafe_sira_pct": ayni_mesafe_sira_pct, "mesafe_degisim": mesafe_degisim,
                    "siklet": siklet, "siklet_rel": np.nan, "siklet_degisim": siklet_degisim,
                    "hp": hp, "hp_rel": np.nan, "hp_degisim": hp_degisim,
                    "yas": yas, "erkek": erkek, "start": start, "start_pct": start_pct,
                    "at_sayisi": n_at, "mesafe": mesafe, "pist_kod": pist_kod, "irk_arap": irk_arap,
                    "jokey_kazanma": jokey_kazanma, "jokey_n": jc,
                    "antrenor_kazanma": antrenor_kazanma, "antrenor_n": tc,
                    "jokey_degisti": jokey_degisti, "son_ganyan_log": son_ganyan_log,
                })

            df_r = pd.DataFrame(rows)
            df_r["siklet_rel"] = df_r["siklet"] - df_r["siklet"].mean()
            df_r["hp_rel"] = df_r["hp"] - df_r["hp"].mean()
            df_r["hiz_ort3_rel"] = df_r["hiz_ort3"] - df_r["hiz_ort3"].mean()

            raw_scores = model.predict(df_r[FEATURES], raw_score=True)
            # Softmax olasilik & 35..98 puan haritalama
            mx = float(np.max(raw_scores))
            exps = np.exp(raw_scores - mx)
            probs = exps / float(np.sum(exps))
            for at, p in zip(atlar, probs):
                p_f = float(p)
                sc_5y = int(round(max(35.0, min(98.0, 67.0 + math.log(max(0.01, p_f) / 0.10) * 16.5))))
                at["lgbm_5y_prob"] = round(p_f * 100.0, 1)
                at["lgbm_5y_score"] = sc_5y
                scored_horses += 1

    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return scored_horses


def main():
    if not MODEL_PATH.exists() or not HIST_DB.exists():
        print("UYARI: 5 yillik LightGBM modeli veya tarihsel.db bulunamadi, atlandi.")
        return
    model = lgb.Booster(model_file=str(MODEL_PATH))
    horse_hist, j_stats, t_stats = build_5y_lookups()
    print(f"5 Yillik LightGBM Koprusu: {len(horse_hist)} at, {len(j_stats)} jokey, {len(t_stats)} antrenor yuklendi.")
    for fn in ("bulten_bugun.json", "bulten_yarin.json", "bulten_dun.json"):
        p = ROOT / "public" / "data" / fn
        if p.exists():
            cnt = score_bulten_file(str(p), model, horse_hist, j_stats, t_stats)
            print(f"  {fn}: {cnt} at 5-Yillik LightGBM ile puanlandi.")


if __name__ == "__main__":
    main()
