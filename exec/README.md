# lpexec — 受限 LP 执行包装层（v1）

在 `baw`（Binance Agentic Wallet CLI）之上加三道闸：参数校验、两段式确认、执行前检查钱包限额。

## 命令

```bash
# 1) 预览（不广播）
node lpexec.mjs preview add --nft 2846725 --investment <investmentId> --amount 0.05 --slippage-bps 50
node lpexec.mjs preview remove --nft 2846725 --investment <investmentId> --ratio 0.5
node lpexec.mjs preview claim --nft 2846725 --investment <investmentId>

# 2) 执行（必须带 intent 文件 + hash 前 8 位）
node lpexec.mjs execute --intent /var/log/lp-exec/intents/<hash>.json --confirm <hash8>
# 若返回 CONFIRMING，在 Binance App 确认后：
node lpexec.mjs execute --intent ... --confirm ... --approve
```

## 硬限制（v1）

- 单笔 `amount` ≤ **1 USDT**（测试期）
- 滑点 ≤ **50 bps**（0.5%）
- 区间 ≤ **±30%**
- 只允许 BSC（56）、代币 USDT/BTW/BNB
- **钱包日限额 > 1000 时拒绝执行**（先在 Binance App 调低）
- intent 10 分钟过期；hash 不匹配拒绝；`--force` 只在 `--approve` 时出现

## 目录

- `/var/log/lp-exec/intents/`：预览生成的 intent（含参数、预览、hash、过期时间）
- `/var/log/lp-exec/receipts/`：每次执行的请求与回执

## 为什么需要它

直接 `baw defi lp-add` 没有参数上限、没有二次确认、不会检查钱包限额。`lpexec` 把这三件事变成硬约束，避免“手滑 / 提示词被绕 / 限额太大”。
