#!/usr/bin/env node
// lpexec — 受限 LP 执行包装层。v1 只允许 preview + 两段式 execute。
// 依赖：baw (Binance Agentic Wallet CLI)，已在本机配对。
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';

const BAW = process.env.BAW_BIN || '/usr/local/bin/baw';
const DIR = process.env.LPEXEC_DIR || '/var/log/lp-exec';
const INTENTS = path.join(DIR, 'intents');
const TTL_MS = 10 * 60 * 1000;
const TOKENS = {
  USDT: '0x55d398326f99059ff775485246999027b3197955',
  BTW: '0x444045b0ee1ee319a660a5e3d604ca0ffa35acaa',
  BNB: '0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee'
};
const MAX_AMOUNT = 1;       // 测试期单笔上限 1 USDT
const MAX_SLIP_BPS = 50;    // 0.5%
const MAX_RANGE = 30;       // ±30%
const MAX_LIMIT = 1000;     // 钱包日限额高于此值拒绝执行

const die = (m, code = 1) => { console.error(m); process.exit(code); };
const sha = (s) => crypto.createHash('sha256').update(s).digest('hex');
function baw(args) {
  try {
    const out = execFileSync(BAW, [...args, '--json'], { encoding: 'utf8', timeout: 60000 });
    return { code: 0, json: JSON.parse(out) };
  } catch (e) {
    const out = (e.stdout || '').toString();
    let json = null; try { json = JSON.parse(out); } catch {}
    return { code: e.status ?? 1, json, raw: out || String(e.message) };
  }
}
function settings() {
  const r = baw(['wallet', 'settings']);
  return r.json?.data || null;
}
function parse(argv) {
  const o = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith('--')) {
      const k = a.slice(2);
      const v = argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[++i] : true;
      o[k] = v;
    }
  }
  return o;
}
function need(o, keys) { for (const k of keys) if (o[k] === undefined) die(`missing --${k}`); }

function preview(actionArg, o) {
  const action = ({ add: 'lp-add', remove: 'lp-remove', claim: 'claim' })[actionArg];
  if (!action) die(`unsupported action: ${actionArg}`);
  const token = String(o.token || 'USDT').toUpperCase();
  if (!TOKENS[token]) die(`token not allowed: ${token}`);
  let amount = null;
  if (action === 'lp-add') {
    amount = Number(o.amount);
    if (!(amount > 0) || amount > MAX_AMOUNT) die(`amount must be >0 and <= ${MAX_AMOUNT}`);
  }
  if (action === 'lp-remove') {
    const ratio = Number(o.ratio || 1);
    if (!(ratio > 0 && ratio <= 1)) die('ratio must be 0..1');
  }
  const slip = Number(o['slippage-bps'] || 50);
  if (!(slip >= 1 && slip <= MAX_SLIP_BPS)) die(`slippage-bps must be 1..${MAX_SLIP_BPS}`);
  const range = o['price-range'] === undefined ? null : Number(o['price-range']);
  if (range !== null && (!(range > 0) || range > MAX_RANGE)) die(`price-range must be 0..${MAX_RANGE}`);
  need(o, ['investment']);
  if (action === 'lp-remove' || action === 'claim') need(o, ['nft']);
  const args = ['defi', 'preview', '--action', action, '--investmentId', o.investment, '--binanceChainId', '56', '--gasLevel', 'MEDIUM'];
  if (action === 'lp-add') {
    if (o.nft) {
      args.push('--nftId', o.nft, '--tokenAddress', TOKENS[token], '--amount', String(amount));
      if (range !== null) args.push('--priceRange', String(range));
    } else {
      if (range === null) die('new position needs --price-range (no --nft given)');
      args.push('--tokenAddress', TOKENS[token], '--amount', String(amount), '--priceRange', String(range));
    }
  } else if (action === 'lp-remove') {
    args.push('--nftId', o.nft, '--ratio', String(Number(o.ratio || 1)));
  } else if (action === 'claim') {
    args.push('--claimType', 'LP_FEE', '--nftId', o.nft);
  } else die(`unsupported action: ${action}`);
  args.push('--slippageBps', String(slip));
  const r = baw(args);
  if (!r.json?.success) die(`preview failed: ${JSON.stringify(r.json?.error || r.raw).slice(0, 300)}`);
  const base = { version: 1, action, params: o, preview: r.json.data, created_at: new Date().toISOString(), expires_at: new Date(Date.now() + TTL_MS).toISOString() };
  const hash = sha(JSON.stringify(base));
  const intent = { ...base, hash };
  fs.mkdirSync(INTENTS, { recursive: true });
  fs.writeFileSync(path.join(INTENTS, `${hash}.json`), JSON.stringify(intent, null, 2));
  console.log(JSON.stringify({ ok: true, hash, intent: path.join(INTENTS, `${hash}.json`), preview: r.json.data }, null, 2));
}

