// EvrenLLM kota servisi — OpenChamber "quota" rolü (wire 1).
// OpenChamber her yenilemede POST /quota çağırır ve manifestte (package.json → contributes.quota.providers)
// sayılan sağlayıcıların OpenCode'da duran anahtarlarını gövdede verir. Hesap adları kodda yazılı değildir:
// gelen her anahtar bir hesaptır, satır adı sağlayıcının adıdır. Servis her hesap için GET /v1/quota sorar; anahtarı hiçbir
// yere yazmaz, günlüğe basmaz. Bağımlılık yok: Node'un kendi http ve fetch'i.
import http from 'node:http';

const BASE = process.env.EVREN_BASE_URL || 'https://evren-llmapi.ssyz.org.tr/v1';
const TIMEOUT_MS = 12_000;

/** OpenCode'un sakladığı kimlik kaydından anahtarı çıkarır: düz metin, JSON metni ya da { key | apiKey | token | access | value }. */
export function keyOf(credential) {
  let c = credential;
  if (typeof c === 'string') {
    const text = c.trim();
    if (!text.startsWith('{')) return text || null;
    try { c = JSON.parse(text); } catch { return null; }
  }
  if (!c || typeof c !== 'object') return null;
  for (const field of ['key', 'apiKey', 'token', 'access', 'value']) {
    const v = c[field];
    if (typeof v === 'string' && v.trim()) return v.trim();
    if (v && typeof v === 'object') { const inner = keyOf(v); if (inner) return inner; }
  }
  return null;
}

const num = (v) => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null);
const ms = (iso) => { const t = typeof iso === 'string' ? Date.parse(iso) : NaN; return Number.isFinite(t) && t >= 0 ? Math.round(t) : null; };
const percent = (used, cap) => Math.min(100, Math.max(0, (used / cap) * 100));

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
// Aşağı yuvarlanır: %94,7 "%94" yazar ve sarı kalır; yazı ile renk hiç çelişmez.
const pctLabel = (p) => `%${Math.floor(p)}`;

// Kısa hız sınırı penceresi varsayılan olarak pasif: modeller yavaş yanıt verdiği için sınıra pratikte hiç ulaşılmaz.
// Yeniden göstermek için EVREN_HIZ_SINIRI=1.
export const SHOW_RATE_LIMIT = process.env.EVREN_HIZ_SINIRI === '1';

/** Bir hesabın /v1/quota yanıtını Kullanım sayfasının pencerelerine çevirir. */
export function windowsOf(account, q, showRate = SHOW_RATE_LIMIT) {
  const out = {};
  const limit = num(q?.daily_limit_tokens);
  const used = num(q?.daily_used_tokens);
  if (limit && used !== null) {
    const p = percent(used, limit);
    out[`${account} · günlük`] = {
      usedPercent: tonePercent(p), windowSeconds: 86_400, resetAt: ms(q.daily_reset_at),
      valueLabel: pctLabel(p),
    };
  }
  const cap = num(q?.cap);
  const win = num(q?.used_tokens);
  if (showRate && cap && win !== null) {
    const minutes = num(q?.window_minutes);
    const p = percent(win, cap);
    out[`${account} · ${minutes ? `hız sınırı (${minutes} dk)` : "hız sınırı"}`] = {
      usedPercent: tonePercent(p), windowSeconds: minutes ? Math.max(1, Math.round(minutes * 60)) : null, resetAt: ms(q.reset_at),
      valueLabel: pctLabel(p),
    };
  }
  return out;
}

async function readAccount(account, key, fetchImpl) {
  const res = await fetchImpl(`${BASE}/quota`, {
    headers: { Authorization: `Bearer ${key}`, Accept: 'application/json' },
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const windows = windowsOf(account, await res.json());
  if (Object.keys(windows).length === 0) throw new Error('kota alanı yok');
  return windows;
}

/** usage.read yanıtı: her hesap kendi pencereleriyle; okunamayan hesap boş pencere ve nedeniyle görünür. */
export async function readUsage(credentials, fetchImpl = fetch) {
  const accounts = credentials && typeof credentials === 'object' ? Object.keys(credentials).sort() : [];
  const keyed = accounts.map((a) => [a, keyOf(credentials[a])]).filter(([, key]) => key);
  if (keyed.length === 0) return { ok: false, configured: false, error: 'EvrenLLM anahtarı bulunamadı: kurulum için klasördeki AGENTS.md notunu bir LLM\'e uygulatın.', usage: null };
  const windows = {};
  const failed = [];
  await Promise.all(keyed.map(async ([account, key]) => {
    try { Object.assign(windows, await readAccount(account, key, fetchImpl)); }
    catch (error) { failed.push([account, String(error?.name === 'TimeoutError' ? 'zaman aşımı' : error?.message ?? error).slice(0, 80)]); }
  }));
  if (Object.keys(windows).length === 0) return { ok: false, configured: true, error: `Kota okunamadı — ${failed.map(([a, m]) => `${a}: ${m}`).join('; ')}`, usage: null };
  for (const [account, msg] of failed) windows[`${account} · okunamadı`] = { usedPercent: null, valueLabel: msg };
  // Hesap sırası sabit; her hesapta önce günlük kota, sonra kısa pencere.
  const rank = (name) => {
    const idx = accounts.findIndex((a) => name === a || name.startsWith(`${a} `));
    return (idx >= 0 ? idx : accounts.length) * 2 + (name.endsWith('günlük') ? 0 : 1);
  };
  const ordered = Object.fromEntries(Object.entries(windows).sort(([a], [b]) => rank(a) - rank(b)));
  return { ok: true, configured: true, planLabel: 'Günlük token kotası', usage: { windows: ordered } };
}

export async function handleQuota(body, fetchImpl = fetch) {
  let request;
  try { request = JSON.parse(body); } catch { return [400, { ok: false, error: { message: 'Geçersiz JSON' } }]; }
  if (request?.v !== 1) return [400, { ok: false, error: { message: 'Bilinmeyen sürüm' } }];
  if (request.method !== 'usage.read') return [200, { ok: false, error: { message: 'Bilinmeyen çağrı' } }];
  return [200, { ok: true, data: await readUsage(request.input?.credentials, fetchImpl) }];
}

export function createServer(token, fetchImpl = fetch) {
  return http.createServer((req, res) => {
    const send = (status, data) => res.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(data));
    if (!token || req.headers.authorization !== `Bearer ${token}`) { res.writeHead(401).end(); return; }
    let path;
    try { path = new URL(req.url ?? '/', 'http://x').pathname; } catch { send(400, {}); return; }
    if (path === '/health') { send(200, {}); return; }
    if (path !== '/quota' || req.method !== 'POST') { send(404, {}); return; }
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
      handleQuota(body, fetchImpl).then(([status, data]) => send(status, data), () => send(500, { ok: false, error: { message: 'Servis hatası' } }));
    });
  });
}

if (process.env.OPENCHAMBER_SERVICE_PORT) {
  createServer(process.env.OPENCHAMBER_SERVICE_TOKEN).listen(Number(process.env.OPENCHAMBER_SERVICE_PORT), '127.0.0.1');
}
