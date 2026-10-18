# 架构：Cue 与服务器怎么分工

## 1. 一句话

**Cue 是大脑（选、判断、确认、复盘），服务器是眼睛和手（分钟级扫描、快速执行、告警），人只做“做 / 不做 / 止损 / 继续加”的决策。**

## 2. 角色边界

| 能力 | Cue | 服务器 | 人 |
|---|---|---|---|
| 发现候选（跨链、活动、热币） | ✅ 30 分钟 | ✅ 1–5 分钟（待建） | 可随时丢币 |
| 核官方公告 / 合约 / 池子真伪 | ✅ 强项 | ❌ 不会判断 | — |
| 算区间 / 费率 / 成本 / 净收益 | ✅ | 可算但没人看 | — |
| 出确认单 | ✅ | ❌ | 确认 |
| 快速下单 / 撤单 / 加池 / 改区间 | ❌（分钟级做不到） | ✅（待建） | 批准 |
| 仓位 1 分钟监控 | ❌（最低 15 分钟） | ✅ 已上线 | 收 Telegram |
| 告警后的处置判断 | ✅ | ❌ | 拍板 |
| 复盘 | ✅ | 出原始数据 | 看结论 |

## 3. 数据流

```
[你丢一个币/池] ──→ Cue 核验 ──→ 给出「做/不做/观察」+ 确认单
                                      │
                                 你说「确认 #id」
                                      │
                          ┌───────────┴───────────┐
                          │                       │
                   Cue 调 Binance CLI       服务器 lpexec（待建）
                   （当前 NFT 只能这样）      （新热钱包，快）
                          │                       │
                          └───────────┬───────────┘
                                      ↓
                          服务器 lp-monitor 接管 1 分钟监控
                                      ↓
                     Telegram（你） + Cue webhook（agent，待接）
                                      ↓
                     Cue 判断：持有 / 再平衡 / 撤出 → 新确认单
```

## 4. 执行层：为什么现在服务器还不能下单

当前 NFT `2846725` 在 **Binance Agentic Wallet** 里。它是 MPC/Keyless 钱包，私钥在 TEE，只有 Binance 的 CLI / App 能签名。**服务器拿不到这把钥匙，也不能替它签。**

所以只有两条路：

### 路线 A：执行留在 Cue（现在就能用，慢）
- 服务器只做监控和扫描；
- 下单/撤单仍由 Cue 调 Binance CLI，逐笔确认；
- 优点：不引入新私钥；缺点：Cue 的响应是分钟级，且每笔要人确认。

### 路线 B：服务器热钱包（快，但要接受钥匙在服务器）
- 新建一个**专用热钱包**（只放 ≤$100），把 LP 从 Binance 钱包撤出、转到热钱包；
- 服务器上跑 `lpexec` CLI：`approve`（精确额度）、`mint`、`decreaseLiquidity`、`collect`、`burn`、`swap`；
- 私钥放 `/etc/lp-exec/wallet.env`（0600 root），**不进 git、不进聊天**；
- 只允许白名单合约（Uniswap/Pancake PositionManager、USDT/BTW 等）；
- 每笔执行前 dry-run（`eth_call` 模拟），执行后回读 allowance / NFT / 区间；
- Cue 通过 SSH 调 `lpexec`，带一次性 intent（含 nonce、过期时间、参数哈希）。

**建议**：先用 A 跑顺流程；等资金 ≥$500、且你接受热钱包风险，再切 B。不要一上来就把主钱包搬到服务器。

## 5. Cue ↔ 服务器告警桥

目标：服务器告警自动进 Cue，不需要人转发。

- Cue 支持 `webhook.catch_raw_hook`，但从群会话创建“私聊触发器”会被平台拒绝（`cue_same_task_required`）。
- 正确做法：在**私聊会话**（如 `Lp项目研究` 或 `LP监控Agent`）里创建 webhook 入口，目标=本会话。
- 服务器侧：`monitor.mjs` 已支持 `telegram_bot_token` + `webhook_url` 双通道（webhook 为通用 JSON POST）。
- 备选：Cue 每 5–15 分钟 SSH 读 `/var/log/lp-monitor/alerts.jsonl`，自动处理新告警（不用人转发，但延迟高）。

## 6. 路线图

| 阶段 | 内容 | 状态 |
|---|---|---|
| P0 | 1 分钟只读监控 + Telegram | ✅ 已上线（24h 试跑） |
| P1 | 告警自动进 Cue（私聊 webhook） | ⏳ 平台限制，待私聊创建 |
| P2 | 多仓位支持（config 数组、动态 NFT） | 待做 |
| P3 | 服务器跨链扫描（1–5 分钟，替代 Cue 30 分钟） | 待做 |
| P4 | `lpexec` 执行 CLI + 热钱包 + dry-run + 确认 intent | 待做 |
| P5 | 自动再平衡（越界 + 手续费 ≥ 重置成本×3 才动） | 待做，需人批准 |

## 7. 风险与控制

| 风险 | 控制 |
|---|---|
| 热钱包私钥泄露 | 专用钱包、限额 ≤$100、0600、白名单、定期换钱包 |
| 服务器被入侵 | 只开 22、密钥登录、ufw、fail2ban、最小权限 `lpmon` |
| 误下单 | intent 含参数哈希 + 过期时间 + 一次性 nonce；dry-run 不过不执行 |
| 告警刷屏 | 只在变化时发；同类冲突按指纹去重；夜间只发异常 |
| 服务器整机挂掉 | 外部看门狗（Cue 或第二台机器）每 5 分钟查心跳 |
| Cue webhook 不可用 | SSH 轮询 fallback，仍不需要人转发 |

## 8. 代码审查结论（2026-10-18）

`monitor.mjs` 逐行审过：

- ✅ 只读白名单，无签名/私钥
- ✅ 3 RPC 2-of-3 快照投票，chainId=56，确认数 3
- ✅ int24 tick 解码、价格方向、区间边界（lower 含、upper 不含）
- ✅ 状态机：initial / state_changed / near / out_of_range / position_changed / 5% / 连续失败 / 恢复
- ✅ 无变化静默，不刷屏
- ✅ systemd 加固（User=lpmon、ProtectSystem、MemoryMax、Restart=on-failure）
- ⚠️ 24h 试跑上限：到点会停，需要改长期
- ⚠️ token_id 写死 2846725：多仓要改数组
- ⚠️ 无外部心跳：整机挂掉没人知道
- ⚠️ 执行层未实现（见第 4 节）
