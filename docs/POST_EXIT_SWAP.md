# 撤池后卖币（Post-Exit Swap）

## 现状

- `policy-executor` 自动 soft/hard stop: **只撤池 + collect**
- `lp close`: **只 remove**
- `lp exit`: **撤池 + 3 批 swap**,但手动

## 新增

### Planner

`policy/post_exit_swap.py`

输入:

```json
{
  "token0": "0x...",
  "token1": "0x...",
  "amount0": 1000000000000000000,
  "amount1": 0,
  "quote_token": "0x55d...",
  "quote_symbol": "USDT",
  "paths": {"0xToken": ["0xToken", "0xUSDT"]},
  "min_outs": {"0xToken": 990000},
  "slippage_bps": 100
}
```

输出:

- `swaps`
- `refused`

规则:

- 只卖非计价币到 USDT/USDC/USDG
- 必须有 path + min_out
- 缺任一 → refuse
- 不碰 honeypot/不能卖
- 默认 dry-run

### 自动 hook

`policy-executor` 在撤池成功后:

1. 读撤池前后钱包余额差
2. 调 planner
3. 配置 `enabled + execute` 时调用 `onchainos swap execute`
4. 结果写 actions.details + Telegram

## 配置

复制:

```bash
cp policy/post-exit-swap.example.json /etc/lp-policy/post-exit-swap.json
```

默认:

- `enabled: false`
- `execute: false`

要自动卖,必须同时:

```json
{"enabled": true, "execute": true}
```

并且提供:

- `quote_token`
- `quote_symbol`
- `paths`
- `min_outs`

缺 path/min_out 不会盲卖,只告警。

## 安全

- 只对配置的 quote token
- 只对非计价币
- 有滑点上限
- 失败不阻塞撤池
- 不卖计价币
- 不卖未知 token

## 限制

- `lp close` 手动路径还没接
- `min_outs` 目前是配置值,不是实时 quote
- 实盘前先用 dry-run 检查 plan
