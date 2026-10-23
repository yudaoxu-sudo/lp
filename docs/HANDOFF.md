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

## 当前状态（2026-10-23 13:05）

### BTW 不能用 ExitHelper（已核实）
- NFT `2846725` 在 **Uniswap V3** NPM `0x7b8A01B39D58278b5DE7e48c8449c9f4F5170613` 上，owner 是旧号 `0x9d6c…A5F`
- ExitHelper `0xcE81…b3A4` 的 `positionManager` 是 **Pancake V3** `0x46A15…f4364`，owner 是 `0x30b2…c866`；两边都不是同一个合约/钱包
- `eth_call` 模拟已确认 revert `NotPositionOwner`（Pancake 上同 tokenId 属于 `0x32C5…2266` 的另一个仓位，liquidity=0）
- 结论：`/exit`、`lp exit` 对 BTW 一律不可用，不要重试

### BTW 正确撤池路径
- 由 owner `0x9d6c…A5F` 直接操作 Uniswap V3 NPM：
  1. `approve(NPM, 2846725)`（当前无授权）
  2. `decreaseLiquidity(tokenId=2846725, liquidity=13460401189806360504, amountMin, deadline)`
  3. `collect(...)` 把 BTW/USDT 收到自己地址
  4. 可选 `burn(2846725)`
- swap 走 Uniswap V3 SwapRouter；Pancake V2 的 BTW/USDT 池只有 ~$0.06 深度，不能用

### Bot 护栏（2026-10-23）
- `bot/lp_bot.py` 去掉写死的 Pancake `MGR`，改为按 NFT 自动识别 Uniswap/Pancake，可用 `--manager` 强制
- `/exit` 前 preflight：owner 必须等于 ExitHelper.owner、全额 liquidity、token0/token1 与 path 首尾匹配、V2 交易对/储备/报价、三批 minOut 不能全 0（不传则按报价自动算）
- preflight 不通过直接拒绝，不写 pending、不调 `lp exit`；`/confirm` 会再跑一次 preflight
- 测试：`python3 -m pytest tests/test_bot.py -q`

### 待办更新
- ExitHelper 若还要支持 BTW，需要 **Uniswap 版**（positionManager 指向 `0x7b8A…`，owner 为 `0x9d6c…` 或 Safe），走新部署流程
- 原“Bot 预设 /close btw”对 BTW 无意义；/close cake 仍可用 ExitHelper

## 运维变更（2026-10-23 13:05）

### 已部署
- bot：`/opt/lp-bot/lp_bot.py` 已更新（md5 `1c95ee03c940d4edb6aef829fd063534`），`lp-bot` 13:02 重启后 active
- 实测 BTW `/exit 2846725 …` 被 preflight 拒绝，未调用 `lp exit`、未写 pending
- healthcheck：`/opt/lp-scripts/healthcheck.sh` 已更新（自愈版）

### healthcheck 自愈
- 没有活跃的 `lp-monitor@` 实例 → `systemctl start lp-monitor@2846725`
- `lp-value.timer` / `lp-scan.timer` 停了 → `systemctl start`
- **维护模式**：`touch /etc/lp-maintenance` 后只告警、不自动拉起；维护结束记得 `rm`
- 测试开关：`LP_HEALTHCHECK_DRY_RUN=1`（只打印动作）、`LP_HEALTHCHECK_NO_SEND=1`（不发电报）
- 已实测：停掉 monitor 后脚本自动拉起；维护模式下不会拉起

### 部署备份
- `/opt/lp-bot/lp_bot.py.bak-20261023-130203`
- `/opt/lp-scripts/healthcheck.sh.bak-20261023-130238`

### 监控自愈已完成（原 P2）
- 10:43–11:10 那种“停了没人拉”的空窗，现在最多 5 分钟会被 healthcheck 自动拉起

