#!/usr/bin/env node
// Server-side LP candidate scanner (v0). No dependencies.
// Env: LP_SCAN_STATE, LP_SCAN_OUT, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
import fs from 'node:fs';
import path from 'node:path';

const CHAINS = ['bsc', 'x-layer', 'solana', 'base', 'eth', 'robinhood', 'arc'];
const BATCH = 4;
const STATE = process.env.LP_SCAN_STATE || '/var/lib/lp-scan/state.json';
const OUT = process.env.LP_SCAN_OUT || '/var/log/lp-scan/latest.json';
const MIN_SCORE = 60;
const now = Date.now();

function num(v) { const n = Number(v); return Number.isFinite(n) ? n : null; }
function short(a) { const s = String(a || ''); return s.length > 12 ? `${s.slice(0, 6)}…${s.slice(-4)}` : s; }
function loadState() { try { return JSON.parse(fs.readFileSync(STATE, 'utf8')); } catch { return { seen: {}, lastRun: 0 }; } }
function saveState(s) { fs.mkdirSync(path.dirname(STATE), { recursive: true }); fs.writeFileSync(STATE, JSON.stringify(s, null, 2)); }

async function get(network) {
  const url = `https://api.geckoterminal.com/api/v2/networks/${network}/trending_pools?page=1`;
  for (let i = 0; i < 2; i++) {
    const r = await fetch(url, { headers: { accept: 'application/json', 'user-agent': 'lp-scan/1.0' }, signal: AbortSignal.timeout(12000) });
    if (r.ok) return (await r.json()).data || [];
    if (r.status === 429) { await new Promise(res => setTimeout(res, 2000)); continue; }
    throw new Error(`HTTP_${r.status}`);
  }
  throw new Error('HTTP_429_after_retry');
}

function score(pool) {
  const a = pool.attributes || {};
  const liq = num(a.reserve_in_usd), vol = num(a.volume_usd?.h24), chg = num(a.price_change_percentage?.h24);
  const created = Date.parse(a.pool_created_at || '');
  const age = Number.isFinite(created) ? (now - created) / 3600000 : null;
  const turn = liq > 0 && vol > 0 ? vol / liq : null;
  const why = []; let s = 0;
  // 换手只分层和标记，不再因为 >50 一票扣死。
  if (turn !== null && turn < 1) { s -= 10; why.push('turnover_lt1'); }
  else if (turn !== null && turn <= 10) { s += 10; why.push('turnover_1_10'); }
  else if (turn !== null && turn <= 50) { s += 15; why.push('turnover_10_50'); }
  else if (turn !== null && turn <= 200) { s += 10; why.push('turnover_50_200_high'); }
  else if (turn !== null) { s += 10; why.push('turnover_gt200_extreme'); }
  if (age !== null && age >= 1 && age <= 72) { s += 30; why.push('age_1_72h'); }
  if (chg !== null && chg >= -10 && chg <= 200) { s += 20; why.push('chg_-10_200'); }
  if (chg !== null && chg < -10) { s -= 20; why.push('chg_lt_-10_penalty'); }
  let status = 'eligible';
  if ([liq, vol, chg, age, turn].some(v => v === null)) status = 'missing_metrics';
  else if (chg > 500 || chg < -90) status = 'anomaly_excluded';
  else if (chg < -50) status = 'crash_excluded';
  else if (age < 1) status = 'observe_lt1h';
  else if (s < MIN_SCORE) status = 'weak_signal';
  return { s, why, status, liq, vol, chg, turn, age };
}

