"""
Tarihsel TJK sonuc sayfalarini indirir (model egitimi icin).

Her gun icin TJK GunlukYarisSonuclari ana sayfasi ve o gunun her hipodrom sayfasi cekilir,
gzip'lenerek data/tarihsel/html/YYYY-MM-DD_<SehirId>.html.gz olarak saklanir. Ilerleme
data/tarihsel/indirme.db icinde tutulur; script kesilirse kaldigi yerden devam eder.
Ayristirma ayri yapilir (tools/tarihsel_ayristir.py), boylece TJK'ya tekrar gitmek gerekmez.

TJK'yi yormamak icin istekler arasinda bekleme vardir (varsayilan 1.5 sn).

Kullanim:
  python -X utf8 tools/tarihsel_cek.py --bas 2021-11-29 --bit 2026-11-28 [--gecikme 1.5]
  (en yeni gunden geriye dogru ceker)
"""
import argparse
import gzip
import logging
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tjk_scraper.scraper import TJKScraper  # noqa: E402

OUT = ROOT / "data" / "tarihsel"
HTML_DIR = OUT / "html"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bas", required=True)
    ap.add_argument("--bit", required=True)
    ap.add_argument("--gecikme", type=float, default=1.5)
    args = ap.parse_args()

    HTML_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger().setLevel(logging.WARNING)
    db = sqlite3.connect(OUT / "indirme.db", timeout=120)  # paralel calisan parcalar ayni DB'yi kullanir
    db.execute("""CREATE TABLE IF NOT EXISTS gunler (
        tarih TEXT PRIMARY KEY, durum TEXT, hipodromlar TEXT, zaman TEXT)""")
    db.commit()
    done = {r[0] for r in db.execute("SELECT tarih FROM gunler WHERE durum IN ('OK','YARIS_YOK')")}

    scraper = TJKScraper(request_delay=args.gecikme, max_retries=3)
    d = date.fromisoformat(args.bit)
    start = date.fromisoformat(args.bas)
    toplam = (d - start).days + 1
    islenen = 0
    t0 = time.time()
    while d >= start:
        iso = d.isoformat()
        if iso not in done:
            try:
                hips = scraper.discover_active_results_hipodroms_for_date(d.strftime("%d/%m/%Y"))
                for h in hips:
                    with gzip.open(HTML_DIR / f"{iso}_{h['sehir_id']}.html.gz", "wt", encoding="utf-8") as f:
                        f.write(h["html"])
                durum = "OK" if hips else "YARIS_YOK"
                names = ",".join(f"{h['sehir_id']}:{h['sehir_adi']}" for h in hips)
            except Exception as e:  # ag hatasi vb. -> HATA olarak isaretle, sonraki calistirmada tekrar denenir
                durum, names = "HATA", str(e)[:200]
            db.execute("INSERT OR REPLACE INTO gunler VALUES (?,?,?,?)",
                       (iso, durum, names, datetime.now().isoformat(timespec="seconds")))
            db.commit()
            islenen += 1
            gecen = time.time() - t0
            kalan_gun = (d - start).days
            hiz = gecen / islenen
            print(f"{iso} {durum:9} {names[:60]:60} | kalan {kalan_gun} gun, ~{kalan_gun * hiz / 3600:.1f} saat", flush=True)
        d -= timedelta(days=1)

    ozet = dict(db.execute("SELECT durum, COUNT(*) FROM gunler GROUP BY durum").fetchall())
    print("BITTI:", ozet, flush=True)


if __name__ == "__main__":
    main()
