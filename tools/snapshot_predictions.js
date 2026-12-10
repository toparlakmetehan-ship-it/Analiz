/**
 * Kosu Oncesi Tahmin Kaydi (durust backtest icin)
 *
 * public/index.html icindeki canli puanlama motorunu (getHorsesWithFinalTacticalScores) bulten_bugun /
 * bulten_yarin uzerinde calistirir ve her kosu icin modelin siralamasini, AGF ve ganyan degerleriyle
 * birlikte public/data/tahmin_kayitlari/YYYY-MM-DD.json dosyasina yazar.
 *
 * KURAL: Bir kosu basladiktan sonra o kosunun kaydi ASLA degistirilmez ve kosu basladiktan sonra
 * ilk kez kayit acilmaz. Boylece kayitlar sonuclar bilinmeden yapilmis gercek tahminlerdir.
 * Dosyalar git'e commit edildigi icin commit zamani da kaydin kosudan once yapildigini kanitlar.
 *
 * Kullanim:
 *   node tools/snapshot_predictions.js            -> canli kayit (bugun + yarin)
 *   node tools/snapshot_predictions.js --retro    -> gecmis bulten_YYYY_MM_DD.json dosyalarindan
 *        data/retro_tahminler/ altina kayit (SIZINTI RISKI: bu bultenler kosudan sonra yeniden
 *        uretilmis olabilir; sadece kaba karsilastirma icindir, gercek karneye karismaz)
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const crypto = require('crypto');

const rootDir = path.resolve(__dirname, '..');
const dataDir = path.join(rootDir, 'public', 'data');
const retro = process.argv.includes('--retro');
const outDir = retro ? path.join(rootDir, 'data', 'retro_tahminler') : path.join(dataDir, 'tahmin_kayitlari');

function loadModel() {
  const html = fs.readFileSync(path.join(rootDir, 'public', 'index.html'), 'utf8');
  const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1])
    .find(s => s.includes('getHorsesWithFinalTacticalScores'));
  if (!script) throw new Error('getHorsesWithFinalTacticalScores bulunamadi');
  const noop = () => {};
  const el = { value: '', innerHTML: '', style: {}, classList: { add: noop, remove: noop, toggle: noop }, addEventListener: noop };
  const sandbox = {
    document: {
      getElementById: () => el, querySelector: () => null, querySelectorAll: () => [],
      createElement: () => ({ style: {}, classList: { add: noop }, appendChild: noop }), addEventListener: noop
    },
    localStorage: { getItem: () => null, setItem: noop },
    navigator: { serviceWorker: { addEventListener: noop } },
    fetch: () => Promise.resolve({ ok: true, json: () => Promise.resolve({}) }),
    console: { log: noop, info: noop, warn: noop, error: noop },
    addEventListener: noop, setTimeout: noop, clearTimeout: noop, setInterval: noop, clearInterval: noop
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(script, sandbox);
  // v63: Self-learned agirliklari Node sandbox'a enjekte et (frontend ile %100 ayni skor!)
  const lwPath = path.join(dataDir, 'learned_weights.json');
  if (fs.existsSync(lwPath)) {
    try {
      const lwJson = JSON.parse(fs.readFileSync(lwPath, 'utf8'));
      vm.runInContext(`learnedModelWeights = ${JSON.stringify(lwJson)};`, sandbox);
    } catch (e) {}
  }
  const swPath = path.join(rootDir, 'public', 'sw.js');
  const sw = fs.existsSync(swPath) ? fs.readFileSync(swPath, 'utf8') : '';
  const swVer = (sw.match(/v\d+[-\w]*\d{8}/) || ['bilinmiyor'])[0];
  const hash = crypto.createHash('sha256').update(script).digest('hex').slice(0, 12);
  return { score: k => sandbox.getHorsesWithFinalTacticalScores(k), version: `${swVer}#${hash}` };
}

const num = v => {
  const n = parseFloat(String(v ?? '').replace(',', '.'));
  return Number.isFinite(n) ? n : null;
};

function parseTarih(t) {
  const m = String(t || '').match(/(\d{2})[./](\d{2})[./](\d{4})/);
  return m ? { iso: `${m[3]}-${m[2]}-${m[1]}`, y: +m[3], mo: +m[2], d: +m[1] } : null;
}

function raceStart(dt, saat) {
  const m = String(saat || '').match(/(\d{1,2})[:.](\d{2})/);
  if (!m) return null;
  return new Date(dt.y, dt.mo - 1, dt.d, +m[1], +m[2]); // makine saati = Turkiye saati
}

function kosuNoOf(kosu) {
  const n = Number(kosu.kosu_no ?? kosu.kosuNo ?? kosu.no);
  return Number.isInteger(n) && n > 0 ? n : null;
}

function buildRecord(hip, kosu, model, now, start) {
  const scored = model.score(kosu);
  return {
    sehir: hip.sehir,
    kosuNo: kosuNoOf(kosu),
    saat: kosu.saat || null,
    mesafe: kosu.mesafe ?? null,
    pist: kosu.pist ?? null,
    birimFiyat: num(hip.birimFiyat),
    altiliPaketleri: kosu.altiliPaketleri || [],
    kayitZamani: now.toISOString(),
    kosuBaslangic: start ? start.toISOString() : null,
    modelVersiyon: model.version,
    atSayisi: scored.length,
    atlar: scored.map((h, i) => ({
      no: Number(h.no),
      isim: h.isim,
      modelSira: i + 1,
      royalScore: h.royalScore ?? null,
      agf: num(h.agf_orani),
      ganyan: num(h.ganyan)
    }))
  };
}

function processBulten(file, model, now) {
  const b = JSON.parse(fs.readFileSync(file, 'utf8'));
  const dt = parseTarih(b.tarih);
  if (!dt) return { yeni: 0, guncel: 0, kilitli: 0 };
  const outFile = path.join(outDir, `${dt.iso}.json`);
  const store = fs.existsSync(outFile) ? JSON.parse(fs.readFileSync(outFile, 'utf8')) : { tarih: dt.iso, kosular: {} };
  const stats = { yeni: 0, guncel: 0, kilitli: 0 };

  for (const hip of b.hipodromlar || []) {
    for (const kosu of hip.kosular || []) {
      if (!Array.isArray(kosu.atlar) || kosu.atlar.length === 0) continue;
      const kNo = kosuNoOf(kosu);
      if (!hip.sehir || !kNo) continue;
      const key = `${hip.sehir}#${kNo}`;
      const start = raceStart(dt, kosu.saat);
      if (!retro) {
        // Kosu basladiysa (veya saati bilinmiyorsa ve gun gectiyse) dokunma
        const started = start ? now >= start : now >= new Date(dt.y, dt.mo - 1, dt.d + 1);
        if (started) { stats.kilitli++; continue; }
      }
      let rec;
      try { rec = buildRecord(hip, kosu, model, now, start); } catch (e) {
        console.error(`[tahmin] ${dt.iso} ${key} puanlanamadi: ${e.message}`);
        continue;
      }
      if (retro) rec.sizintiRiski = true;
      stats[store.kosular[key] ? 'guncel' : 'yeni']++;
      store.kosular[key] = rec;
    }
  }
  if (stats.yeni + stats.guncel > 0) {
    fs.mkdirSync(outDir, { recursive: true });
    fs.writeFileSync(outFile, JSON.stringify(store, null, 1), 'utf8');
  }
  console.log(`[tahmin] ${path.basename(file)} -> ${dt.iso}: yeni=${stats.yeni} guncellenen=${stats.guncel} kilitli=${stats.kilitli}`);
  return stats;
}

const model = loadModel();
const now = new Date();
const files = retro
  ? fs.readdirSync(dataDir).filter(f => /^bulten_\d{4}_\d{2}_\d{2}\.json$/.test(f) || f === 'bulten_dun.json').map(f => path.join(dataDir, f))
  : ['bulten_bugun.json', 'bulten_yarin.json'].map(f => path.join(dataDir, f)).filter(f => fs.existsSync(f));

console.log(`[tahmin] model ${model.version} | ${retro ? 'RETRO (sizinti riskli)' : 'canli'} kayit`);
for (const f of files) processBulten(f, model, now);
