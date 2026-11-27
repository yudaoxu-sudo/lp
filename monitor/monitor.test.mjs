import test from 'node:test';
import assert from 'node:assert/strict';
import { Interface } from 'ethers';
import { classify, priceMoved, decodeSlot, vote, transition, failed, collect, DEFAULT_CONFIG, MANAGER, FACTORY } from './monitor.mjs';
const slotABI = new Interface(['function slot0() view returns(uint160,int24,uint16,uint16,uint16,uint8,bool)']);
const managerABI = new Interface(['function ownerOf(uint256) view returns(address)', 'function factory() view returns(address)', 'function positions(uint256) view returns(uint96,address,address,address,uint24,int24,int24,uint128,uint256,uint256,uint128,uint128)']);
const factoryABI = new Interface(['function getPool(address,address,uint24) view returns(address)']);
const tokenABI = new Interface(['function decimals() view returns(uint8)']);
const sample = { observed_at: '2026-10-18T09:00:00.000Z', status: 'inside', sqrt_price_x96: '100', owner: '0x1', pool: '0x2', tick_lower: -200, tick_upper: -100, liquidity: '1', token0: 'a', token1: 'b' };

test('int24 correctly decodes -1, -887272, 0, 887272', () => {
  for (const tick of [-1, -887272, 0, 887272]) {
    const raw = slotABI.encodeFunctionResult('slot0', [100, tick, 0, 0, 0, 0, true]);
    assert.equal(decodeSlot(raw).tick, tick);
  }
});
test('five states, exact 10% boundary, [lower, upper) interval', () => {
  for (const [tick, expected] of [[-201, 'below'], [-200, 'near_lower'], [-190, 'near_lower'], [-189, 'inside'], [-150, 'inside'], [-111, 'inside'], [-110, 'near_upper'], [-101, 'near_upper'], [-100, 'above']]) assert.equal(classify(tick, -200, -100), expected);
});
test('invalid tick/range rejected', () => {
  assert.throws(() => classify(900000, -100, 100));
  assert.throws(() => classify(0, 100, -100));
});
test('price >=5% uses integer-square comparison both directions', () => {
  assert.equal(priceMoved('102', '100'), false);
  assert.equal(priceMoved('103', '100'), true);
  assert.equal(priceMoved('98', '100'), false);
  assert.equal(priceMoved('97', '100'), true);
  assert.equal(priceMoved('11', '10', 21), true); // exactly +21%
  assert.equal(priceMoved('9', '10', 19), true); // exactly -19%
});
test('quiet samples do not notify and cumulative price baseline is retained', () => {
  const initial = transition({}, sample);
  assert.deepEqual(initial.reasons, ['initial_state']);
  const a = transition(initial.state, { ...sample, sqrt_price_x96: '102' });
  assert.deepEqual(a.reasons, []);
  const b = transition(a.state, { ...sample, sqrt_price_x96: '103' });
  assert.deepEqual(b.reasons, ['price_move_ge_5pct']);
  assert.equal(b.state.price_baseline_sqrt, '103');
});
test('enter near/outside emits once each, unchanged state is quiet', () => {
  const initial = transition({}, sample).state;
  const near = transition(initial, { ...sample, status: 'near_lower' });
  assert.deepEqual(near.reasons, ['state_changed', 'near_boundary']);
  assert.deepEqual(transition(near.state, { ...sample, status: 'near_lower' }).reasons, []);
  const below = transition(near.state, { ...sample, status: 'below' });
  assert.deepEqual(below.reasons, ['state_changed', 'out_of_range']);
});
test('third failure only; last_success unchanged; recovery only once', () => {
  let state = transition({}, sample).state;
  const success = state.last_success_at;
  for (let i = 1; i <= 5; i++) {
    const result = failed(state, 'injected failure');
    assert.equal(result.notify, i === 3);
    assert.equal(result.state.last_success_at, success);
    state = result.state;
  }
  const recovered = transition(state, { ...sample, observed_at: '2026-10-18T09:06:00.000Z' });
  assert.deepEqual(recovered.reasons, ['recovered']);
  assert.equal(recovered.state.consecutive_failures, 0);
  assert.deepEqual(transition(recovered.state, sample).reasons, []);
});
test('quorum requires two exact snapshots; failures never vote', () => {
  assert.equal(vote([{ ok: true, fingerprint: ['a'] }, { ok: false, fingerprint: ['a'] }, { ok: true, fingerprint: ['b'] }]), null);
  assert.equal(vote([{ ok: true, fingerprint: ['a'] }, { ok: true, fingerprint: ['a'] }, { ok: true, fingerprint: ['b'] }]).length, 2);
});

