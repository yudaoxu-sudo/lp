import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { Interface, ZeroAddress } from 'ethers';

export const MANAGER = '0x7b8A01B39D58278b5DE7e48c8449c9f4F5170613'.toLowerCase();
export const FACTORY = '0xdB1d10011AD0Ff90774D0C6Bb92e5C5c8b4461F7'.toLowerCase();
const managerABI = new Interface([
  'function ownerOf(uint256) view returns(address)',
  'function factory() view returns(address)',
  'function positions(uint256) view returns(uint96 nonce,address operator,address token0,address token1,uint24 fee,int24 tickLower,int24 tickUpper,uint128 liquidity,uint256 feeGrowthInside0LastX128,uint256 feeGrowthInside1LastX128,uint128 tokensOwed0,uint128 tokensOwed1)'
]);
const factoryABI = new Interface(['function getPool(address,address,uint24) view returns(address)']);
const poolABI = new Interface(['function slot0() view returns(uint160 sqrtPriceX96,int24 tick,uint16 observationIndex,uint16 observationCardinality,uint16 observationCardinalityNext,uint8 feeProtocol,bool unlocked)']);
const tokenABI = new Interface(['function decimals() view returns(uint8)']);
const ALLOWED_METHODS = new Set(['eth_chainId', 'eth_blockNumber', 'eth_getBlockByNumber', 'eth_call']);
export const DEFAULT_CONFIG = {
  token_id: '2846725', chain_id: 56,
  manager: MANAGER, factory: FACTORY,
  rpc_urls: ['https://bsc-dataseed.bnbchain.org', 'https://bsc-dataseed.defibit.io', 'https://bsc-dataseed.ninicoin.io'],
  interval_ms: 60000, rpc_timeout_ms: 7000, round_timeout_ms: 50000,
  confirmations: 3, max_block_age_seconds: 120, near_boundary_fraction: 0.1,
  price_alert_percent: 5, failure_threshold: 3, trial_hours: 24, strategy: '',
  webhook_url: '', telegram_bot_token: '', telegram_chat_id: '', state_dir: '/var/lib/lp-monitor', log_dir: '/var/log/lp-monitor'
};
const now = () => new Date().toISOString();
function invariant(value, message) { if (!value) throw new Error(message); }
export function classify(tick, lower, upper, fraction = 0.1) {
  invariant(Number.isInteger(tick) && lower < upper && Math.abs(tick) <= 887272, 'Invalid tick/range');
  if (tick < lower) return 'below';
  if (tick >= upper) return 'above'; // Uniswap active interval is [lower, upper).
  const width = upper - lower;
  if (tick - lower <= width * fraction) return 'near_lower';
  if (upper - tick <= width * fraction) return 'near_upper';
  return 'inside';
}
export function priceMoved(sqrt, baseline, percent = 5) {
  const p = BigInt(sqrt) ** 2n, b = BigInt(baseline) ** 2n;
  invariant(b > 0n, 'Invalid price baseline');
  const diff = p > b ? p - b : b - p;
  return diff * 10000n >= b * BigInt(Math.round(percent * 100));
}
export function decodeSlot(raw) {
  const s = poolABI.decodeFunctionResult('slot0', raw);
  return { sqrt_price_x96: s[0].toString(), tick: Number(s[1]) };
}
export function vote(readings) {
  const groups = new Map();
  for (const r of readings.filter(x => x.ok)) {
    const key = JSON.stringify(r.fingerprint);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(r);
  }
  return [...groups.values()].find(g => g.length >= 2) || null;
}
export function transition(previous, sample, cfg = DEFAULT_CONFIG) {
  const s = structuredClone(previous);
  const reasons = [];
  if (!s.last_sample) reasons.push('initial_state');
  if (s.failure_announced) reasons.push('recovered');
  if (s.last_sample && s.last_sample.status !== sample.status) {
    reasons.push('state_changed');
    if (sample.status.startsWith('near_')) reasons.push('near_boundary');
    if (['below', 'above'].includes(sample.status)) reasons.push('out_of_range');
    const strategy = String(cfg.strategy || '');
    if (strategy === 'B_no_swap' || strategy === 'B_roll_swap') {
      if (sample.status === 'below') reasons.push('playbook_exit_below');
      if (sample.status === 'above') reasons.push('playbook_out_above_hold_quote');
    } else if (strategy === 'CJ' && ['below', 'above'].includes(sample.status)) {
      reasons.push('playbook_exit_range');
    }
  }
  if (!s.price_baseline_sqrt) s.price_baseline_sqrt = sample.sqrt_price_x96;
  const positionIdentity = x => JSON.stringify([x.owner, x.pool, x.tick_lower, x.tick_upper, x.liquidity]);
  if (s.last_sample && positionIdentity(s.last_sample) !== positionIdentity(sample)) reasons.push('position_changed');
  const samePair = !s.last_sample || (s.last_sample.token0 === sample.token0 && s.last_sample.token1 === sample.token1);
  if (!samePair) s.price_baseline_sqrt = sample.sqrt_price_x96;
  const baseline = s.price_baseline_sqrt;
  if (samePair && priceMoved(sample.sqrt_price_x96, baseline, cfg.price_alert_percent)) {
    reasons.push('price_move_ge_5pct');
    s.price_baseline_sqrt = sample.sqrt_price_x96;
  }
  s.last_success_at = sample.observed_at;
  s.consecutive_failures = 0;
  s.failure_announced = false;
  s.last_sample = sample;
  return { state: s, reasons, price_baseline_sqrt: baseline, previous_status: previous.last_sample?.status || null };
}
export function failed(previous, error, cfg = DEFAULT_CONFIG) {
  const s = structuredClone(previous);
  s.consecutive_failures = (s.consecutive_failures || 0) + 1;
  s.last_error = error;
  s.last_failure_at = now();
  const notify = s.consecutive_failures >= cfg.failure_threshold && !s.failure_announced;
  if (notify) s.failure_announced = true;
  return { state: s, notify };
}
let requestID = 0;
async function rpc(url, method, params, cfg, signal) {
  invariant(ALLOWED_METHODS.has(method), 'Non-read-only RPC prohibited');
  const response = await fetch(url, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id: ++requestID, method, params }),
    signal: AbortSignal.any([signal, AbortSignal.timeout(cfg.rpc_timeout_ms)])
  });
  invariant(response.ok, `RPC HTTP ${response.status}`);
  const body = await response.json();
  invariant(!body.error, `RPC error: ${JSON.stringify(body.error)}`);
  invariant(body.result !== undefined && body.result !== null, 'RPC returned null');
  return body.result;
}
async function call(url, address, abi, name, args, block, cfg, signal) {
  const raw = await rpc(url, 'eth_call', [{ to: address, data: abi.encodeFunctionData(name, args) }, block], cfg, signal);
  return { raw: raw.toLowerCase(), decoded: abi.decodeFunctionResult(name, raw) };
}
async function readSource(head, block, cfg, signal) {
  const url = head.url;
  const manager = (cfg.manager || MANAGER).toLowerCase();
  const factoryContract = (cfg.factory || FACTORY).toLowerCase();
  try {
    const header = await rpc(url, 'eth_getBlockByNumber', [block, false], cfg, signal);
    invariant(header.number === block && /^0x[0-9a-f]{64}$/i.test(header.hash), 'Invalid block header');
    const age = Date.now() / 1000 - Number(BigInt(header.timestamp));
    invariant(age >= -30 && age <= cfg.max_block_age_seconds, `Stale/future block age=${age.toFixed(0)}s`);
    const [owner, position, factory] = await Promise.all([
      call(url, manager, managerABI, 'ownerOf', [cfg.token_id], block, cfg, signal),
      call(url, manager, managerABI, 'positions', [cfg.token_id], block, cfg, signal),
      call(url, manager, managerABI, 'factory', [], block, cfg, signal)
    ]);
    invariant(factory.decoded[0].toLowerCase() === factoryContract, 'Unexpected NFT factory');
    const p = position.decoded;
    invariant(p[2] !== ZeroAddress && p[3] !== ZeroAddress, 'Empty NFT position');
    const pool = await call(url, factoryContract, factoryABI, 'getPool', [p[2], p[3], p[4]], block, cfg, signal);
    const poolAddress = pool.decoded[0].toLowerCase();
    invariant(poolAddress !== ZeroAddress, 'No Uniswap pool');
    const [slot, dec0, dec1] = await Promise.all([
      call(url, poolAddress, poolABI, 'slot0', [], block, cfg, signal),
      call(url, p[2], tokenABI, 'decimals', [], block, cfg, signal),
      call(url, p[3], tokenABI, 'decimals', [], block, cfg, signal)
    ]);
    const tick = Number(slot.decoded[1]);
    const lower = Number(p[5]), upper = Number(p[6]);
    invariant(lower >= -887272 && upper <= 887272 && lower < upper, 'Invalid position ticks');
    const sqrt = slot.decoded[0].toString();
    invariant(BigInt(sqrt) > 0n && Math.abs(tick) <= 887272, 'Invalid slot0');
    const d0 = Number(dec0.decoded[0]), d1 = Number(dec1.decoded[0]);
    const scale = 10 ** (d0 - d1);
    const price = (Number(sqrt) / 2 ** 96) ** 2 * scale;
    invariant(Number.isFinite(price) && price > 0, 'Invalid human price');
    const sample = {
      chain_id: cfg.chain_id, token_id: cfg.token_id, manager: manager, factory: factoryContract,
      block_number: Number(BigInt(block)), block_hash: header.hash.toLowerCase(), block_timestamp: new Date(Number(BigInt(header.timestamp)) * 1000).toISOString(),
      owner: owner.decoded[0].toLowerCase(), pool: poolAddress,
      token0: p[2].toLowerCase(), token1: p[3].toLowerCase(), decimals0: d0, decimals1: d1,
      fee: Number(p[4]), liquidity: p[7].toString(), tick_lower: lower, tick_upper: upper,
      tick, sqrt_price_x96: sqrt, status: classify(tick, lower, upper, cfg.near_boundary_fraction),
      price_token1_per_token0: price, price_token0_per_token1: 1 / price,
      lower_price_token1_per_token0: 1.0001 ** lower * scale,
      upper_price_token1_per_token0: 1.0001 ** upper * scale,
      near_rule: 'within 10% of total tick-range width; lower inclusive, upper exclusive'
    };
    return { ok: true, url, sample, fingerprint: [sample.block_hash, owner.raw, position.raw, factory.raw, pool.raw, slot.raw, dec0.raw, dec1.raw] };
  } catch (error) { return { ok: false, url, error: String(error.message).slice(0, 500) }; }
}
export async function collect(cfg) {
  const signal = AbortSignal.timeout(cfg.round_timeout_ms);
  const heads = await Promise.all(cfg.rpc_urls.map(async url => {
    try {
      const chain = await rpc(url, 'eth_chainId', [], cfg, signal);
      invariant(Number(BigInt(chain)) === cfg.chain_id, `Wrong chain ID ${chain}`);
      const head = Number(BigInt(await rpc(url, 'eth_blockNumber', [], cfg, signal)));
      return { ok: true, url, head };
    } catch (e) { return { ok: false, url, error: String(e.message).slice(0, 500) }; }
  }));
  const healthy = heads.filter(x => x.ok).sort((a, b) => b.head - a.head);
  invariant(healthy.length >= 2, `Fewer than 2 chain-56 RPCs: ${JSON.stringify(heads)}`);
  // Second-highest head is available on at least two sources; subtract confirmations.
  const height = healthy[1].head - cfg.confirmations;
  invariant(height > 0, 'Invalid common block height');
  const block = '0x' + height.toString(16);
  const readings = await Promise.all(heads.map(h => h.ok ? readSource(h, block, cfg, signal) : h));
  const quorum = vote(readings);
  const evidence = readings.map(r => ({ url: r.url, ok: r.ok, ...(r.ok ? { block_hash: r.sample.block_hash, agrees: quorum?.includes(r) || false } : { error: r.error }) }));
  invariant(quorum, `No 2-of-3 identical snapshots: ${JSON.stringify(evidence)}`);
  return { ...quorum[0].sample, observed_at: now(), quorum_count: quorum.length, sources: evidence };
}
function dayShanghai() { return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date()); }
function append(file, object) { fs.appendFileSync(file, JSON.stringify(object) + '\n', { mode: 0o640 }); }
function save(file, state) {
  const tmp = file + '.tmp';
  const fd = fs.openSync(tmp, 'w', 0o600);
  try { fs.writeFileSync(fd, JSON.stringify(state, null, 2) + '\n'); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
  fs.renameSync(tmp, file);
}
function loadConfig() {
  const file = process.env.LP_MONITOR_CONFIG || '/etc/lp-monitor/config.json';
  const cfg = { ...DEFAULT_CONFIG, ...JSON.parse(fs.readFileSync(file, 'utf8')) };
  invariant(cfg.chain_id === 56 && /^\d+$/.test(String(cfg.token_id)), 'BSC token_id required');
  invariant(cfg.rpc_urls.length === 3 && new Set(cfg.rpc_urls).size === 3, 'Three distinct RPC URLs required');
  invariant(cfg.interval_ms === 60000 && cfg.failure_threshold === 3 && cfg.price_alert_percent === 5 && cfg.near_boundary_fraction === 0.1, 'Alert policy must match approved configuration');
  invariant(cfg.trial_hours >= 24 && cfg.trial_hours <= 8760 && cfg.round_timeout_ms < cfg.interval_ms, 'Invalid trial/timeout configuration');
  for (const url of cfg.rpc_urls) invariant(new URL(url).protocol === 'https:', 'HTTPS RPC required');
  if (cfg.webhook_url) invariant(new URL(cfg.webhook_url).protocol === 'https:', 'HTTPS webhook required');
  if (cfg.telegram_bot_token) invariant(/^\d{6,12}:[A-Za-z0-9_-]{30,}$/.test(cfg.telegram_bot_token), 'Invalid Telegram bot token');
  if (cfg.telegram_chat_id) invariant(/^-?\d{5,20}$/.test(String(cfg.telegram_chat_id)), 'Invalid Telegram chat id');
  invariant(Boolean(cfg.webhook_url) || Boolean(cfg.telegram_bot_token && cfg.telegram_chat_id), 'No alert channel configured');
  return cfg;
}
async function sendTelegram(cfg, event) {
  const names = { initial_state: '初始状态', state_changed: '状态变化', near_boundary: '接近区间边界', out_of_range: '越出区间', position_changed: '仓位变化', price_move_ge_5pct: '价格变动≥5%', playbook_exit_below: 'B下界止损', playbook_out_above_hold_quote: 'B出上界持quote', playbook_exit_range: 'CJ出界退出', consecutive_3_failures: '连续读取失败', recovered: '已恢复', status_report: '当前状态', test: '通道测试' };
  const rs = (event.reasons || []).map(r => names[r] || r).join('、') || '告警';
  const pair = cfg.pair || (cfg.token_id ? `NFT #${cfg.token_id}` : 'LP');
  const lines = [`【LP 监控】${pair} · ${rs}`];
  if (Number.isFinite(Number(event.price_token1_per_token0)) && Number(event.price_token1_per_token0) > 0) {
    const price = Number(event.price_token1_per_token0);
    const entry = Number(cfg.entry_price);
    let line = `价格 $${price.toFixed(4)}`;
    if (entry > 0) line += `（入场 $${entry.toFixed(4)}，${((price / entry - 1) * 100).toFixed(1)}%）`;
    line += `（tick ${event.tick}）`;
    lines.push(line);
  }
  if (Number.isFinite(Number(event.lower_price_token1_per_token0)) && Number(event.lower_price_token1_per_token0) > 0) lines.push(`区间 $${Number(event.lower_price_token1_per_token0).toFixed(4)} – $${Number(event.upper_price_token1_per_token0).toFixed(4)}`);
  let valueShown = false;
  try {
    const vf = cfg.value_file || '/var/lib/lp-monitor/2846725/value.json';
    const v = JSON.parse(fs.readFileSync(vf, 'utf8'));
    if (Date.now() - Date.parse(v.at) < 300000 && Number(v.total_value_usd) > 0) {
      const total = Number(v.total_value_usd) + Number(v.rewards_usd || 0);
      const entry = Number(cfg.entry_value_usd);
      let line = `仓位 $${Number(v.total_value_usd).toFixed(2)} + 未领 $${Number(v.rewards_usd || 0).toFixed(2)} = $${total.toFixed(2)}`;
      if (entry > 0) line += `（入场 $${entry.toFixed(2)}，${((total / entry - 1) * 100).toFixed(1)}%）`;
      lines.push(line); valueShown = true;
    }
  } catch {}
  if (!valueShown && event.liquidity && Number(event.price_token1_per_token0) > 0) {
    const L = Number(event.liquidity), lo = Number(event.tick_lower), hi = Number(event.tick_upper), t = Number(event.tick);
    const sp = 1.0001 ** (t / 2), sl = 1.0001 ** (lo / 2), sh = 1.0001 ** (hi / 2);
    let a0, a1;
    if (t < lo) { a0 = L * (sh - sl) / (sl * sh); a1 = 0; }
    else if (t >= hi) { a0 = 0; a1 = L * (sh - sl); }
    else { a0 = L * (sh - sp) / (sp * sh); a1 = L * (sp - sl); }
    a0 /= 10 ** Number(event.decimals0); a1 /= 10 ** Number(event.decimals1);
    const value = a0 + a1 * Number(event.price_token1_per_token0);
    const entry = Number(cfg.entry_value_usd);
    let line = `仓位约 $${value.toFixed(2)}`;
    if (entry > 0) line += `（入场 $${entry.toFixed(2)}，${((value / entry - 1) * 100).toFixed(1)}%）`;
    lines.push(line);
  }
  if (event.status) { const zh = { inside: '区间内', near_lower: '接近下界', near_upper: '接近上界', below: '已跌破下界（出区间）', above: '已涨破上界（出区间）' }; lines.push(`状态 ${zh[event.status] || event.status}`); }
  if (event.error) lines.push(`错误 ${String(event.error).slice(0, 160)}`);
  lines.push(`时间 ${event.at || now()}`);
  const text = lines.join('\n').slice(0, 3900);
  const r = await fetch(`https://api.telegram.org/bot${cfg.telegram_bot_token}/sendMessage`, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ chat_id: cfg.telegram_chat_id, text, disable_web_page_preview: true }),
    signal: AbortSignal.timeout(8000), redirect: 'error'
  });
  invariant(r.ok, `Telegram HTTP ${r.status}`);
  const body = await r.json();
  invariant(body.ok, `Telegram error: ${body.description || 'unknown'}`);
  return body.result?.message_id;
}
async function main() {
  const cfg = loadConfig();
  if (process.argv.includes('--probe')) { console.log(JSON.stringify(await collect(cfg))); return; }
  fs.mkdirSync(cfg.state_dir, { recursive: true, mode: 0o750 });
  fs.mkdirSync(cfg.log_dir, { recursive: true, mode: 0o750 });
  if (process.argv.includes('--simulate')) {
    const event = { at: now(), type: 'alert', simulated: true, token_id: cfg.token_id, reasons: ['state_changed', 'near_boundary'], previous_status: 'inside', status: 'near_lower', tick: -190, tick_lower: -200, tick_upper: -100, webhook_sent: false, note: 'Synthetic alert through local alert sink only; no chain state or production state changed' };
    append(path.join(cfg.log_dir, 'simulation.jsonl'), event);
    console.log(JSON.stringify(event)); return;
  }
  if (process.argv.includes('--notify-status')) {
    const snap = await collect(cfg);
    const ev = { ...snap, at: now(), reasons: ['status_report'], type: 'alert', simulated: false };
    const mid = await sendTelegram(cfg, ev);
    console.log(JSON.stringify({ ok: true, message_id: mid })); return;
  }
  if (process.argv.includes('--notify-test')) {
    const probe = { at: now(), reasons: ['test'], status: 'inside', tick: 0, note: 'channel test' };
    const mid = await sendTelegram(cfg, probe);
    let webhookStatus = null;
    if (cfg.webhook_url) {
      const r = await fetch(cfg.webhook_url, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(probe), signal: AbortSignal.timeout(5000), redirect: 'error' });
      webhookStatus = r.status; await r.body?.cancel();
    }
    console.log(JSON.stringify({ ok: true, message_id: mid, webhook_status: webhookStatus })); return;
  }
  const stateFile = path.join(cfg.state_dir, 'state.json');
  let state = fs.existsSync(stateFile) ? JSON.parse(fs.readFileSync(stateFile, 'utf8')) : {};
  if (!state.trial_started_at) {
    state = { ...state, trial_started_at: now(), trial_ends_at: new Date(Date.now() + cfg.trial_hours * 3600000).toISOString(), last_success_at: null, consecutive_failures: 0, failure_announced: false, total_rounds: 0, successful_rounds: 0, failed_rounds: 0, alert_count: 0, outbox: [] };
    save(stateFile, state);
  }
  state.outbox ||= [];
  const audit = x => append(path.join(cfg.log_dir, `samples-${dayShanghai()}.jsonl`), { at: now(), ...x });
  function alert(event) {
    const e = { at: now(), type: 'alert', simulated: false, token_id: cfg.token_id, ...event };
    append(path.join(cfg.log_dir, 'alerts.jsonl'), e);
    console.log(JSON.stringify(e));
    state.alert_count++;
    if (cfg.webhook_url || (cfg.telegram_bot_token && cfg.telegram_chat_id)) state.outbox.push({ event: e, attempts: 0, next_at: Date.now() });
  }
  async function deliver() {
    if (!cfg.webhook_url && !(cfg.telegram_bot_token && cfg.telegram_chat_id)) return;
    const pending = [];
    for (const item of state.outbox) {
      if (Date.now() < item.next_at) { pending.push(item); continue; }
      let failure = null;
      if (cfg.telegram_bot_token && cfg.telegram_chat_id && !item.telegram_sent) {
        try {
          const messageId = await sendTelegram(cfg, item.event);
          item.telegram_sent = true;
          audit({ type: 'telegram_delivered', event_at: item.event.at, message_id: messageId, attempts: item.attempts + 1 });
        } catch (error) { failure = error; }
      }
      if (cfg.webhook_url && !item.webhook_sent) {
        try {
          const r = await fetch(cfg.webhook_url, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(item.event), signal: AbortSignal.timeout(5000), redirect: 'error' });
          invariant(r.ok, `Webhook HTTP ${r.status}`);
          await r.body?.cancel();
          item.webhook_sent = true;
          audit({ type: 'webhook_delivered', event_at: item.event.at, attempts: item.attempts + 1 });
        } catch (error) { failure = error; }
      }
      if (failure) {
        item.attempts++;
        item.next_at = Date.now() + Math.min(3600000, 60000 * 2 ** Math.min(item.attempts - 1, 6));
        pending.push(item);
        audit({ type: 'delivery_error', event_at: item.event.at, attempts: item.attempts, error: String(failure.message) });
      }
    }
    state.outbox = pending;
  }
  let stopping = false, wake = null;
  for (const sig of ['SIGTERM', 'SIGINT']) process.on(sig, () => { stopping = true; wake?.(); });
  while (!stopping && Date.now() < Date.parse(state.trial_ends_at)) {
    const started = Date.now();
    state.total_rounds++;
    try {
      const remaining = Date.parse(state.trial_ends_at) - Date.now();
      if (remaining <= 0) break;
      const sample = await collect({ ...cfg, round_timeout_ms: Math.min(cfg.round_timeout_ms, remaining) });
      if (Date.now() >= Date.parse(state.trial_ends_at)) break;
      const result = transition(state, sample, cfg);
      state = result.state;
      state.successful_rounds++;
      audit({ type: 'sample', ...sample, last_success_at: state.last_success_at });
      if (result.reasons.length) alert({ reasons: result.reasons, previous_status: result.previous_status, ...sample, price_baseline_sqrt: result.price_baseline_sqrt });
    } catch (error) {
      if (Date.now() >= Date.parse(state.trial_ends_at)) break;
      const result = failed(state, String(error.message), cfg);
      state = result.state;
      state.failed_rounds++;
      audit({ type: 'poll_failed', consecutive_failures: state.consecutive_failures, error: state.last_error, last_success_at: state.last_success_at });
      if (result.notify) alert({ reasons: ['consecutive_3_failures'], consecutive_failures: state.consecutive_failures, error: state.last_error, last_success_at: state.last_success_at });
    }
    save(stateFile, state);
    await deliver();
    save(stateFile, state);
    const delay = Math.max(0, Math.min(cfg.interval_ms - (Date.now() - started), Date.parse(state.trial_ends_at) - Date.now()));
    if (!stopping && delay > 0) await new Promise(resolve => { const timer = setTimeout(() => { wake = null; resolve(); }, delay); wake = () => { clearTimeout(timer); wake = null; resolve(); }; });
  }
  if (!stopping) {
    state.trial_completed_at = now();
    audit({ type: 'trial_completed', trial_started_at: state.trial_started_at, trial_ends_at: state.trial_ends_at, successful_rounds: state.successful_rounds, failed_rounds: state.failed_rounds, alert_count: state.alert_count, pending_webhooks: state.outbox.length });
    save(stateFile, state);
  }
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch(error => { console.error(JSON.stringify({ at: now(), type: 'fatal', error: String(error.stack) })); process.exitCode = 1; });
}
