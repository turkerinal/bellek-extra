// agy kota servisi — OpenChamber "quota" rolü (wire 1).
// Antigravity CLI'nin kendi `/usage` komutunu çalıştırır ve çıktısını Kullanım sayfasının pencerelerine çevirir.
// Kimlik bilgisi kullanmaz, OAuth belirtecine dokunmaz, ağa kendisi çıkmaz: Google ile yalnız resmi `agy` konuşur
// (üçüncü taraf yazılımın Antigravity OAuth'unu kullanması Google şartlarında yasaktır). Bağımlılık yok.
import http from 'node:http';
import os from 'node:os';
import fs from 'node:fs';
import path from 'node:path';
import { execFile } from 'node:child_process';

const TIMEOUT_MS = 15_000; // OpenChamber usage.read için 20 sn bekler.
const CACHE_MS = 30_000;   // Sayfa 3 dakikada bir yeniler; art arda isteklerde agy yeniden çalıştırılmaz.

/** agy'nin yolu: AGY_BIN, sonra ~/.local/bin/agy, sonra PATH. Servis kullanıcı ortamını tam almayabilir. */
export function agyBin(env = process.env, home = os.homedir(), exists = fs.existsSync) {
  if (env.AGY_BIN) return env.AGY_BIN;
  const local = path.join(home, '.local', 'bin', 'agy');
  return exists(local) ? local : 'agy';
}

