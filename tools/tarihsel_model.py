"""
5 yillik TJK verisiyle model egitimi ve ileriye donuk (walk-forward) test.

Asama 1 (temel model): LightGBM, AGF/ganyan'i GORMEDEN atin gecmisinden ve kosu kosullarindan
         "kazanma gucu" puani (log-odds) uretir. Butun ozellikler yalnizca kosu gununden ONCEKI
         verilerle hesaplanir (sizinti yok).
Asama 2 (birlestirme): p ~ exp(a*log(pAGF) + b*puan) kosullu logit; a, b ayri bir donemde ogrenilir.

Test: her test yili Y icin
   temel model  : tarih < Y-6ay ile egitilir
   birlestirme  : [Y-6ay, Y) donemiyle ogrenilir
   test         : Y yili (model bu yili hic gormez)
Olculer: log-loss, 1. sirayi bilme, altili simulasyonu (her hipodrom-gunun son 6 kosusu,
akilli kupon), AGF ile kiyas.

Kullanim:
  python -X utf8 tools/tarihsel_model.py            -> test raporu (data/tarihsel/rapor.json)
  python -X utf8 tools/tarihsel_model.py --final    -> tum veriyle son modeli egitip kaydeder
"""
import json
import math
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from scipy.optimize import minimize

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
DB = ROOT / "data" / "tarihsel" / "tarihsel.db"
OUT_DIR = ROOT / "data" / "tarihsel"

FEATURES = [
    "n_kosu", "kazanma_orani", "ilk3_orani", "son_sira_pct", "ort_sira_pct_3", "ort_sira_pct_5",
    "ort_fark_3", "son_fark", "gun_ara", "hiz_son", "hiz_ort3", "hiz_en_iyi5", "hiz_ort3_rel",
    "ayni_pist_n", "ayni_pist_kazanma", "ayni_mesafe_sira_pct", "mesafe_degisim",
    "siklet", "siklet_rel", "siklet_degisim", "hp", "hp_rel", "hp_degisim", "yas", "erkek",
    "start", "start_pct", "at_sayisi", "mesafe", "pist_kod", "irk_arap",
    "jokey_kazanma", "jokey_n", "antrenor_kazanma", "antrenor_n", "jokey_degisti",
    "son_ganyan_log",
]
PIST = {"Kum": 0, "Çim": 1, "Sentetik": 2}


# ── Veri ve ozellikler ───────────────────────────────────────────────────
def load():
    con = sqlite3.connect(DB)
    df = pd.read_sql_query("""
        SELECT s.*, k.tarih, k.sehir_id, k.sehir, k.kosu_no, k.mesafe, k.pist, k.irk, k.kosu_cinsi, k.at_sayisi
        FROM sonuc s JOIN kosu k ON k.id = s.kosu
    """, con)
    con.close()
    df["tarih"] = pd.to_datetime(df["tarih"])
    df = df[df["at_id"].notna()].copy()
    # sirasi olmayan (kosmaz/dusen) atlar: kazanamadi say ama siralama istatistiklerinde kullanma
    df["kazandi"] = (df["sira"] == 1).astype(int)
    df["sira_pct"] = (df["sira"] - 1) / (df["at_sayisi"] - 1).clip(lower=1)
    df = df.sort_values(["tarih", "sehir_id", "kosu_no", "at_no"]).reset_index(drop=True)
    return df


def date_cum(df, key, val, out, prior_n=20.0, prior_rate=None):
    """key bazinda, ayni gun haric ONCEKI gunlerin toplam val / sayi orani (shrink'li)."""
    g = df.groupby([key, "tarih"])[val].agg(["sum", "count"]).reset_index().sort_values([key, "tarih"])
    g["cs"] = g.groupby(key)["sum"].cumsum() - g["sum"]
    g["cn"] = g.groupby(key)["count"].cumsum() - g["count"]
    pr = prior_rate if prior_rate is not None else df[val].mean()
    g[out] = (g["cs"] + prior_n * pr) / (g["cn"] + prior_n)
    g[out + "_n"] = g["cn"]
    return df.merge(g[[key, "tarih", out, out + "_n"]], on=[key, "tarih"], how="left")


