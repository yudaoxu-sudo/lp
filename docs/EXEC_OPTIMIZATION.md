# 执行层优化

## 1. 本地 CLMM 报价

`exec/clmm_quote.py`

单池 exact-in 报价：

```python
from exec.clmm_quote import quote_exact_in, min_out_from_quote
r = quote_exact_in(L, sqrtP, sqrtLower, sqrtUpper, amount_in, zero_for_one, fee_bps)
```

只处理价格在区间内的单池；越界/跨区间返回 `refused`，交给外部路由。

用途：

- 估 min_out
- 估滑点
- 减少 100 次 RPC 询价
- 只做只读计算，不签名

限制：

- 不处理多池路由
- 不处理区间外主动流动性
- 不替代真实 quote

## 2. 授权缓存

`exec/approval_cache.py`

```python
from exec.approval_cache import get, put, load, save
allowance, fresh = get(cache, chain, owner, token, spender, ttl=300)
```

- 带 TTL
- 大小写不敏感
- JSON 原子写
- 过期才重新查

用途：

- 避免每次撤池/卖币都查本地+RPC 授权
- 只缓存 allowance，不缓存私钥/签名

## 3. 撤池卖币用报价算 min_out

`policy/post_exit_swap.py` 支持：

```json
{
  "quote_outs": {"0xToken": 1000},
  "slippage_bps": 100
}
```

有 quote 时自动：

```
min_out = quote_out * (1 - slippage)
```

不需要再手填 `min_outs`。

## 4. 还差

- 把本地报价接进 `onchainos swap quote` 的 fallback
- 多池路由
- 授权缓存接进 executor
- 实盘 dry-run

## 5. Swap quote router

`exec/swap_router.py`

```python
from exec.swap_router import quote
r = quote("bsc", token_in, token_out, amount, slippage_bps=100)
```

优先级：

1. 本地 CLMM（价格在区间内）
2. `onchainos swap quote` 外部兜底

返回：

- `amount_out`
- `min_out`
- `path`
- `price_impact_pct`
- `from_honeypot` / `to_honeypot`
- `from_tax` / `to_tax`

## 6. 自动卖币现在会自动找 path/min_out

`policy-executor` 在 `enabled=true` 时：

```
撤池余额差
→ quote_fn（本地优先 + 外部兜底）
→ 自动得到 path + min_out
→ 通过安全检查才 swap
```

安全检查：

- honeypot → 拒绝
- tax > `max_tax_pct` → 拒绝
- quote 失败 → 拒绝
- min_out 缺失 → 拒绝

配置里 `paths` / `min_outs` 现在是可选的；有 quote 就能自动算。

## 7. 授权缓存

`exec/approval_cache.py` 已就绪；executor 目前仍由 `onchainos swap execute` 自己处理授权，缓存接入是下一步。

## 8. 多池报价

`exec/swap_router.quote(..., pool_states=[...])`

- 对多个本地池逐一算 exact-in
- 取最优 output
- 都不行再走外部 `onchainos swap quote`
- 返回 `source=local_clmm_multi` 和 `pool`

## 9. quote token 配置

`policy/quote-tokens.json`

```json
{
  "bsc": {"symbol": "USDT", "token": "0x55d..."},
  "base": {"symbol": "USDC", "token": "0x833..."},
  "xlayer": {"symbol": "USDG", "token": "0x4ae46a..."}
}
```

X Layer USDG 已核实:`0x4ae46a509f6b1d9056937ba4500cb143933d2dc8`(symbol=USDG, decimals=6)。

## 10. 指标

`exec/exec_metrics.py`

记录:

- swaps 数
- 成功/失败
- 平均 price impact
- 每笔 slippage_bps
- refused 数