const ANSI = /\x1b\[[0-9;?]*[ -/]*[@-~]/g;
const GROUP_ORDER = ['Gemini', 'Claude / GPT'];
const GROUP_NAMES = { 'gemini models': 'Gemini', 'claude and gpt models': 'Claude / GPT' };
const WINDOWS = [
  { match: /five\s*hour|5\s*hour/i, label: '5 saat', seconds: 5 * 3600, rank: 0 },
  { match: /daily|day/i, label: 'günlük', seconds: 86_400, rank: 1 },
  { match: /week/i, label: 'haftalık', seconds: 7 * 86_400, rank: 2 },
];

/** `/usage` çıktısı: her satır `grup<TAB>pencere<TAB>kalan%<TAB>sıfırlanma(UTC)`. Tanınmayan satırlar atlanır. */
export function parseUsage(text) {
  const rows = [];
  for (const raw of String(text ?? '').replace(/\r/g, '').split('\n')) {
    const cells = raw.replace(ANSI, '').split('\t').map((c) => c.trim());
    if (cells.length < 3) continue;
    const remaining = Number.parseFloat(cells[2]);
    if (!cells[0] || !cells[1] || !Number.isFinite(remaining) || !/%/.test(cells[2])) continue;
    const reset = cells[3] ? Date.parse(cells[3]) : NaN;
    // agy kimi pencerelerde sıfırlanmayı 1970-01-01 olarak veriyor: bilinmiyor sayılır.
    const resetAt = Number.isFinite(reset) && reset > 0 ? reset : null;
    rows.push({ group: cells[0], window: cells[1], remaining: Math.min(100, Math.max(0, remaining)), resetAt });
  }
  return rows;
}

const groupName = (g) => GROUP_NAMES[g.toLowerCase()] ?? g;

// OpenChamber çubuğu usedPercent'e göre boyar ve eşikleri sabittir: ≥50 sarı, ≥80 kırmızı. Bizim eşiklerimiz
// %80 sarı, %95 kırmızı olduğu için gerçek yüzde parça parça doğrusal olarak o ölçeğe taşınır:
// [0,80) → [0,50), [80,95) → [50,80), [95,100] → [80,100]. Gerçek yüzde valueLabel'da yazar.
export const WARN = 80;
export const CRITICAL = 95;
export function tonePercent(p) {
  const scaled = p < WARN ? (p / WARN) * 50 : p < CRITICAL ? 50 + ((p - WARN) / (CRITICAL - WARN)) * 30 : 80 + ((p - CRITICAL) / (100 - CRITICAL)) * 20;
  // Bant sınırındaki yuvarlama rengi erkenden değiştirmesin.
  const band = p < WARN ? 49.9 : p < CRITICAL ? 79.9 : 100;
  return Math.min(band, Math.round(scaled * 10) / 10);
}

/** Satırları Kullanım sayfası pencerelerine çevirir. Evren kotası gibi "kullanılan" yüzde gösterilir: 100 − kalan. */
export function windowsOf(rows) {
  const entries = rows.map((r) => {
    const w = WINDOWS.find((x) => x.match.test(r.window));
    const group = groupName(r.group);
    const name = `${group} · ${w ? w.label : r.window.replace(/\s*limit\s*remaining\s*/i, '').trim().toLowerCase()}`;
    const used = 100 - r.remaining;
    return {
      name, group, rank: w ? w.rank : 9,
      window: { usedPercent: tonePercent(used), windowSeconds: w ? w.seconds : null, resetAt: r.resetAt, valueLabel: `%${Math.floor(used)}` },
    };
  });
  const groupRank = (g) => { const i = GROUP_ORDER.indexOf(g); return i === -1 ? GROUP_ORDER.length : i; };
  entries.sort((a, b) => groupRank(a.group) - groupRank(b.group) || a.group.localeCompare(b.group) || a.rank - b.rank);
  return Object.fromEntries(entries.map((e) => [e.name, e.window]));
}

/** agy'yi çalıştırır. Kasadan uzak, geçici bir klasörde; --sandbox her zaman açık. */
export function runAgy(bin = agyBin(), exec = execFile) {
  const cwd = path.join(os.tmpdir(), 'agy-kota');
  fs.mkdirSync(cwd, { recursive: true });
  const home = os.homedir();
  const env = { ...process.env, HOME: home, PATH: `${path.join(home, '.local', 'bin')}:${process.env.PATH || '/usr/local/bin:/usr/bin:/bin'}` };
  return new Promise((resolve, reject) => {
    exec(bin, ['--sandbox', '-p', '/usage'], { cwd, env, timeout: TIMEOUT_MS, maxBuffer: 1_000_000 }, (error, stdout, stderr) => {
      if (error) {
        if (error.code === 'ENOENT') reject(new Error('agy bulunamadı (AGY_BIN ya da ~/.local/bin/agy)'));
        else if (error.killed) reject(new Error('agy zaman aşımına uğradı'));
        else reject(new Error(String(stderr || error.message).trim().split('\n')[0].slice(0, 160) || 'agy hata verdi'));
        return;
      }
      resolve(stdout);
    });
  });
}

let cache = null; // { at, value }
let inflight = null;

/** usage.read yanıtı. Sonuç 30 sn önbelleklenir, eşzamanlı istekler tek agy çağrısını paylaşır. */
export async function readUsage(run = runAgy, now = Date.now) {
  if (cache && now() - cache.at < CACHE_MS) return cache.value;
  if (!inflight) {
    inflight = (async () => {
      let value;
      try {
        const windows = windowsOf(parseUsage(await run()));
        value = Object.keys(windows).length === 0
          ? { ok: false, configured: true, error: 'agy /usage kota satırı döndürmedi (oturum açık mı? `agy` ile giriş yapın).', usage: null }
          : { ok: true, configured: true, planLabel: 'Antigravity CLI', usage: { windows } };
      } catch (error) {
        value = { ok: false, configured: true, error: `agy okunamadı: ${String(error?.message ?? error).slice(0, 160)}`, usage: null };
      }
      if (value.ok) cache = { at: now(), value };
      return value;
    })().finally(() => { inflight = null; });
  }
  return inflight;
}

export function resetCache() { cache = null; inflight = null; }

export async function handleQuota(body, run = runAgy) {
  let request;
  try { request = JSON.parse(body); } catch { return [400, { ok: false, error: { message: 'Geçersiz JSON' } }]; }
  if (request?.v !== 1) return [400, { ok: false, error: { message: 'Bilinmeyen sürüm' } }];
  if (request.method !== 'usage.read') return [200, { ok: false, error: { message: 'Bilinmeyen çağrı' } }];
  return [200, { ok: true, data: await readUsage(run) }];
}

export function createServer(token, run = runAgy) {
  return http.createServer((req, res) => {
    const send = (status, data) => res.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(data));
    if (!token || req.headers.authorization !== `Bearer ${token}`) { res.writeHead(401).end(); return; }
    let route;
    try { route = new URL(req.url ?? '/', 'http://x').pathname; } catch { send(400, {}); return; }
    if (route === '/health') { send(200, {}); return; }
    if (route !== '/quota' || req.method !== 'POST') { send(404, {}); return; }
    const chunks = [];
    let size = 0;
    req.on('data', (chunk) => {
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      size += buf.length;
      if (size > 1_000_000) { req.destroy(); return; }
      chunks.push(buf);
    });
    req.on('end', () => {
      const body = Buffer.concat(chunks).toString('utf8');
      handleQuota(body, run).then(([status, data]) => send(status, data), () => send(500, { ok: false, error: { message: 'Servis hatası' } }));
    });
  });
}

if (process.env.OPENCHAMBER_SERVICE_PORT) {
  createServer(process.env.OPENCHAMBER_SERVICE_TOKEN).listen(Number(process.env.OPENCHAMBER_SERVICE_PORT), '127.0.0.1');
}
