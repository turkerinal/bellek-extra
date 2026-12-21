import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { agyBin, createServer, handleQuota, parseUsage, readUsage, resetCache, tonePercent, windowsOf } from '../service/main.js';

// 2026-11-25'te agy 1.5.17'den alınan gerçek çıktı.
const SAMPLE = [
  'Gemini Models\tWeekly Limit Remaining\t0%\t2026-11-30T20:07:17Z',
  'Gemini Models\tFive Hour Limit Remaining\t100%\t2026-11-26T00:42:57Z',
  'Claude and GPT models\tWeekly Limit Remaining\t50%\t2026-12-02T18:38:38Z',
  'Claude and GPT models\tFive Hour Limit Remaining\t0%\t2026-11-25T23:38:38Z',
  '',
].join('\n');

beforeEach(() => resetCache());

test('çıktı satırları ayrıştırılır, gürültü atlanır', () => {
  const rows = parseUsage(`\x1b[2KYükleniyor...\r\n${SAMPLE}bir şey\t%\n`);
  assert.equal(rows.length, 4);
  assert.deepEqual(rows[0], { group: 'Gemini Models', window: 'Weekly Limit Remaining', remaining: 0, resetAt: Date.parse('2026-11-30T20:07:17Z') });
  assert.deepEqual(parseUsage(''), []);
  assert.deepEqual(parseUsage(null), []);
});

test('kalan yüzde kullanılan yüzdeye çevrilir; sıra: Gemini, Claude/GPT, her grupta 5 saat önce', () => {
  const w = windowsOf(parseUsage(SAMPLE));
  assert.deepEqual(Object.keys(w), ['Gemini · 5 saat', 'Gemini · haftalık', 'Claude / GPT · 5 saat', 'Claude / GPT · haftalık']);
  // Evren kotası gibi kullanılan yüzde gösterilir: %100 = kota bitti, %0 = hiç kullanılmadı.
  assert.deepEqual(w['Gemini · haftalık'], { usedPercent: 100, windowSeconds: 604_800, resetAt: Date.parse('2026-11-30T20:07:17Z'), valueLabel: '%100' });
  assert.equal(w['Gemini · 5 saat'].usedPercent, 0);
  assert.equal(w['Gemini · 5 saat'].valueLabel, '%0');
  assert.equal(w['Gemini · 5 saat'].windowSeconds, 18_000);
  assert.equal(w['Claude / GPT · haftalık'].usedPercent, tonePercent(50));
  assert.equal(w['Claude / GPT · haftalık'].valueLabel, '%50');
  assert.equal(w['Claude / GPT · 5 saat'].valueLabel, '%100');
});

test('renk eşikleri: %80 sarı (50), %95 kırmızı (80) olacak şekilde ölçeklenir', () => {
  assert.equal(tonePercent(0), 0);
  assert.ok(tonePercent(50) < 50, '50 yeşil kalır');
  assert.ok(tonePercent(79.9) < 50, '79.9 yeşil kalır');
  assert.equal(tonePercent(80), 50);
  assert.ok(tonePercent(94.9) >= 50 && tonePercent(94.9) < 80, '94.9 sarı kalır');
  assert.equal(tonePercent(95), 80);
  assert.equal(tonePercent(100), 100);
});

test('model başına sayaçlar da görünür (tanınmayan grup adı olduğu gibi)', () => {
  const w = windowsOf(parseUsage(`${SAMPLE}Gemini 4 Argon\tWeekly Limit Remaining\t73%\t2026-11-30T00:00:00Z\n`));
  assert.equal(w['Gemini 4 Argon · haftalık'].usedPercent, tonePercent(27));
  assert.equal(w['Gemini 4 Argon · haftalık'].valueLabel, '%27');
  assert.equal(Object.keys(w).at(-1), 'Gemini 4 Argon · haftalık');
});

