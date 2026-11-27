# LP 全流程真实测试 Runbook

## 目标

真实跑通:

```
加池 → 自动止损撤池 → 余额差 → 自动卖 USDT → 回执
```

## 已实测结果

- 测试 NFT `7717256`
- 池 BNCB-USDT Pancake V3
- 开仓 0.5 USDT
- 撤池 tx `0xc56c0cb9...`
- 自动卖 tx `0x791e0602...`
- 到账 0.238014 USDT
- 原 LP `7702839` 未动

## 步骤

### 1. 生成 deposit calldata

```bash
onchainos defi deposit \
  --investment-id 2385624136 \
  --address 0x30b2...c866 \
  --chain bsc \
  --user-input '[{"tokenAddress":"0x55d3...","chainIndex":"56","coinAmount":"500000000000000000","tokenPrecision":"18"}]' \
  --tick-lower 15950 --tick-upper 17950 --slippage 0.01
```

### 2. 精确 approve

只批准确额度,不要用返回里的无限 approve。

### 3. 发送 deposit calldata

```bash
onchainos wallet contract-call --chain bsc --to 0x9025... --input-data <serializedData>
```

### 4. 查新 NFT

```bash
onchainos defi position-detail --address 0x30b2...c866 --chain bsc --platform-id 279
```

### 5. 写入测试 ledger

```sql
INSERT INTO positions VALUES('test:NFT', NFT, 'open');
INSERT INTO policy_state VALUES('test:NFT','hard_stop','2026-01-01...');
```

### 6. 跑 policy-executor

```bash
LP_LEDGER_DB=/tmp/lp-test-ledger.db \
LP_EXECUTOR_PLAN=/tmp/lp-test-plan.json \
LP_POST_EXIT_SWAP=/tmp/lp-test-post-exit.json \
python3 policy/policy-executor.py --auto
```

### 7. 验证

- 测试 NFT liquidity=0
- USDT 增加
- actions.details 有 `post_exit_swap`
- 原 LP 未动

## 生产配置

已放入:

- `server/etc/configs/_etc_lp-policy_post-exit-swap.json`
- `server/etc/configs/_etc_lp-monitor_7702839.json` 加 `strategy: B_no_swap`

## 注意

- 测试 NFT 已从 `BINDINGS` 移除
- 真实测试只花约 $0.075 gas
- 不要把 140U NVDAx 和这个 BSC 钱包混在一起
