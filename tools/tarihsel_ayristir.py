"""
Indirilmis tarihsel TJK sonuc sayfalarini (data/tarihsel/html/*.html.gz) ayristirip
data/tarihsel/tarihsel.db'ye yazar. Her calistirmada tablolari bastan kurar.

Tablolar:
  kosu  : tarih, sehir_id, sehir, kosu_no, kosu_kodu, mesafe, pist, irk, kosu_cinsi, config, at_sayisi
  sonuc : kosu (FK), at_id, at_no, at_isim, sira, yas, cinsiyet, siklet, jokey(_id), sahip,
          antrenor(_id), derece_sn, ganyan, agf_pct, agf_sira, start, fark_boy, gec_cikis_boy, hp
"""
import gzip
import re
import sqlite3
import sys
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tjk_scraper.parser import (  # noqa: E402
    parse_clean_float, parse_degree_to_seconds, parse_late_break_lengths, parse_margin_to_lengths,
)

HTML_DIR = ROOT / "data" / "tarihsel" / "html"
DB = ROOT / "data" / "tarihsel" / "tarihsel.db"

SEHIR = {"1": "Adana", "2": "İzmir", "3": "İstanbul", "4": "Bursa", "5": "Ankara", "6": "Şanlıurfa",
         "7": "Elazığ", "8": "Diyarbakır", "9": "Kocaeli", "10": "Antalya"}

ALTILI_RE = re.compile(r"(?:(\d)\.\s*)?6'LI GANYAN\s+([0-9,/]+)\s+([0-9.]+,\d{2})\s*₺")

COLS = {"S": "sira", "At İsmi": "at", "Yaş": "yas", "Sıklet": "siklet", "Jokey": "jokey", "Sahip": "sahip",
        "Antrenörü": "antrenor", "Derece": "derece", "Gny": "ganyan", "AGF": "agf", "St": "start",
        "Fark": "fark", "G. Çık.": "gec", "HP": "hp"}


def num(s):
    m = re.search(r"-?\d+(?:[.,]\d+)?", s or "")
    return float(m.group().replace(",", ".")) if m else None


def link_id(td, key):
    a = td.find("a", href=lambda h: h and key in h) if td else None
    m = re.search(key + r"=(\d+)", a["href"]) if a else None
    return int(m.group(1)) if m else None


