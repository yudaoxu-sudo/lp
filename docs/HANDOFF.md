# LP Ops Handoff（新对话先读这个）

## 仓库 / 服务器
- 仓库：`/Users/xuyufan/lp-repo`
- 服务器：`ssh -b 192.168.2.110 -i ~/.ssh/huawei_lp root@159.138.146.37`
- 部署目录：`/opt/lp-analyze`、`/opt/lp-watch`、`/opt/lp-ledger`、`/opt/lp-policy`、`/opt/lp-exec`、`/opt/lp-bot`
- systemd：`lp-monitor@2846725`、`lp-bot`、`lp-ledger.timer`、`lp-value.timer`、`lp-policy.timer`、`lp-watch.timer`、`lp-scan.timer`、`lp-healthcheck.timer`

## 已部署合约
- ExitHelper（BSC 主网）：`0xcE819afA4bD15E6c9d23A817e91805e00C6fb3A4`
  - owner：`0x30b2dbc73811079d0d3e0dd1f2b2fffd1a15c866`（OKX Agentic Wallet，热钱包）
  - manager：`0x46A15B0b27311cedF172AB29E4f4766fbE7F4364`
  - router：`0x10ED43C718714eb63d5aA57B78B54704E256024E`
  - 已实盘 CAKE/USDT exit 成功；41 个 Foundry 测试通过
- 部署记录：`contracts/exit-helper/deployments/bsc-mainnet.json`

## 钱包
- OKX Agentic：`0x30b2…c866`（ExitHelper owner；USDT/BNB 少量）
- Binance Agentic 旧号：`0x9d6c33117Bb7B9E6B6e15ebdE769912680C66A5F`
  - BTW/USDT LP NFT `2846725`，入场 $9.60，硬止损 $7.87
- Binance Agentic 新号：`0x605dacF1202CE659aCF8bcafc5189c1f203e2a0c`
  - PTAH 4 个已卖完；SHIT 已卖；当前无仓位
- 登录：`baw auth signin --json` 生成 QR；`baw auth verify --qrCodeId ...`

## 当前状态（2026-10-23）
- BTW/USDT：inside，约 $8.8，-8%，继续持有；硬止损 $7.87
- 旧号 session 需重新扫码恢复（BTW 估值/撤池依赖登录）
- ExitHelper owner 仍是热钱包，待迁 Safe 2/3
- Telegram bot：`/status`、`/report`、`/exit`、`/confirm`

## 待办
1. 旧号扫回，恢复 BTW 估值
2. ExitHelper owner → Safe 2/3
3. Bot 预设：`/close cake`、`/close btw`（自动带 token/path）
4. v4-only 新币：用币安 App 内置 AI/Swap，不走 `baw`/OKX 聚合器

## 常用命令
```bash
lp status
lp analyze <TOKEN> --usd <金额>
lp precheck <TOKEN> --usd <金额>
lp exit --nft <id> --liquidity <raw> --token-in <addr> --token-out <addr> --path <a,b,c> --confirm <id>
```

## 用户规则（不要违背）
- 仓位上限由用户决定，不要设置仓位上限
- 止损必须有；软止损 -10%，硬止损 -18%
- meme/山寨不因 top10 持仓高而阻止；只硬拦：蜜罐、税>10%、owner 活跃、黑名单、TVL=0、卖不出
- 授权只开必要额度，用完立即 revoke

## 当前状态（2026-10-23 11:15）
- 旧号已重新登录：`0x9d6c…A5F`
- BTW/USDT：inside，$9.31，-3.1%，硬止损 $7.87，继续持有
- 新号 `0x605d…e2a0c` 已登出；PTAH/SHIT 已结束
- 币安 App 内置 AI/Swap 可处理 v4-only 代币；`baw`/OKX 聚合器不支持
- 本对话已归档；新任务请新开 session，先读本文件
