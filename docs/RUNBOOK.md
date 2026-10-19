# RUNBOOK — 日常运维

服务器：`159.138.146.37`（香港，Ubuntu 24.04，2C2G）
仓库：`git@github.com:yudaoxu-sudo/lp.git`

## 服务一览

| 服务 | 作用 | 日志 |
|---|---|---|
| `lp-monitor@2846725` | 单 NFT 仓位监控（每分钟） | `/var/log/lp-monitor/2846725/` |
| `lp-scan.timer` | 服务器扫链（10 分钟，4 链轮转） | `/var/log/lp-scan/latest.json` |
| `lp-healthcheck.timer` | 本地健康检查（5 分钟） | `journalctl -u lp-healthcheck` |
| `lp-backup`（cron 03:10） | 配置/状态/日志打包 | `/var/backups/lp/` |
| `lp-summary`（cron 08:00） | Telegram 日报（含净收益） | `/var/log/lp-summary.log` |

## 登录

```bash
ssh -i ~/.ssh/huawei_lp root@159.138.146.37
```

## 看状态

```bash
systemctl status lp-monitor@2846725 --no-pager
systemctl list-timers 'lp-*' --no-pager
tail -1 /var/log/lp-monitor/2846725/samples-$(date +%F).jsonl
tail -5 /var/log/lp-monitor/2846725/alerts.jsonl
cat /var/lib/lp-monitor/2846725/state.json
```

## 加一个新仓位

```bash
/opt/lp-scripts/add-position.sh <nft_id> [label]
```

会创建 `/etc/lp-monitor/<nft>.json`、状态/日志目录，并启动 `lp-monitor@<nft>`。
新配置默认复用 2846725 的 Telegram 凭证；记得填 `entry_usd` 供日报算净收益。

## 重启 / 停

```bash
systemctl restart lp-monitor@2846725
systemctl stop lp-monitor@2846725
```

## 改配置

```bash
vi /etc/lp-monitor/2846725.json   # root:lpmon 0640
systemctl restart lp-monitor@2846725
```

探针：

```bash
runuser -u lpmon -- env TZ=Asia/Shanghai LP_MONITOR_CONFIG=/etc/lp-monitor/2846725.json \
  node /opt/lp-monitor/monitor.mjs --probe
```

## 测告警通道

```bash
runuser -u lpmon -- env TZ=Asia/Shanghai LP_MONITOR_CONFIG=/etc/lp-monitor/2846725.json \
  node /opt/lp-monitor/monitor.mjs --notify-test
```

## 执行（lpexec）

```bash
export PATH=$PATH:/usr/local/bin
node /opt/lp-exec/lpexec.mjs status
node /opt/lp-exec/lpexec.mjs preview add --nft 2846725 --investment <id> --amount 0.05 --slippage-bps 50
node /opt/lp-exec/lpexec.mjs execute --intent /var/log/lp-exec/intents/<hash>.json --confirm <hash8>
```

详见 `exec/README.md`。

## 备份 / 恢复

```bash
/opt/lp-scripts/backup.sh /var/backups/lp
/opt/lp-scripts/restore.sh /var/backups/lp/lp-backup-YYYY-MM-DD-HHMM.tgz
```

## 排障

- Telegram 没消息：`node -e "fetch('https://api.telegram.org/bot<token>/getMe').then(r=>r.json()).then(console.log)"`
- 扫链报 429：已对失败链做 30 分钟冷却；仍频繁时把 `BATCH` 调小
- 监控无样本：`journalctl -u lp-monitor@2846725 -n 50`
- 整机失联：Mac 上的 `com.lp.watchdog` 每 10 分钟会发 Telegram

## 安全

- 私钥不在服务器：Binance 用 MPC 会话（`/root/.baw/session.json`），OKX 用 TEE 会话
- 钱包日限额建议调到 200；当前 50,000（余额小，暂时接受）
- 端口只开 22；部署稳定后关闭密码登录

## 自动领手续费

- 定时：每天 09:00 / 21:00（`/etc/cron.d/lp-autoclaim`）
- 脚本：`/opt/lp-scripts/autoclaim.sh`
- 阈值：未领手续费 ≥ **$0.50**，且 gas ≤ 手续费的 **20%**
- 频率：每天最多一次；只 claim，不撤池/不加池
- 日志：`/var/log/lp-exec/autoclaim.log`
- 成功会发 Telegram「自动领费」+ txHash
- 关掉：`rm /etc/cron.d/lp-autoclaim`

## 越界自动重开计划

- `lp-rebalance-watch.timer` 每 5 分钟检查一次仓位状态
- 状态为 `out_of_range` 时自动运行 `lpexec plan-rebalance`，生成：
  - 全撤预览（预计回收多少 USDT/BTW）
  - 下一条加池命令模板
- 计划发 Telegram + Cue webhook，**不自动执行链上操作**
- 计划文件：`/var/log/lp-exec/plans/rebalance-*.json`
- 同一仓位 6 小时内只生成一次，避免刷屏
- 测试：`SAMPLE_OVERRIDE=/tmp/fake-sample.jsonl DRY_RUN=1 /opt/lp-scripts/rebalance-watch.sh`