def parse_page(html, tarih, sehir_id):
    soup = BeautifulSoup(html, "html.parser")
    panes = soup.find("div", class_="races-panes")
    if not panes:
        return [], []
    out, altili = [], []
    for idx, div in enumerate([c for c in panes.children if getattr(c, "name", None) == "div"]):
        kosu_no = idx + 1
        for el in div.find_all(["h3", "a", "span", "div"]):
            m = re.search(r"(\d+)\.\s*Koşu", el.get_text(strip=True))
            if m:
                kosu_no = int(m.group(1))
                break
        rh = div.find("h3", class_="race-config")
        config = rh.get_text(" ", strip=True) if rh else ""
        m = re.search(r"(\d{3,4})\s*(?:m|metre)?\s*(Kum|Çim|Sentetik)", config, re.I)
        mesafe = int(m.group(1)) if m else (int(re.search(r"(\d{3,4})", config).group(1)) if re.search(r"(\d{3,4})", config) else None)
        pm = re.search(r"(Kum|Çim|Sentetik)", config, re.I)
        pist = pm.group(1).title() if pm else None
        kosu_kodu = None
        va = rh.find("a", href=lambda h: h and "KosuKodu" in h) if rh else None
        if va:
            km = re.search(r"KosuKodu=(\d+)", va["href"])
            kosu_kodu = int(km.group(1)) if km else None
        irk = "Arap" if "Arap" in config else ("İngiliz" if "İngiliz" in config else None)
        kosu_cinsi = config.split(",")[0].strip()[:60]

        # Altili ganyan ikramiyesi: paketin bittigi kosunun kutusunda yazar
        for am_ in ALTILI_RE.finditer(div.get_text(" ", strip=True)):
            altili.append({"tarih": tarih, "sehir_id": int(sehir_id), "paket_no": int(am_.group(1) or 1),
                           "bitis_kosu": kosu_no, "kombinasyon": am_.group(2),
                           "ikramiye": float(am_.group(3).replace(".", "").replace(",", "."))})

        table = div.find("table")
        if not table:
            continue
        heads = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        pos = {COLS[h]: i for i, h in enumerate(heads) if h in COLS}
        if "at" not in pos or "sira" not in pos:
            continue
        rows = []
        for tr in table.find_all("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < len(heads) - 1:
                continue
            g = lambda k: tds[pos[k]].get_text(" ", strip=True) if k in pos and pos[k] < len(tds) else ""
            td = lambda k: tds[pos[k]] if k in pos and pos[k] < len(tds) else None
            at_td = td("at")
            at_id = link_id(at_td, "QueryParameter_AtId")
            at_text = at_td.get_text(" ", strip=True)
            nm = re.search(r"\((\d+)\)", at_text)
            at_isim = re.sub(r"\s*\(\d+\).*$", "", at_text).strip()
            sm = re.search(r"\d+", g("sira"))
            yas_txt = g("yas")
            ym = re.match(r"(\d+)\s*y", yas_txt)
            cins = yas_txt.split()[-1] if yas_txt.split() else None
            agf_txt = g("agf")
            am = re.search(r"%\s*(\d+(?:[.,]\d+)?)\s*\((\d+)\)", agf_txt)
            sik_txt = g("siklet")
            siklet = num(sik_txt)
            fm = re.search(r"\+\s*(\d+(?:[.,]\d+)?)\s*Fazla", sik_txt)
            if siklet is not None and fm:
                siklet += float(fm.group(1).replace(",", "."))
            rows.append({
                "at_id": at_id, "at_no": int(nm.group(1)) if nm else None, "at_isim": at_isim,
                "sira": int(sm.group()) if sm else None,
                "yas": int(ym.group(1)) if ym else None, "cinsiyet": cins,
                "siklet": siklet,
                "jokey": g("jokey") or None, "jokey_id": link_id(td("jokey"), "QueryParameter_JokeyId"),
                "sahip": g("sahip") or None,
                "antrenor": g("antrenor") or None, "antrenor_id": link_id(td("antrenor"), "QueryParameter_AntrenorId"),
                "derece_sn": parse_degree_to_seconds(g("derece")),
                "ganyan": parse_clean_float(g("ganyan")),
                "agf_pct": float(am.group(1).replace(",", ".")) if am else None,
                "agf_sira": int(am.group(2)) if am else None,
                "start": int(num(g("start"))) if num(g("start")) is not None else None,
                "fark_boy": parse_margin_to_lengths(g("fark")),
                "gec_cikis_boy": parse_late_break_lengths(g("gec")),
                "hp": int(num(g("hp"))) if num(g("hp")) is not None else None,
            })
        if rows:
            out.append({"tarih": tarih, "sehir_id": int(sehir_id), "sehir": SEHIR.get(str(sehir_id), str(sehir_id)),
                        "kosu_no": kosu_no, "kosu_kodu": kosu_kodu, "mesafe": mesafe, "pist": pist, "irk": irk,
                        "kosu_cinsi": kosu_cinsi, "config": config[:300], "rows": rows})
    return out, altili


def main():
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.executescript("""
    DROP TABLE IF EXISTS sonuc; DROP TABLE IF EXISTS kosu; DROP TABLE IF EXISTS altili;
    CREATE TABLE altili (tarih TEXT, sehir_id INTEGER, paket_no INTEGER, bitis_kosu INTEGER,
        kombinasyon TEXT, ikramiye REAL, UNIQUE(tarih, sehir_id, paket_no));
    CREATE TABLE kosu (id INTEGER PRIMARY KEY, tarih TEXT, sehir_id INTEGER, sehir TEXT, kosu_no INTEGER,
        kosu_kodu INTEGER, mesafe INTEGER, pist TEXT, irk TEXT, kosu_cinsi TEXT, config TEXT, at_sayisi INTEGER,
        UNIQUE(tarih, sehir_id, kosu_no));
    CREATE TABLE sonuc (kosu INTEGER REFERENCES kosu(id), at_id INTEGER, at_no INTEGER, at_isim TEXT, sira INTEGER,
        yas INTEGER, cinsiyet TEXT, siklet REAL, jokey TEXT, jokey_id INTEGER, sahip TEXT, antrenor TEXT,
        antrenor_id INTEGER, derece_sn REAL, ganyan REAL, agf_pct REAL, agf_sira INTEGER, start INTEGER,
        fark_boy REAL, gec_cikis_boy REAL, hp INTEGER);
    """)
    files = sorted(HTML_DIR.glob("*.html.gz"))
    nk = ns = 0
    for i, f in enumerate(files):
        tarih, sehir_id = f.name.replace(".html.gz", "").split("_")
        try:
            with gzip.open(f, "rt", encoding="utf-8") as fh:
                races, altili = parse_page(fh.read(), tarih, sehir_id)
        except (EOFError, OSError) as e:  # indirme surerken yarim yazilmis dosya
            print(f"atlandi {f.name}: {e}", flush=True)
            continue
        for a in altili:
            con.execute("INSERT OR REPLACE INTO altili VALUES (?,?,?,?,?,?)",
                        (a["tarih"], a["sehir_id"], a["paket_no"], a["bitis_kosu"], a["kombinasyon"], a["ikramiye"]))
        for r in races:
            cur = con.execute(
                "INSERT OR IGNORE INTO kosu (tarih,sehir_id,sehir,kosu_no,kosu_kodu,mesafe,pist,irk,kosu_cinsi,config,at_sayisi) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (r["tarih"], r["sehir_id"], r["sehir"], r["kosu_no"], r["kosu_kodu"], r["mesafe"], r["pist"], r["irk"],
                 r["kosu_cinsi"], r["config"], len(r["rows"])))
            if not cur.rowcount:
                continue
            kid = cur.lastrowid
            nk += 1
            for h in r["rows"]:
                con.execute("INSERT INTO sonuc VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (kid, h["at_id"], h["at_no"], h["at_isim"], h["sira"], h["yas"], h["cinsiyet"], h["siklet"],
                             h["jokey"], h["jokey_id"], h["sahip"], h["antrenor"], h["antrenor_id"], h["derece_sn"],
                             h["ganyan"], h["agf_pct"], h["agf_sira"], h["start"], h["fark_boy"], h["gec_cikis_boy"], h["hp"]))
                ns += 1
        if i % 200 == 0:
            con.commit()
            print(f"{i}/{len(files)} sayfa, {nk} kosu, {ns} at", flush=True)
    con.execute("CREATE INDEX idx_sonuc_at ON sonuc(at_id)")
    con.execute("CREATE INDEX idx_sonuc_kosu ON sonuc(kosu)")
    con.commit()
    print(f"BITTI: {len(files)} sayfa, {nk} kosu, {ns} at")


if __name__ == "__main__":
    main()