## 新仓位（2026-10-23 15:44）
- BNCB/WBNB，Pancake V3 0.25%，NFT `7702839`
- owner：OKX 钱包 `0x30b2…c866`
- 区间：`-51700 → -46450`，entry ~$9.86，当前 inside
- 建仓：约 0.8797 BNCB + 0.006701 WBNB
- 监控：`lp-monitor@7702839`，已 enable；monitor 已支持按 config 指定 manager/factory
- 账本：`bsc:7702839` 初始快照已写入；value 定时更新待补
- 软止损 -10% ≈ $8.87，硬止损 -18% ≈ $8.09

## 加池执行层（2026-10-23 16:00）
- `lp add-preview`：Pancake/Uniswap V3，只读，算数量+calldata+eth_call
- `lp add --preview <json> --signer okx|binance --confirm <hash8>`：授权+mint
- `lp-value-onchain.timer`：每 60 秒更新非币安钱包仓位 value.json + ledger 快照
- 已实测：BNCB/WBNB NFT 7702839，$10，monitor active

## 2026-10-23 16:05 状态
- BTW/USDT：$8.52，-11.3%，已跌破软止损 -10%；硬止损 $7.87，继续持有
- BNCB/WBNB：$9.86，+0.0%，inside；policy 已识别 `bsc:7702839`
- lp-policy / lp-value-onchain / lp-monitor@7702839 均 active

## 2026-10-23 16:16 BTW 软止损已执行（50%）
- decreaseLiquidity tx：`0x3c15ad5f…c9bd2e`
- collect tx：`0xb475f75e…defe1e`
- 剩余 liquidity：`6730200594903180252`（原来的一半）
- 收到：`1.7005766815003976 BTW` + `1.5942890476993587 USDT`
- 剩余仓位 entry basis 调整为 `$4.80`；硬止损仍按剩余仓位 -18%
- 动作已写入 ledger actions：`soft_stop` / `deleverage`

## 2026-10-23 16:20 估值口径修复
- BTW 改为 `value_source=onchain`：只算 LP NFT，不再用 Binance `deFiTotalValue`
- `lp-value.timer` 已停用；统一由 `lp-value-onchain.timer` 每 60 秒更新
- BTW 剩余仓位：$4.12，-14.2%；BNCB：$9.89，+0.3%
- policy 状态：BTW soft_stop，BNCB in_range

## 自动执行器（2026-10-23 16:35）
- `policy/policy-executor.py`：读 `policy_state` 表，soft_stop 撤 50%，hard_stop 全撤
- 通过 multicall 原子执行 decreaseLiquidity + collect，不 swap、不 burn
- BTW 走 `baw`，BNCB 走 `onchainos`；一 state 一 episode 只执行一次
- systemd：`lp-policy-executor.timer` 每 5 分钟 `--auto`
- 当前：BTW 已有 16:16 执行记录，自动器会跳过；BNCB in_range
- 测试：`tests/test_policy_executor.py` 4/4

## 2026-10-23 16:40 BTW 全撤
- decrease tx：`0xa1f4d327…0d9b`
- collect tx：`0x2065a33d…a792`
- 收到约 1.6245 BTW + 1.439 USDT
- 随后 4.14 BTW → USDT，约 6.77 USDT
- 最终：BTW 0，USDT 约 30.79
- ledger：`bsc:2846725` status=closed，closed.json 已记录
- `lp-monitor@2846725` 已停止/禁用；config 标记 closed
- 只剩余 BNCB/WBNB 仓位

## Bot 加池流程（2026-10-23 17:05）
- `/add <pool> <amount> <lower> <upper> [wallet]`：跑 add-preview，返回计划 hash
- `/addconfirm <hash8>`：调用 lp add 执行；60 分钟有效
- 签名钱包按地址识别：OKX `0x30b2…` / 旧币安 `0x9d6c…`
- 已 dry-run 验证：BNCB/WBNB 0.02，hash `fbc2505e`（未执行，已清理 pending）

## 2026-10-23 17:20 误报告警修复
- 外部看门狗仍检查已关闭的 `lp-monitor@2846725`，把“监控未运行”误报成“服务器不可达”
- healthcheck 也写死 2846725 的 state，导致“仓位监控无成功快照”
- 已改为：动态选择 active/enabled 的 `lp-monitor@*`，state 路径随之变化
- `lp-value.timer` 检查改为 `lp-value-onchain.timer`
- 本地 watchdog 改为检查任意 active `lp-monitor@*`
- 手动跑 healthcheck / watchdog 均 exit 0

