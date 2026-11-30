"""
Surpriz (deger) modeli: AGF'nin kucumsedigi atlari bulmaya calisir.

Model AGF'yi de girdi olarak gorur (log pAGF), boylece AGF'nin zaten bildigini tekrar etmez;
yalnizca AGF'den SAPMAYI ogrenir. Her test yili icin yalnizca onceki yillarla egitilir.

Test: AGF'si dusuk (<%10) olup modelin AGF'den en az K kat daha sansli gordugu atlara
1 TL ganyan oynansaydi gercek odemelerle ne kadar geri gelirdi? (%100 ustu = kar)
Ayrica ayni isaretlerle altili: surpriz atlari kupona zorla ekleyen kuponun gercek ikramiyelerle
kar/zarari.

Kullanim: python -X utf8 tools/surpriz_model.py
"""
import json
import sys
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tarihsel_model as tm  # noqa: E402

FEATS = tm.FEATURES + ["log_agf", "agf_sira_rel"]
ESIKLER = [1.5, 2.0, 3.0]


def prep(df):
    df = df.copy()
    df["log_agf"] = np.log(df["p_pazar"])
    df["agf_sira_rel"] = df.groupby("kosu")["p_pazar"].rank(ascending=False) / df["at_sayisi"].clip(lower=1)
    return df


def train(tr):
    p = dict(tm.LGB_PARAMS, learning_rate=0.02, num_leaves=15, min_data_in_leaf=400)
    return lgb.train(p, lgb.Dataset(tr[FEATS], tr["kazandi"]), num_boost_round=500)


def kalibre(va, f):
    """yaris ici softmax sicakligi"""
    return tm.fit_temp(va, f)


def ganyan_testi(te):
    out = {}
    base = te[(te["p_pazar"] < 0.10) & te["ganyan"].notna()]
    out["tum_dusuk_agf"] = ozet(base)
    for k in ESIKLER:
        sel = base[base["p_surpriz"] >= k * base["p_pazar"]]
        out[f"model_{k}x"] = ozet(sel)
    return out


def ozet(s):
    n = len(s)
    if n == 0:
        return {"at": 0}
    kazanc = float(np.where(s["kazandi"] == 1, s["ganyan"], 0).sum())
    return {"at": int(n), "kazanan": int(s["kazandi"].sum()),
            "agf_beklenen_kazanan": round(float(s["p_pazar"].sum()), 1),
            "geri_donus_pct": round(100 * kazanc / n, 1)}


def main():
    df = prep(tm.features(tm.load()))
    paketler = tm.load_altili()
    print(f"{df['kosu'].nunique()} kosu", flush=True)
    rapor = []
    for Y in sorted(df["tarih"].dt.year.unique()):
        y0 = pd.Timestamp(f"{Y}-01-01"); v0 = y0 - pd.DateOffset(months=6)
        tr, va = df[df["tarih"] < v0], df[(df["tarih"] >= v0) & (df["tarih"] < y0)]
        te = df[(df["tarih"] >= y0) & (df["tarih"] < pd.Timestamp(f"{Y + 1}-01-01"))].copy()
        if tr["kosu"].nunique() < 2000 or va["kosu"].nunique() < 300 or te["kosu"].nunique() < 100:
            continue
        m = train(tr)
        T = kalibre(va, m.predict(va[FEATS], raw_score=True))
        te["p_surpriz"] = tm.race_softmax(te, T * m.predict(te[FEATS], raw_score=True))
        row = {"yil": int(Y), "test_kosu": int(te["kosu"].nunique()),
               "logloss_agf": round(tm.logloss(te, te["p_pazar"].values), 4),
               "logloss_surpriz": round(tm.logloss(te, te["p_surpriz"].values), 4),
               "ganyan": ganyan_testi(te)}
        pky = paketler[(paketler["tarih"] >= y0) & (paketler["tarih"] < pd.Timestamp(f"{Y + 1}-01-01"))]
        row["altili_surpriz_500"] = tm.altili_kar(te, "p_surpriz", pky, butceler=(500,))["500"]
        row["altili_agf_500"] = tm.altili_kar(te, "p_pazar", pky, butceler=(500,))["500"]
        rapor.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    (tm.OUT_DIR / "surpriz_rapor.json").write_text(json.dumps(rapor, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
