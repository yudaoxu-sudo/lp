# lp — LP 监控与执行栈

> Cue 做判断，服务器做眼睛和手，人只点确认。

## 现在是什么状态

- **服务器**：`159.138.146.37`（华为云香港，Ubuntu 24.04，2C2G）
- **监控**：`lp-monitor.service`，每 60 秒读 BSC Uniswap V3 NFT `2846725`，3 个 RPC 做 2-of-3 快照投票
- **告警**：Telegram（`@opbnb_alpha_jack_bot`），只在状态变化 / 价格 ≥5% / 接近边界 / 越界 / 连续 3 次失败 / 恢复时发
- **模式**：**只读**。没有私钥、没有签名、没有交易
- **试跑**：24 小时（到 2026-10-19 17:17 CST），之后需要改成长期常驻
- **Cue**：负责选项目、核官方、算区间、出确认单、复盘；服务器告警接回 Cue 的 webhook 正在接

## 目录

```
monitor/    常驻监控进程（Node，systemd）
  monitor.mjs            主程序：RPC 投票、tick/价格、状态机、告警
  monitor.test.mjs       离线测试
  config.example.json    配置模板（不含密钥）
  lp-monitor.service     systemd unit（已加固）
  install.sh             首次安装脚本
docs/
  ARCHITECTURE.md        分工、数据流、执行层设计、路线图
  RUNBOOK.md             日常运维：启停、日志、改配置、换 token
scripts/
  deploy.sh              从零部署到一台新 Ubuntu
```

## 快速开始（新机器）

```bash
sudo ./monitor/install.sh
sudo systemctl status lp-monitor
sudo journalctl -u lp-monitor -f
```

`install.sh` 会：建 `lpmon` 用户、装依赖、跑测试、做一次 2-of-3 探针、写 systemd、启动服务。

## 配置

`/etc/lp-monitor/config.json`（root:lpmon 0640）：

```json
{
  "token_id": "2846725",
  "chain_id": 56,
  "rpc_urls": ["https://bsc-dataseed.bnbchain.org", "https://bsc-dataseed.defibit.io", "https://bsc-dataseed.ninicoin.io"],
  "interval_ms": 60000,
  "near_boundary_fraction": 0.1,
  "price_alert_percent": 5,
  "failure_threshold": 3,
  "trial_hours": 24,
  "telegram_bot_token": "",
  "telegram_chat_id": ""
}
```

**不要把真实 token 提交进 git。** 服务器上的实际配置只存在于 `/etc/lp-monitor/config.json`。

## 告警规则

| reason | 含义 | 默认动作 |
|---|---|---|
| `state_changed` | 区间状态变化 | 通知 |
| `near_boundary` | 距边界 10% 内 | 通知，准备 |
| `out_of_range` | 已越界 | Cue 判断：手续费 ≥ 重置成本×3 才动 |
| `price_move_ge_5pct` | 价格波动 ≥5% | 通知 |
| `consecutive_3_failures` | 连续 3 轮读不到 | 查服务器/RPC，不是仓位问题 |
| `recovered` | 恢复 | 通知 |
| `position_changed` | NFT 转移/销毁/流动性变化 | 最高优先级 |

## 安全边界

- 服务以 `lpmon` 运行，`ProtectSystem=strict`、`NoNewPrivileges`、`MemoryMax=384M`
- RPC 方法白名单：只有 `eth_chainId` / `eth_blockNumber` / `eth_getBlockByNumber` / `eth_call`
- 没有钱包文件、没有私钥、没有 `eth_sendRawTransaction`
- 执行层（下单/撤单/改区间）尚未实现；设计见 `docs/ARCHITECTURE.md`
