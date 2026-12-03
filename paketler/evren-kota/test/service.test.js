import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer, handleQuota, keyOf, readUsage, tonePercent, windowsOf } from '../service/main.js';

const QUOTA = { used_tokens: 125_000, cap: 500_000, window_minutes: 1, reset_at: '2026-11-14T17:01:00Z', daily_used_tokens: 2_700_000,
  daily_limit_tokens: 15_000_000, daily_remaining_tokens: 12_300_000, daily_reset_at: '2026-11-15T00:00:00Z' };
const fake = (byKey) => async (url, init) => {
  const key = init.headers.Authorization.slice(7);
  const answer = byKey[key];
  if (answer instanceof Error) throw answer;
  return { ok: typeof answer === 'object', status: typeof answer === 'number' ? answer : 200, json: async () => answer };
};

test('anahtar her saklama biçiminden çıkar', () => {
  assert.equal(keyOf('sk-1'), 'sk-1');
  assert.equal(keyOf({ type: 'api', key: 'sk-2' }), 'sk-2');
  assert.equal(keyOf('{"type":"api","key":"sk-3"}'), 'sk-3');
  assert.equal(keyOf({ value: { apiKey: 'sk-4' } }), 'sk-4');
  assert.equal(keyOf({ type: 'api' }), null);
  assert.equal(keyOf(''), null);
});

test('kota yanıtı günlük ve kısa pencereye çevrilir', () => {
  const w = windowsOf('ayse', QUOTA, true);
  assert.deepEqual(w['ayse · günlük'], { usedPercent: 11.3, windowSeconds: 86_400, resetAt: Date.parse('2026-11-15T00:00:00Z'), valueLabel: '%18' });
  assert.deepEqual(w['ayse · hız sınırı (1 dk)'], { usedPercent: 15.6, windowSeconds: 60, resetAt: Date.parse('2026-11-14T17:01:00Z'), valueLabel: '%25' });
  assert.deepEqual(windowsOf('x', { daily_limit_tokens: null, cap: null }), {});
});

test('hız sınırı satırı varsayılan olarak pasif; yalnız günlük kota görünür', () => {
  assert.deepEqual(Object.keys(windowsOf('ayse', QUOTA)), ['ayse · günlük']);
  assert.deepEqual(Object.keys(windowsOf('ayse', QUOTA, true)), ['ayse · günlük', 'ayse · hız sınırı (1 dk)']);
});

test('renk eşikleri: %80 sarı, %95 kırmızı (OpenChamber ölçeği 50/80)', () => {
  const tone = (p) => (tonePercent(p) >= 80 ? 'kırmızı' : tonePercent(p) >= 50 ? 'sarı' : 'normal');
  assert.equal(tone(0), 'normal');
  assert.equal(tone(79.99), 'normal');
  assert.equal(tone(80), 'sarı');
  assert.equal(tone(94.99), 'sarı');
  assert.equal(tone(95), 'kırmızı');
  assert.equal(tonePercent(100), 100);
  assert.equal(tone(84), 'sarı');
  assert.equal(windowsOf('t', { ...QUOTA, daily_used_tokens: 14_300_000, daily_remaining_tokens: 700_000 })['t · günlük'].valueLabel, '%95');
});

test('her hesap ayrı görünür; okunamayan hesap nedeniyle listelenir', async () => {
  const usage = await readUsage({ ayse: { key: 'a' }, burak: 'b', cem: { key: 'c' } }, fake({ a: QUOTA, b: 401, c: { ...QUOTA, daily_used_tokens: 15_000_000, daily_remaining_tokens: 0 } }));
  assert.equal(usage.ok, true);
  assert.deepEqual(Object.keys(usage.usage.windows), ['ayse · günlük', 'burak · okunamadı', 'cem · günlük']);
  assert.equal(usage.usage.windows['cem · günlük'].usedPercent, 100);
  assert.deepEqual(usage.usage.windows['burak · okunamadı'], { usedPercent: null, valueLabel: 'HTTP 401' });
  assert.ok(!JSON.stringify(usage).includes('"a"'));
});

test('anahtar yoksa yapılandırılmamış, hepsi başarısızsa hata', async () => {
  assert.deepEqual(await readUsage({}, fake({})), { ok: false, configured: false, error: 'EvrenLLM anahtarı bulunamadı: kurulum için klasördeki AGENTS.md notunu bir LLM\'e uygulatın.', usage: null });
  const down = await readUsage({ ayse: 'a' }, fake({ a: new Error('ağ yok') }));
  assert.equal(down.ok, false);
  assert.equal(down.configured, true);
  assert.match(down.error, /ayse: ağ yok/);
});

test('wire: sürüm, çağrı adı, zarf', async () => {
  assert.equal((await handleQuota('{', fake({})))[0], 400);
  assert.equal((await handleQuota(JSON.stringify({ v: 2, method: 'usage.read' }), fake({})))[0], 400);
  const [status, env] = await handleQuota(JSON.stringify({ v: 1, requestId: 'r', method: 'usage.read', provider: 'ext-evren-kota', input: { credentials: { ayse: 'a' } } }), fake({ a: QUOTA }));
  assert.equal(status, 200);
  assert.equal(env.ok, true);
  assert.equal(env.data.usage.windows['ayse · günlük'].valueLabel, '%18');
});

test('http: taşıyıcı belirteç zorunlu, /health ve /quota yanıt verir', async () => {
  const server = createServer('t', fake({ a: QUOTA })).listen(0, '127.0.0.1');
  await new Promise((r) => server.once('listening', r));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    assert.equal((await fetch(`${base}/health`)).status, 401);
    assert.equal((await fetch(`${base}/health`, { headers: { Authorization: 'Bearer t' } })).status, 200);
    const res = await fetch(`${base}/quota`, { method: 'POST', headers: { Authorization: 'Bearer t' }, body: JSON.stringify({ v: 1, method: 'usage.read', input: { credentials: { ayse: 'a' } } }) });
    assert.equal((await res.json()).data.ok, true);
  } finally { server.close(); }
});