function execute(o) {
  need(o, ['intent', 'confirm']);
  const intent = JSON.parse(fs.readFileSync(o.intent, 'utf8'));
  if (intent.hash !== sha(JSON.stringify({ version: intent.version, action: intent.action, params: intent.params, preview: intent.preview, created_at: intent.created_at, expires_at: intent.expires_at }))) die('intent hash mismatch');
  if (Date.now() > Date.parse(intent.expires_at)) die('intent expired');
  if (!String(o.confirm).toLowerCase().startsWith(intent.hash.slice(0, 8))) die('confirm token mismatch (use first 8 of hash)');
  const s = settings();
  const limit = Number(s?.dailyLimit ?? 0);
  if (limit > MAX_LIMIT && o['accept-limit'] !== true) die(`wallet daily limit ${limit} > ${MAX_LIMIT}; lower it in Binance App first (or pass --accept-limit for a small test)`);
  if (limit > MAX_LIMIT) console.error(`WARN: daily limit ${limit} > ${MAX_LIMIT}; proceeding because --accept-limit was passed`);
  const p = intent.params;
  const token = String(p.token || 'USDT').toUpperCase();
  const args = ['defi', intent.action === 'lp-add' ? 'lp-add' : intent.action === 'lp-remove' ? 'lp-remove' : 'claim'];
  args.push('--investmentId', p.investment, '--binanceChainId', '56', '--gasLevel', 'MEDIUM');
  if (intent.action === 'lp-add') {
    if (p.nft) args.push('--nftId', p.nft, '--tokenAddress', TOKENS[token], '--amount', String(p.amount), '--slippageBps', String(p['slippage-bps'] || 50));
    else args.push('--tokenAddress', TOKENS[token], '--amount', String(p.amount), '--priceRange', String(p['price-range']), '--slippageBps', String(p['slippage-bps'] || 50));
  }
  if (intent.action === 'lp-remove') args.push('--nftId', p.nft, '--ratio', String(Number(p.ratio || 1)), '--slippageBps', String(p['slippage-bps'] || 50));
  if (intent.action === 'claim') args.push('--claimType', 'LP_FEE', '--nftId', p.nft);
  if (o.approve === true) args.push('--force');
  const r = baw(args);
  fs.mkdirSync(path.join(DIR, 'receipts'), { recursive: true });
  fs.writeFileSync(path.join(DIR, 'receipts', `${intent.hash.slice(0, 12)}-${Date.now()}.json`), JSON.stringify({ intent, result: r }, null, 2));
  console.log(JSON.stringify({ action: intent.action, exit: r.code, result: r.json || r.raw }, null, 2));
  if (r.code === 2 || r.json?.confirming) console.error('CONFIRMING: 已提交待确认；在 Binance App 确认后，用 --approve 重跑同一 intent。');
}

function planRebalance(o) {
  need(o, ['nft', 'investment']);
  const range = Number(o['price-range'] || 10);
  const slip = Number(o['slippage-bps'] || 50);
  if (!(range > 0 && range <= MAX_RANGE)) die(`price-range must be 0..${MAX_RANGE}`);
  const r = baw(['defi', 'preview', '--action', 'lp-remove', '--investmentId', o.investment, '--nftId', o.nft, '--ratio', '1', '--binanceChainId', '56', '--gasLevel', 'MEDIUM', '--slippageBps', String(slip)]);
  if (!r.json?.success) die(`remove preview failed: ${JSON.stringify(r.json?.error || r.raw).slice(0, 200)}`);
  const changes = r.json.data.balanceChange || [];
  const usdt = (changes.find(x => x.tokenSymbol === 'USDT') || {}).amount || null;
  const btw = (changes.find(x => x.tokenSymbol === 'BTW') || {}).amount || null;
  const addCmd = `node lpexec.mjs preview add --investment ${o.investment} --amount ${usdt} --price-range ${range} --slippage-bps ${slip}`;
  const plan = { created_at: new Date().toISOString(), nft: o.nft, range_pct: range, remove_preview: r.json.data, expected: { usdt, btw }, next_add_command: addCmd };
  const dir = path.join(DIR, 'plans'); fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, `rebalance-${Date.now()}.json`);
  fs.writeFileSync(file, JSON.stringify(plan, null, 2));
  console.log(JSON.stringify({ ok: true, plan: file, expected: plan.expected, next_add_command: addCmd }, null, 2));
}

function status() {
  const p = baw(['defi', 'position', '--binanceChainId', '56']);
  if (!p.json?.success) die(`position failed: ${JSON.stringify(p.json?.error || p.raw).slice(0, 200)}`);
  const d = p.json.data || {};
  console.log(`总价值 $${d.deFiTotalValue}`);
  for (const proto of d.deFiProtocolVOList || []) for (const pool of proto.poolList || []) for (const pc of pool.positionCollectionList || []) for (const pos of pc.positionList || []) {
    const det = pos.positionDetail || {};
    console.log(`${pos.underlyingAssetName} NFT ${det.positionIndex} ticks ${det.tickLower}-${det.tickUpper} active=${det.active}`);
    for (const t of pos.tokenList?.reward || []) console.log(`  reward ${t.tokenSymbol} ${t.tokenAmount} (~$${(Number(t.tokenAmount) * Number(t.tokenPrice || 0)).toFixed(3)})`);
  }
  const b = baw(['wallet', 'balance']);
  if (b.json?.success) for (const x of b.json.data || []) if (x.binanceChainId === '56') console.log(`balance ${x.symbol} ${x.balance} (~$${Number(x.value).toFixed(3)})`);
}

const args = process.argv.slice(2);
const cmd = args[0];
if (cmd === 'preview') preview(args[1], parse(args.slice(2)));
else if (cmd === 'execute') execute(parse(args.slice(1)));
else if (cmd === 'status') status();
else if (cmd === 'plan-rebalance') planRebalance(parse(args.slice(1)));
else die('usage: lpexec preview <add|remove|claim> ... | lpexec execute --intent FILE --confirm HASH8 [--approve]');