## 2026-10-23 18:00 value-onchain 补 TVL/区间指标
- 从 DexScreener pair 取 tvl_usd/vol24/chg24，写入 value.json 和 ledger 快照
- 补 range_pos / price_status / out_pct
- `lp status` 的 BNCB TVL 不再显示 `-`
- executor Telegram 通知已发测试消息验证
- 测试 95 个

## 2026-10-23 19:15 区间→加池一键
- 新增 `analyze/range_to_add.py`：range_advisor + add_preview 编排，只读
- `lp plan-add <token> --amount --wallet`：一条命令出区间+加池预览
- Bot `/planadd <token> <amount>`：返回区间、金额、计划 hash；`/addconfirm` 执行
- range_advisor 降级：fee 未知时按费率推断 tickSpacing；DexScreener 缺 decimals 时按 18 推断并 warning
- 已用 BNCB 0.02 实测预览（未执行，pending 已清理）

## 2026-10-23 19:30 已实现 PnL 报表
- `analyze/realized.py` + `lp realized --days N [--json]`
- positions 新增 `realized_usd` / `realized_at`
- BTW：entry 10.93 → realized 10.249，-0.68（-6.2%）
- GSTOCK：entry 11.26 → realized 12.17，+0.91（+8.1%）
- 修复 ledger 定时器覆盖已关闭仓位 entry 的问题：config.closed 时 collect_binance 跳过

## 2026-10-23 19:45 State API
- `api/state_api.py`，只读，绑定 127.0.0.1:8787
- 端点：/health /positions /realized /alerts /candidates
- Bearer token 在 `/etc/lp-state-api.env`（600）
- systemd `lp-state-api.service`，PYTHONPATH=/opt/lp-analyze
- 已用 curl 验证 health/positions/realized
- 外部 agent 应走 SSH 隧道或带 token 的反代，不要直接公网暴露

## 2026-10-23 20:00 Intent Queue
- `api/intent_queue.py` + `api/intent_api.py`
- 绑定 127.0.0.1:8788
- POST /intents（agent，submit token）
- GET /intents
- POST /intents/{id}/approve|reject（人工，approve token）
- 只入队，不执行交易；approved 后仍需人工跑 lp add/exit
- 两个 token 分离，agent 不能自己批准
- 已 curl 验证 create/list/approve；测试 intent 已清理

## 2026-10-23 20:15 Approved Intent → Executor
- `exec/intent_executor.py`：读 approved intent，执行 add/exit
- `lp-intent-executor.timer` 每 5 分钟 --once
- add：校验 preview_path/signer/plan_hash，调 `lp add`
- exit：校验 nft/liquidity/token/path，调 `lp exit`
- 状态机：approved → executing（条件 UPDATE 防并发）→ executed/failed
- 参数白名单、preview_path realpath 限制、无 shell、tx hash 解析
- dry-run 已验证命令生成；测试 intent 已清理
- 测试 5 个

## 2026-10-23 20:25 Intent executor 改为 GPT 版
- 采用 GPT PART1+PART2 拼装，未使用我自写版本
- 严格 params 白名单、realpath 防逃逸、数字边界、path 首尾校验
- dry-run 实测输出正确命令；测试 intent 已清理
- 6 个 executor 测试；全仓 129 passed
- `lp-intent-executor.timer` 已重新启用

## 2026-10-23 21:00 watchlist 自动提升
- `watchlist/promote.py`：从 `/var/log/lp-scan/latest.json` 找候选，校验后原子写入 watchlist
- `lp watch-add --pool ...` 或 `--symbol ...`
- 校验 chain/pool/liq/vol24h，拒绝重复；临时文件 + os.replace
- 采用 GPT 完整版；此前误判为截断，已换回完整版
- 5 个测试；全仓 134 passed
- 已用临时 config 实测，未改真实 watchlist

