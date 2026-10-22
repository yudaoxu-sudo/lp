# lpexec — 受限 LP 执行层（v2）

在 `baw`（Binance Agentic Wallet CLI）上包一层：参数校验、两段式确认、执行前限额检查、回执落盘。

## 命令

```bash
# 查看仓位 + 余额
node lpexec.mjs status

# 预览：给已有 NFT 加钱（top-up）
node lpexec.mjs preview add --nft 2846725 --investment <investmentId> --amount 0.05 --slippage-bps 50

# 预览：新开仓（不带 --nft，必须给 --price-range）
node lpexec.mjs preview add --investment <investmentId> --amount 0.05 --price-range 10 --slippage-bps 50

# 预览：撤池 / 领手续费
node lpexec.mjs preview remove --nft 2846725 --investment <investmentId> --ratio 0.5
node lpexec.mjs preview claim --nft 2846725 --investment <investmentId>

# 越界重开计划：预览全撤 + 预期回收 + 下一条加池命令（不执行）
node lpexec.mjs plan-rebalance --nft 2846725 --investment <investmentId> --price-range 10

# 执行（intent 文件 + hash 前 8 位）
node lpexec.mjs execute --intent /var/log/lp-exec/intents/<hash>.json --confirm <hash8>

# 余额很小、日限额没调低时，显式放行
node lpexec.mjs execute --intent ... --confirm ... --accept-limit

# 若返回 CONFIRMING（需要在 Binance App 确认），确认后：
node lpexec.mjs execute --intent ... --confirm ... --approve
```

## 硬限制

- 单笔 `amount` ≤ **1 USDT**（测试期）
- 滑点按分类：稳定币 **0.1%**、主流 **0.3%**、meme **0.5%**、上限 **1%**；`--emergency` 仅 remove 可用，**3%**
- `preview` 返回 `preview_id`，**30 秒 TTL**；`execute --preview-id` 会强校验
- `execute` 用 `/var/lock/lp-<wallet>.lock` 串行化，避免 nonce 冲突
- 区间 ≤ **±30%**
- 只允许 BSC（56）、代币 USDT/BTW/BNB
- 钱包日限额 > 1000 时默认拒绝；`--accept-limit` 可显式放行（仅建议余额很小时用）
- intent 10 分钟过期；hash 不匹配拒绝；`--force` 只在 `--approve` 时出现

## 目录

- `/var/log/lp-exec/intents/`：预览生成的 intent（参数、预览、hash、过期时间）
- `/var/log/lp-exec/receipts/`：每次执行的请求与回执

## 已验真实交易

2026-10-19 00:31 CST，0.05 USDT top-up 到 NFT 2846725：

- txHash：`0xf274768630521f6300c2315bee87f7d654c5f550ac0d6ac2d9350f7ad02eab60`
- 状态：成功（`0x1`）
- 仓位总值：$9.7033 → $9.7773

## 与 Cue 的确认流程

1. Cue 出 `preview`，把 intent hash 前 8 位发用户；
2. 用户回“确认 xxxx”；
3. 执行方跑 `execute --intent ... --confirm xxxx`；
4. 回读 `status` + 链上回执，贴给用户。

Cue 只负责 preview 和判断；`execute` 必须有人类确认。