const A = '0x1111111111111111111111111111111111111111';
const B = '0x2222222222222222222222222222222222222222';
const P = '0x3333333333333333333333333333333333333333';
const mockConfig = { ...DEFAULT_CONFIG, rpc_urls: ['https://a.test', 'https://b.test', 'https://c.test'] };
async function withRPC(mode, operation) {
  const original = global.fetch;
  const calls = [];
  global.fetch = async (url, options) => {
    const request = JSON.parse(options.body); calls.push({ url, ...request });
    const { method, params } = request;
    if (mode === 'timeout' && url.endsWith('c.test')) throw new Error('injected timeout');
    let result;
    if (method === 'eth_chainId') result = mode === 'wrong-chain' && !url.endsWith('a.test') ? '0x1' : '0x38';
    else if (method === 'eth_blockNumber') result = url.endsWith('a.test') ? '0x3e9' : '0x3e8';
    else if (method === 'eth_getBlockByNumber') result = {
      number: params[0], hash: '0x' + ((mode === 'fork' && url.endsWith('c.test')) || (mode === 'all-fork' && !url.endsWith('a.test')) ? (url.endsWith('b.test') ? 'b' : 'c') : 'a').repeat(64),
      timestamp: '0x' + Math.floor(Date.now() / 1000 - (mode === 'stale' ? 200 : 2)).toString(16)
    };
    else if (method === 'eth_call') {
      const [tx] = params;
      if (tx.to.toLowerCase() === MANAGER) {
        const parsed = managerABI.parseTransaction({ data: tx.data });
        const outputs = parsed.name === 'ownerOf' ? [A] : parsed.name === 'factory' ? [FACTORY] : [0, A, A, B, 500, -200, -100, 123, 0, 0, 0, 0];
        result = managerABI.encodeFunctionResult(parsed.name, outputs);
      } else if (tx.to.toLowerCase() === FACTORY) result = factoryABI.encodeFunctionResult('getPool', [P]);
      else if (tx.to.toLowerCase() === P) result = slotABI.encodeFunctionResult('slot0', [2n ** 96n, -150, 0, 0, 0, 0, true]);
      else result = tokenABI.encodeFunctionResult('decimals', [18]);
    } else throw new Error('unexpected non-read-only method: ' + method);
    return { ok: true, json: async () => ({ jsonrpc: '2.0', id: request.id, result }) };
  };
  try { return await operation(calls); } finally { global.fetch = original; }
}
test('RPC collection pins all eth_call to same confirmed block; three agree', async () => {
  await withRPC('normal', async calls => {
    const value = await collect(mockConfig);
    assert.equal(value.quorum_count, 3);
    assert.equal(value.tick_lower, -200);
    assert.equal(value.tick_upper, -100);
    assert.equal(value.tick, -150);
    assert.equal(value.block_number, 997);
    assert.equal(value.status, 'inside');
    assert(calls.filter(c => c.method === 'eth_call').every(c => c.params[1] === '0x3e5'));
    assert(calls.every(c => ['eth_chainId', 'eth_blockNumber', 'eth_getBlockByNumber', 'eth_call'].includes(c.method)));
  });
});
test('one forked source excluded, other two form quorum', async () => {
  await withRPC('fork', async () => assert.equal((await collect(mockConfig)).quorum_count, 2));
});
test('one timed-out source excluded, other two form quorum', async () => {
  await withRPC('timeout', async () => assert.equal((await collect(mockConfig)).quorum_count, 2));
});
test('two wrong-chain sources reject round', async () => {
  await withRPC('wrong-chain', async () => assert.rejects(collect(mockConfig), /Fewer than 2/));
});
test('three forked block hashes reject round', async () => {
  await withRPC('all-fork', async () => assert.rejects(collect(mockConfig), /No 2-of-3/));
});
test('stale data does not produce last_success update', async () => {
  await withRPC('stale', async () => assert.rejects(collect(mockConfig), /No 2-of-3/));
});

test('playbook strategy adds exit/hold reasons on status change', () => {
  const base = { ...sample, status: 'inside' };
  let state = transition({}, base, { ...mockConfig, strategy: 'B_no_swap' }).state;
  const below = transition(state, { ...base, status: 'below' }, { ...mockConfig, strategy: 'B_no_swap' });
  assert(below.reasons.includes('playbook_exit_below'));
  state = transition(state, { ...base, status: 'inside' }, { ...mockConfig, strategy: 'B_no_swap' }).state;
  const above = transition(state, { ...base, status: 'above' }, { ...mockConfig, strategy: 'B_no_swap' });
  assert(above.reasons.includes('playbook_out_above_hold_quote'));
  assert(!above.reasons.includes('playbook_exit_below'));
});
