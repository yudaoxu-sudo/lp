// lpexec 纯函数测试：node --test tests/
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {
  SLIP_TIERS, PREVIEW_TTL_MS, slippageTier, stableStringify, makePreviewId, makePreview,
  checkPreview, lockPath, withWalletLock
} from '../exec/lpexec.mjs';

const intent = {
  version: 1, action: 'lp-remove',
  params: { nft: '2846725', investment: 'inv1', ratio: '1', 'slippage-bps': '50' },
  preview: { balanceChange: [{ tokenSymbol: 'USDT', amount: '1.2' }] },
  created_at: '2026-10-22T03:00:00.000Z', expires_at: '2026-10-22T03:10:00.000Z'
};

test('滑点分档：stable/major/meme/max/emergency', () => {
  assert.equal(slippageTier('stable'), 10);
  assert.equal(slippageTier('major'), 30);
  assert.equal(slippageTier('meme'), 50);
  assert.equal(slippageTier('max'), 100);
  assert.equal(slippageTier('emergency'), 300);
  assert.equal(slippageTier('MEME'), 50);
  assert.throws(() => slippageTier('degen'), /unknown slippage category/);
  assert.throws(() => slippageTier(undefined), /unknown/);
  // 普通档不超过 1% 上限
  for (const k of ['stable', 'major', 'meme']) assert.ok(SLIP_TIERS[k] <= SLIP_TIERS.max);
});

test('stableStringify 与键顺序无关', () => {
  assert.equal(stableStringify({ b: 1, a: { d: [1, { y: 2, x: 1 }], c: null } }),
               stableStringify({ a: { c: null, d: [1, { x: 1, y: 2 }] }, b: 1 }));
});

test('preview_id：稳定 hash，参数变化即变化', () => {
  const id = makePreviewId(intent);
  assert.match(id, /^[0-9a-f]{16}$/);
  // 键顺序打乱、附加字段（hash/preview_id）不影响
  const shuffled = { created_at: intent.created_at, preview: intent.preview, params: { ratio: '1', 'slippage-bps': '50', investment: 'inv1', nft: '2846725' }, action: intent.action, hash: 'x', preview_id: 'y' };
  assert.equal(makePreviewId(shuffled), id);
  assert.notEqual(makePreviewId({ ...intent, params: { ...intent.params, ratio: '0.5' } }), id);
  assert.notEqual(makePreviewId({ ...intent, preview: { balanceChange: [] } }), id);
});

test('preview TTL 30 秒：内通过、过期报错', () => {
  const t0 = Date.parse('2026-10-22T03:00:00Z');
  const pv = makePreview(intent, t0);
  assert.equal(PREVIEW_TTL_MS, 30000);
  assert.equal(Date.parse(pv.expires_at) - t0, 30000);
  assert.equal(checkPreview(pv, t0 + 29_999, intent, pv.preview_id), true);
  assert.equal(checkPreview(pv, t0 + 30_000), true);           // 边界：恰好 30s 仍有效
  assert.throws(() => checkPreview(pv, t0 + 30_001), /expired/);
});

test('checkPreview：不匹配/缺失报错', () => {
  const t0 = Date.now();
  const pv = makePreview(intent, t0);
  assert.throws(() => checkPreview(pv, t0, intent, 'deadbeefdeadbeef'), /mismatch/);
  assert.throws(() => checkPreview(pv, t0, { ...intent, params: { ...intent.params, ratio: '0.3' } }), /does not match intent/);
  assert.throws(() => checkPreview(null, t0), /missing/);
  assert.throws(() => checkPreview({ preview_id: 'x' }, t0), /missing/);
});

test('withWalletLock：互斥、释放、回收陈旧锁', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'lpexec-lock-'));
  const w = '0xAbC0000000000000000000000000000000000001';
  const f = lockPath(w, dir);
  assert.equal(path.basename(f), 'lp-0xabc0000000000000000000000000000000000001.lock');
  // 同步：持锁期间再次获取失败；结束后释放
  const out = withWalletLock(w, () => {
    assert.ok(fs.existsSync(f));
    assert.throws(() => withWalletLock(w, () => 1, dir), /locked by pid/);
    return 42;
  }, dir);
  assert.equal(out, 42);
  assert.ok(!fs.existsSync(f));
  // 抛错也释放
  assert.throws(() => withWalletLock(w, () => { throw new Error('boom'); }, dir), /boom/);
  assert.ok(!fs.existsSync(f));
  // 异步：promise 结束后释放
  const v = await withWalletLock(w, async () => { assert.ok(fs.existsSync(f)); return 'ok'; }, dir);
  assert.equal(v, 'ok');
  assert.ok(!fs.existsSync(f));
  // 陈旧锁（pid 不存在）被回收
  fs.writeFileSync(f, JSON.stringify({ pid: 99999999, at: 'old' }));
  assert.equal(withWalletLock(w, () => 'reclaimed', dir), 'reclaimed');
  fs.rmSync(dir, { recursive: true, force: true });
});