const errors = [];
const state = loadState();
const cooldown = state.cooldown || {};
const cursor = Number(state.cursor || 0);
const rotated = [...CHAINS.slice(cursor), ...CHAINS.slice(0, cursor)];
const batch = rotated.filter(c => !(cooldown[c] && cooldown[c] > now)).slice(0, BATCH);
const all = [];
for (const chain of batch) {
  try {
    const pools = await get(chain);
    for (const p of pools) {
      const a = p.attributes || {};
      const address = String(a.address || '');
      if (!address) continue;
      const m = score(p);
      const name = String(a.name || '');
      const parts = name.split('/').map(x => x.trim());
      const quoteSymbol = parts.length > 1 ? parts[parts.length - 1] : '';
      const feePct = num(a.pool_fee_percentage);
      const rel = p.relationships || {};
      const baseId = rel.base_token && rel.base_token.data ? String(rel.base_token.data.id || '') : '';
      const quoteId = rel.quote_token && rel.quote_token.data ? String(rel.quote_token.data.id || '') : '';
      const baseAddr = baseId ? baseId.split('_').pop() : '';
      const quoteAddr = quoteId ? quoteId.split('_').pop() : '';
      all.push({
        chain, address, name, symbol: parts[0] || '',
        pool: short(address), pool_full: address,
        contract: baseAddr, quote_contract: quoteAddr,
        quote_symbol: quoteSymbol,
        fee: feePct === null ? null : feePct / 100,
        category_hint: null,
        coverage_15m: null,
        reward: null,
        security: null,
        liq: m.liq, vol24h: m.vol, chg24h: m.chg, turnover: m.turn, age_h: m.age,
        score: m.s, status: m.status, why: m.why,
        link: `https://www.geckoterminal.com/${chain}/pools/${address}`
      });
    }
  } catch (e) { errors.push(`${chain}:${e.message}`); if (String(e.message).includes('429')) cooldown[chain] = now + 1800000; }
  await new Promise(r => setTimeout(r, 1200));
}

const qualified = all.filter(x => x.status === 'eligible').sort((a, b) => b.score - a.score);
const fresh = qualified.filter(x => {
  const prev = state.seen[x.chain + ':' + x.address];
  return !prev || (now - prev.at > 6 * 3600000) || (x.score - (prev.score || 0) >= 10);
});

const result = {
  scanned_at: new Date(now).toISOString(),
  qualified: qualified.length,
  fresh: fresh.length,
  top: qualified.slice(0, 5),
  errors,
  counts: { pools: all.length, chains: CHAINS.length }
};
fs.mkdirSync(path.dirname(OUT), { recursive: true });
fs.writeFileSync(OUT, JSON.stringify(result, null, 2));

// Optional Telegram push: only fresh qualified candidates
if (fresh.length && process.env.TELEGRAM_BOT_TOKEN && process.env.TELEGRAM_CHAT_ID) {
  const lines = [`【扫链】${fresh.length} 个新候选`, ...fresh.slice(0, 3).map(x => `${x.chain} ${x.symbol} ${x.pool} 换手${x.turnover?.toFixed(1)} 池龄${x.age_h?.toFixed(0)}h 涨跌${x.chg24h?.toFixed(1)}% 流动性$${((x.liq||0)/1000).toFixed(0)}K 成交$${((x.vol24h||0)/1000).toFixed(0)}K ${x.link}`)];
  try {
    const r = await fetch(`https://api.telegram.org/bot${process.env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ chat_id: process.env.TELEGRAM_CHAT_ID, text: lines.join('\n'), disable_web_page_preview: true }),
      signal: AbortSignal.timeout(8000)
    });
    if (!r.ok) console.error('telegram_failed', r.status, (await r.text()).slice(0, 200));
  } catch (e) { console.error('telegram_error', String(e.message)); }
}

if (fresh.length && process.env.CUE_WEBHOOK_URL) {
  const payload = { type: 'candidate_scan', scanned_at: result.scanned_at, source: 'server_scanner', candidates: fresh.slice(0, 3).map(x => ({ ...x, pool_full: x.address })) };
  try {
    const r = await fetch(process.env.CUE_WEBHOOK_URL, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(payload), signal: AbortSignal.timeout(8000) });
    if (!r.ok) console.error('cue_webhook_failed', r.status);
  } catch (e) { console.error('cue_webhook_error', String(e.message)); }
}
for (const x of fresh) state.seen[x.chain + ':' + x.address] = { at: now, score: x.score };
state.lastRun = now;
state.cursor = (cursor + BATCH) % CHAINS.length;
state.cooldown = cooldown;
// keep state bounded
const entries = Object.entries(state.seen).sort((a, b) => b[1].at - a[1].at).slice(0, 500);
state.seen = Object.fromEntries(entries);
saveState(state);

console.log(JSON.stringify({ scanned_at: result.scanned_at, pools: result.counts.pools, qualified: result.qualified, fresh: result.fresh, errors: errors.length }));
