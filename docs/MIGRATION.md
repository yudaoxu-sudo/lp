# 迁移：换服务器 / 不用 Cue 也能跑

目标：**代码、unit、cron、脱敏配置全在 git；换机器按本文恢复；Cue 只是可选“大脑”。**

## 1. 什么进 git，什么不进

| 进 git | 不进 git（只在服务器/密码管理器） |
|---|---|
| `monitor/`、`scanner/`、`exec/`、`okx-monitor/`、`scripts/`、`docs/` | Telegram token、webhook URL |
| systemd unit / cron（`server/etc/`） | `/var/lib/*` 的 state、日志 |
| 脱敏后的配置（token 已替换为 `REDACTED`） | SSH 私钥、服务器 root 密码 |

原则：**git 里永远没有秘密**；恢复时用环境变量或 App 重新注入。

## 2. 当前服务器布局（159.138.146.37）

| 路径 | 作用 |
|---|---|
| `/opt/lp-monitor/` | 仓位监控（`lp-monitor@<nft>`） |
| `/opt/lp-scan/` | 服务器扫链（10 分钟） |
| `/opt/lp-exec/` | `lpexec`（preview/execute） |
| `/opt/lp-okx-monitor/` | OKX 钱包 PancakeSwap V3 监控 + 自动领费 |
| `/opt/lp-scripts/` | healthcheck / backup / daily-summary / rebalance-watch |
| `/etc/lp-monitor/<nft>.json` | 每个 NFT 的配置（含 secret） |
| `/etc/lp-okx-monitor/config.json` | OKX 仓位监控配置 |
| `/var/backups/lp/` | 每天 03:10 本地 tar（含 secret） |

## 3. 自动备份（两层）

1. **服务器本地**：每天 03:10，`/opt/lp-scripts/backup.sh` → `/var/backups/lp/*.tgz`（含 secret，仅 root）
2. **GitHub（服务器直连）**：`/opt/lp-scripts/github-backup.sh`，每天 **04:35**
   - 服务器用 deploy key `lp-server-backup`（只对 `lp` 仓库有写权限）
   - rsync `/opt/lp-*`、`/etc/systemd/system/lp-*`、`/etc/cron.d/lp-*`
   - 配置脱敏后写到 `server/etc/configs/`
   - 自动 commit + push 到 `git@github.com:yudaoxu-sudo/lp.git`
   - 日志：`/var/log/lp-github-backup.log`

> 不再依赖 Mac；Mac 上的 `com.lp.github-backup` 已停用。服务器本地 tar 仍保留 secret/state，GitHub 只存脱敏配置。

## 4. 换服务器（最小步骤）

```bash
# 1) 新机器
ssh root@NEW_IP

# 2) 拉代码
git clone git@github.com:yudaoxu-sudo/lp.git /opt/lp-src
cd /opt/lp-src

# 3) 装基础（monitor 的 bootstrap 仍可用；scanner/okx-monitor 需按 README 手动 install）
export LP_TELEGRAM_TOKEN='...'
export LP_TELEGRAM_CHAT='...'
sudo -E ./scripts/bootstrap.sh

# 4) 恢复配置（从 server/etc/configs/ 复制，手动填回 token）
# 5) 启动服务
systemctl enable --now lp-monitor@<nft> lp-scan.timer lp-healthcheck.timer lp-okx-monitor
```

## 5. 恢复秘密

- Telegram token/chat：从 Mac 的 `~/.lp-watchdog.env` 或服务器 `/etc/lp-monitor/<nft>.json` 取
- OKX/Binance 钱包会话：重新配对（`baw auth signin` / `onchainos wallet login`）
- Cue webhook：在 Cue 私聊重新创建，更新 `/etc/lp-scan/env`