test('sıfırlanma 1970 ise bilinmiyor sayılır; tanınmayan pencere adı olduğu gibi kalır', () => {
  const w = windowsOf(parseUsage('Claude and GPT models\tFive Hour Limit Remaining\t100%\t1970-01-01T00:00:00Z\n'));
  assert.equal(w['Claude / GPT · 5 saat'].resetAt, null);
  assert.equal(w['Claude / GPT · 5 saat'].usedPercent, 0);
  const u = windowsOf(parseUsage('Gemini 4 Argon\tMonthly Limit Remaining\t20%\n'));
  assert.equal(Object.keys(u)[0], 'Gemini 4 Argon · monthly');
  assert.equal(u['Gemini 4 Argon · monthly'].usedPercent, tonePercent(80));
  assert.equal(u['Gemini 4 Argon · monthly'].valueLabel, '%80');
  assert.equal(u['Gemini 4 Argon · monthly'].windowSeconds, null);
});

test('agy yolu: AGY_BIN, ~/.local/bin, PATH', () => {
  assert.equal(agyBin({ AGY_BIN: '/x/agy' }, '/h', () => false), '/x/agy');
  assert.equal(agyBin({}, '/h', () => true), '/h/.local/bin/agy');
  assert.equal(agyBin({}, '/h', () => false), 'agy');
});

test('usage.read: başarı, önbellek, hata', async () => {
  let calls = 0;
  const run = async () => { calls += 1; return SAMPLE; };
  const a = await readUsage(run);
  assert.equal(a.ok, true);
  assert.equal(a.configured, true);
  assert.equal(Object.keys(a.usage.windows).length, 4);
  await readUsage(run);
  assert.equal(calls, 1, 'ikinci okuma önbellekten');

  resetCache();
  const empty = await readUsage(async () => 'giriş yapın');
  assert.equal(empty.ok, false);
  assert.equal(empty.configured, true);
  assert.match(empty.error, /kota satırı döndürmedi/);

  resetCache();
  const down = await readUsage(async () => { throw new Error('agy bulunamadı'); });
  assert.equal(down.ok, false);
  assert.match(down.error, /agy okunamadı: agy bulunamadı/);
});

test('eşzamanlı istekler tek agy çağrısını paylaşır; hata önbelleklenmez', async () => {
  let calls = 0;
  const run = async () => { calls += 1; await new Promise((r) => setTimeout(r, 20)); return SAMPLE; };
  await Promise.all([readUsage(run), readUsage(run), readUsage(run)]);
  assert.equal(calls, 1);
  resetCache();
  let n = 0;
  const flaky = async () => { n += 1; if (n === 1) throw new Error('geçici'); return SAMPLE; };
  assert.equal((await readUsage(flaky)).ok, false);
  assert.equal((await readUsage(flaky)).ok, true);
});

test('wire: sürüm, çağrı adı, zarf', async () => {
  const run = async () => SAMPLE;
  assert.equal((await handleQuota('{', run))[0], 400);
  assert.equal((await handleQuota(JSON.stringify({ v: 2, method: 'usage.read' }), run))[0], 400);
  assert.equal((await handleQuota(JSON.stringify({ v: 1, method: 'x' }), run))[1].ok, false);
  const [status, env] = await handleQuota(JSON.stringify({ v: 1, requestId: 'r', method: 'usage.read', provider: 'ext-agy-kota', input: { credentials: {} } }), run);
  assert.equal(status, 200);
  assert.equal(env.ok, true);
  assert.equal(env.data.usage.windows['Claude / GPT · 5 saat'].valueLabel, '%100');
});

test('http: taşıyıcı belirteç zorunlu, /health ve /quota yanıt verir', async () => {
  const server = createServer('t', async () => SAMPLE).listen(0, '127.0.0.1');
  await new Promise((r) => server.once('listening', r));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    assert.equal((await fetch(`${base}/health`)).status, 401);
    assert.equal((await fetch(`${base}/health`, { headers: { Authorization: 'Bearer t' } })).status, 200);
    const res = await fetch(`${base}/quota`, { method: 'POST', headers: { Authorization: 'Bearer t' }, body: JSON.stringify({ v: 1, method: 'usage.read', input: { credentials: {} } }) });
    assert.equal((await res.json()).data.ok, true);
  } finally { server.close(); }
});