## 2026-10-23 21:10 claim 收手续费
- `exec/claim.py`：只 collect，不撤流动性、不复投
- 修复 GPT 版缺 `import argparse`（CLI 必现 NameError）
- 增加 recipient 必须等于 wallet 的校验，防止手续费发到其他地址
- `lp claim --nft ... --wallet ... --signer okx --dry-run`
- BNCB NFT 7702839 dry-run 通过，plan_hash `180b80d6`，未执行
- 8 个测试；全仓 142 passed

## 2026-10-23 21:12 真实 claim 执行
- tx: 0xe2c6dcb273afd058d848d9a19df60acd61cc31e6b937d50a3a5bfa24f3bf230d
- status: 1，gasUsed 178803，gasPrice 0.05 gwei
- 实收：BNCB +0.000315643，WBNB +0.00000260857
- 估值约 $0.0037；gas 约 0.00000894 BNB ≈ $0.0067
- 这笔手续费低于 gas，小仓位不适合频繁 claim

## 2026-10-23 21:20 claim 增加 owed/gas 预览
- dry-run 现在返回 token0/token1/owed0/owed1 + gas/gas_price_wei/gas_cost_wei
- confirm 前也会估算 gas
- 保留 recipient == wallet 的安全校验（GPT 新版漏掉了，已补回）
- BNCB 7702839 当前 owed0=0 owed1=0，gas 205997，gas_cost 0.0000103 BNB
- 9 个 claim 测试；全仓 143 passed

## 2026-10-23 21:25 add/claim 币安参数审查
- `baw contract-call preview` 只接受 `--inputData`（camelCase）
- add_exec 原本正确；claim 的 binance 分支误用了 `--input-data`，已修
- 补 2 个测试锁住参数名：claim binance / add_exec run_binance
- Uniswap BTW/USDT 池确认：0xF7B5a9B7Ef764606f900C9c1db39aFc682049bc4，fee 3000
- 全仓 145 tests

## 2026-10-23 21:30 lp add 币安/Uniswap dry-run 验证
- 池：BTW/USDT Uniswap V3 0xF7B5a9B7Ef764606f900C9c1db39aFc682049bc4，fee 3000
- 钱包：Binance 0x9d6c...（USDT 30.79）
- 单边区间 4800..5400，token_in=USDT，5 USDT
- add-preview：ok，simulation ok，token_id 2864632
- `lp add --signer binance --dry-run`：plan hash `e6f3f47a`，approvals/calldata 正常
- 未执行 mint；仓位大小由用户决定

## 2026-10-23 21:35 真实 Binance/Uniswap 加池 + 纳管
- 真实 mint tx: 0xfd3a16e55d3aed9e98203e204b399988c35c0f40e2a936f944b415beec8686f9
- NFT 2864636，BTW/USDT Uniswap V3，range 4800..5400，5 USDT 单边
- 新 monitor `/etc/lp-monitor/2864636.json` active，value $4.99，status above
- watchlist 加入 BTW/USDT pool
- ledger 新增 `collect_onchain()`，自动收集 value_source=onchain 的仓位
- `lp status` 现在同时显示 BTW/USDT 和 BNCB/WBNB
- backup 配置加入 2864636.json

## 2026-10-23 22:05 increaseLiquidity 真实执行 + 估值修复
- `exec/increase.py` + `lp increase`
- 真实 tx: 0x047c8c947db788b0e6cfe506cc1f94f8451e5c13c40a22143cd32794e5048dc8
- NFT 2864636，liquidity 129156010950055633055 → 154987213140066759666
  （+25831202190011126611），USDT 减少 1.0，gas 138099 × 83.71 gwei
- 当时 owed0/owed1=0，这 1 USDT 是新增资金，不是手续费复投
- 修复 value-onchain token_price：quote token 必须用 priceUsd/priceNative
  之前 USDT 被当成 BTW 价格，仓位从 $5.99 误报成 $31.80
- 成本基准从 5.0 更新为 6.0
- 155 tests