def features(df):
    df = df.copy()
    # Standart sure: (sehir, pist, mesafe) icin onceki gunlerdeki kazanan derecelerinin ortalamasi
    df["skey"] = df["sehir_id"].astype(str) + "|" + df["pist"].fillna("?") + "|" + df["mesafe"].fillna(0).astype(int).astype(str)
    w = df[(df["sira"] == 1) & df["derece_sn"].notna()]
    st = w.groupby(["skey", "tarih"])["derece_sn"].agg(["sum", "count"]).reset_index().sort_values(["skey", "tarih"])
    st["cs"] = st.groupby("skey")["sum"].cumsum() - st["sum"]
    st["cn"] = st.groupby("skey")["count"].cumsum() - st["count"]
    st["std_sure"] = np.where(st["cn"] >= 3, st["cs"] / st["cn"].clip(lower=1), np.nan)
    df = pd.merge_asof(df.sort_values("tarih"), st[["skey", "tarih", "std_sure"]].sort_values("tarih"),
                       on="tarih", by="skey", direction="backward", allow_exact_matches=True)
    # ayni gunun kazananini kullanmamak icin: merge_asof esit tarihi alir ama std_sure o gunun ONCESIyle hesaplandi
    df["hiz"] = (df["std_sure"] - df["derece_sn"]) / df["mesafe"] * 1000.0  # km basina saniye ustunlugu
    df = df.sort_values(["tarih", "sehir_id", "kosu_no", "at_no"]).reset_index(drop=True)

    # At gecmisi (shift ile yalnizca onceki kosular)
    g = df.groupby("at_id", sort=False)
    sh = lambda c: g[c].shift(1)
    df["n_kosu"] = g.cumcount()
    df["kazanma_orani"] = (g["kazandi"].cumsum() - df["kazandi"] + 0.1 * 1) / (df["n_kosu"] + 1)
    ilk3 = (df["sira"] <= 3).astype(float)
    df["_ilk3"] = ilk3
    df["ilk3_orani"] = (df.groupby("at_id")["_ilk3"].cumsum() - ilk3 + 0.3) / (df["n_kosu"] + 1)
    df["son_sira_pct"] = sh("sira_pct")
    df["ort_sira_pct_3"] = g["sira_pct"].transform(lambda s: s.shift(1).rolling(3, min_periods=1).mean())
    df["ort_sira_pct_5"] = g["sira_pct"].transform(lambda s: s.shift(1).rolling(5, min_periods=1).mean())
    fark = df["fark_boy"].where(df["sira"] != 1, 0.0).clip(upper=30)
    df["_fark"] = fark
    df["ort_fark_3"] = df.groupby("at_id")["_fark"].transform(lambda s: s.shift(1).rolling(3, min_periods=1).mean())
    df["son_fark"] = df.groupby("at_id")["_fark"].shift(1)
    df["gun_ara"] = (df["tarih"] - sh("tarih")).dt.days
    df["hiz_son"] = sh("hiz")
    df["hiz_ort3"] = g["hiz"].transform(lambda s: s.shift(1).rolling(3, min_periods=1).mean())
    df["hiz_en_iyi5"] = g["hiz"].transform(lambda s: s.shift(1).rolling(5, min_periods=1).max())
    df["mesafe_degisim"] = df["mesafe"] - sh("mesafe")
    df["siklet_degisim"] = df["siklet"] - sh("siklet")
    df["hp_degisim"] = df["hp"] - sh("hp")
    df["jokey_degisti"] = (df["jokey_id"] != sh("jokey_id")).astype(float).where(df["n_kosu"] > 0)
    df["son_ganyan_log"] = np.log(sh("ganyan").clip(lower=1.01))

    # Ayni pist / benzer mesafe gecmisi
    df["_pk"] = df["at_id"].astype(str) + "|" + df["pist"].fillna("?")
    gp = df.groupby("_pk", sort=False)
    df["ayni_pist_n"] = gp.cumcount()
    df["ayni_pist_kazanma"] = (gp["kazandi"].cumsum() - df["kazandi"] + 0.1) / (df["ayni_pist_n"] + 1)
    df["_mb"] = df["at_id"].astype(str) + "|" + (df["mesafe"].fillna(0) // 400).astype(int).astype(str)
    df["ayni_mesafe_sira_pct"] = df.groupby("_mb", sort=False)["sira_pct"].transform(
        lambda s: s.shift(1).expanding().mean())

    # Jokey / antrenor (onceki gunler)
    df = date_cum(df, "jokey_id", "kazandi", "jokey_kazanma", prior_n=30)
    df = date_cum(df, "antrenor_id", "kazandi", "antrenor_kazanma", prior_n=30)
    df = df.rename(columns={"jokey_kazanma_n": "jokey_n", "antrenor_kazanma_n": "antrenor_n"})

    # Kosu ici goreli ozellikler
    rk = df.groupby("kosu")
    df["siklet_rel"] = df["siklet"] - rk["siklet"].transform("mean")
    df["hp_rel"] = df["hp"] - rk["hp"].transform("mean")
    df["hiz_ort3_rel"] = df["hiz_ort3"] - rk["hiz_ort3"].transform("mean")
    df["start_pct"] = (df["start"] - 1) / (df["at_sayisi"] - 1).clip(lower=1)
    df["erkek"] = df["cinsiyet"].isin(["e", "a", "ae"]).astype(float)
    df["pist_kod"] = df["pist"].map(PIST).astype(float)
    df["irk_arap"] = (df["irk"] == "Arap").astype(float)

    # Pazar olasiligi (AGF, yoksa ganyan)
    agf_tot = rk["agf_pct"].transform("sum")
    p_agf = df["agf_pct"] / agf_tot
    inv = 1.0 / df["ganyan"].where(df["ganyan"] > 1)
    p_gny = inv / df.assign(_i=inv).groupby("kosu")["_i"].transform("sum")
    use_agf = (agf_tot >= 50) & df["agf_pct"].notna()
    df["p_pazar"] = np.where(use_agf, p_agf, p_gny)
    df["p_pazar"] = df["p_pazar"].fillna(0.003).clip(lower=0.003)
    df["p_pazar"] = df["p_pazar"] / df.groupby("kosu")["p_pazar"].transform("sum")
    df["p_ganyan"] = p_gny.fillna(0.003).clip(lower=0.003)
    df["p_ganyan"] = df["p_ganyan"] / df.groupby("kosu")["p_ganyan"].transform("sum")
    return df


# ── Kosullu logit yardimcilari ───────────────────────────────────────────
def race_softmax(df, u):
    e = np.exp(u - df.assign(_u=u).groupby("kosu")["_u"].transform("max").values)
    return e / df.assign(_e=e).groupby("kosu")["_e"].transform("sum").values


def logloss(df, p):
    w = df["kazandi"].values == 1
    return float(-np.log(np.clip(p[w], 1e-9, 1)).mean())


def fit_blend(df, f):
    lm = np.log(df["p_pazar"].values)

    def nll(x):
        return logloss(df, race_softmax(df, x[0] * lm + x[1] * f))
    r = minimize(nll, x0=[1.0, 0.1], method="Nelder-Mead", options={"xatol": 1e-3, "fatol": 1e-5})
    return r.x


def fit_temp(df, f):
    def nll(x):
        return logloss(df, race_softmax(df, x[0] * f))
    return minimize(nll, x0=[1.0], method="Nelder-Mead").x[0]


def top1(df, p):
    d = df.assign(_p=p)
    idx = d.groupby("kosu")["_p"].idxmax()
    return float(d.loc[idx, "kazandi"].mean())


LGB_PARAMS = dict(objective="binary", learning_rate=0.03, num_leaves=31, min_data_in_leaf=200,
                  feature_fraction=0.8, bagging_fraction=0.8, bagging_freq=1, lambda_l2=5.0, verbose=-1)


def train_stage1(tr):
    ds = lgb.Dataset(tr[FEATURES], tr["kazandi"])
    return lgb.train(LGB_PARAMS, ds, num_boost_round=600)


# ── Altili simulasyonu ────────────────────────────────────────────────────
def altili_sim(te, pcol, butceler=(500, 2500)):
    import olasilik_kupon as ok
    res = {B: {"tutan": 0, "paket": 0, "beklenen": 0.0, "maliyet": 0.0} for B in butceler}
    for (_, _), day in te.groupby([te["tarih"].dt.date, "sehir_id"]):
        nos = sorted(day["kosu_no"].unique())
        if len(nos) < 6:
            continue
        legs_df = [day[day["kosu_no"] == n] for n in nos[-6:]]
        unit = 1.25 if day["sehir"].iloc[0] in ("İstanbul", "Ankara", "İzmir", "Bursa", "Adana", "Antalya", "Kocaeli") else 1.0
        legs = [sorted(zip(l["at_no"].astype(int), l[pcol]), key=lambda x: -x[1]) for l in legs_df]
        winners = [set(l.loc[l["kazandi"] == 1, "at_no"].astype(int)) for l in legs_df]
        if any(not w for w in winners):
            continue
        for B in butceler:
            secim, maliyet, ptut = ok.optimize(legs, B, unit)
            hit = all(any(n in w for n in s) for s, w in zip(secim, winners))
            r = res[B]
            r["paket"] += 1; r["tutan"] += int(hit); r["beklenen"] += ptut; r["maliyet"] += maliyet
    return {str(B): {k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items()} for B, r in res.items()}


BUYUK_SEHIR = ("İstanbul", "Ankara", "İzmir", "Bursa", "Adana", "Antalya", "Kocaeli")


def load_altili():
    con = sqlite3.connect(DB)
    try:
        a = pd.read_sql_query("SELECT * FROM altili", con)
    except Exception:
        a = pd.DataFrame(columns=["tarih", "sehir_id", "paket_no", "bitis_kosu", "kombinasyon", "ikramiye"])
    con.close()
    a["tarih"] = pd.to_datetime(a["tarih"])
    return a


def altili_kar(te, pcol, paketler, butceler=(100, 500, 2500)):
    """Gercek TJK altili paketleri ve odenen ikramiyelerle kar/zarar.
    Varsayim: gosterilen ikramiye bir kolon (bir kombinasyon) icindir; maliyet = kolon sayisi x birim fiyat."""
    import olasilik_kupon as ok
    res = {B: {"paket": 0, "tutan": 0, "maliyet": 0.0, "kazanc": 0.0} for B in butceler}
    by_race = {k: g for k, g in te.groupby([te["tarih"].dt.normalize(), "sehir_id", "kosu_no"])}
    for _, pk in paketler.iterrows():
        d = pk["tarih"].normalize()
        nos = range(int(pk["bitis_kosu"]) - 5, int(pk["bitis_kosu"]) + 1)
        legs_df = [by_race.get((d, int(pk["sehir_id"]), n)) for n in nos]
        if any(l is None or l.empty for l in legs_df):
            continue
        winners = [set(l.loc[l["kazandi"] == 1, "at_no"].astype(int)) for l in legs_df]
        if any(not w for w in winners):
            continue
        unit = 1.25 if legs_df[0]["sehir"].iloc[0] in BUYUK_SEHIR else 1.0
        legs = [sorted(zip(l["at_no"].astype(int), l[pcol]), key=lambda x: -x[1]) for l in legs_df]
        for B in butceler:
            secim, maliyet, _ = ok.optimize(legs, B, unit)
            hit = all(any(n in w for n in s) for s, w in zip(secim, winners))
            r = res[B]
            r["paket"] += 1; r["maliyet"] += maliyet
            if hit:
                r["tutan"] += 1; r["kazanc"] += float(pk["ikramiye"])
    out = {}
    for B, r in res.items():
        out[str(B)] = {"paket": r["paket"], "tutan": r["tutan"], "maliyet": round(r["maliyet"]), "kazanc": round(r["kazanc"]),
                       "net": round(r["kazanc"] - r["maliyet"]),
                       "geri_donus_pct": round(100 * r["kazanc"] / r["maliyet"], 1) if r["maliyet"] else None}
    return out


def walk_forward(df):
    paketler = load_altili()
    df = df[df["n_kosu"] >= 0]
    years = sorted(df["tarih"].dt.year.unique())
    rapor = []
    for Y in years:
        y0 = pd.Timestamp(f"{Y}-01-01")
        v0 = y0 - pd.DateOffset(months=6)
        tr = df[df["tarih"] < v0]
        va = df[(df["tarih"] >= v0) & (df["tarih"] < y0)]
        te = df[(df["tarih"] >= y0) & (df["tarih"] < pd.Timestamp(f"{Y + 1}-01-01"))]
        if tr["kosu"].nunique() < 2000 or va["kosu"].nunique() < 300 or te["kosu"].nunique() < 100:
            continue
        m = train_stage1(tr)
        fva = m.predict(va[FEATURES], raw_score=True)
        fte = m.predict(te[FEATURES], raw_score=True)
        a, b = fit_blend(va, fva)
        T = fit_temp(va, fva)
        te = te.copy()
        te["p_model"] = race_softmax(te, T * fte)
        te["p_birlesik"] = race_softmax(te, a * np.log(te["p_pazar"].values) + b * fte)
        row = {
            "yil": int(Y), "egitim_kosu": int(tr["kosu"].nunique()), "test_kosu": int(te["kosu"].nunique()),
            "a_pazar": round(float(a), 3), "b_model": round(float(b), 3),
            "logloss": {k: round(logloss(te, te[k].values), 4) for k in ("p_pazar", "p_ganyan", "p_model", "p_birlesik")},
            "ilk1": {k: round(top1(te, te[k].values), 4) for k in ("p_pazar", "p_ganyan", "p_model", "p_birlesik")},
        }
        pky = paketler[(paketler["tarih"] >= y0) & (paketler["tarih"] < pd.Timestamp(f"{Y + 1}-01-01"))]
        row["altili_paket_sayisi"] = int(len(pky))
        row["altili_ort_ikramiye"] = round(float(pky["ikramiye"].mean()), 2) if len(pky) else None
        row["altili_medyan_ikramiye"] = round(float(pky["ikramiye"].median()), 2) if len(pky) else None
        row["kar_agf"] = altili_kar(te, "p_pazar", pky)
        row["kar_birlesik"] = altili_kar(te, "p_birlesik", pky)
        rapor.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    return rapor


def main():
    df = features(load())
    print(f"{df['kosu'].nunique()} kosu, {len(df)} at satiri, {df['tarih'].min().date()} - {df['tarih'].max().date()}", flush=True)
    if "--final" in sys.argv:
        cut = df["tarih"].max() - pd.DateOffset(months=6)
        m = train_stage1(df[df["tarih"] < cut])
        va = df[df["tarih"] >= cut]
        a, b = fit_blend(va, m.predict(va[FEATURES], raw_score=True))
        m = train_stage1(df)  # son model tum veriyle
        m.save_model(str(OUT_DIR / "model_lgb.txt"))
        imp = sorted(zip(FEATURES, m.feature_importance("gain")), key=lambda x: -x[1])
        (OUT_DIR / "model_meta.json").write_text(json.dumps({
            "a_pazar": float(a), "b_model": float(b), "ozellikler": FEATURES,
            "onem": [[f, round(float(v), 1)] for f, v in imp], "egitim_sonu": str(df["tarih"].max().date()),
            "zaman": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False, indent=1), encoding="utf-8")
        print("Final model kaydedildi. a=%.3f b=%.3f" % (a, b))
        print("En onemli ozellikler:", imp[:12])
        return
    rapor = walk_forward(df)
    (OUT_DIR / "rapor.json").write_text(json.dumps(rapor, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
