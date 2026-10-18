# RUNBOOK — 日常运维

服务器：`159.138.146.37`（香港，Ubuntu 24.04）
服务：`lp-monitor.service`
日志：`/var/log/lp-monitor/`
状态：`/var/lib/lp-monitor/state.json`
配置：`/etc/lp-monitor/config.json`

## 登录

```bash
ssh -i ~/.ssh/huawei_lp root@159.138.146.37
```

（密码登录仍开着，部署稳定后会关闭。）

## 看状态

```bash
systemctl status lp-monitor --no-pager
journalctl -u lp-monitor -n 50 --no-pager
tail -5 /var/log/lp-monitor/samples-$(date +%F).jsonl
tail -5 /var/log/lp-monitor/alerts.jsonl
cat /var/lib/lp-monitor/state.json
```

## 重启 / 停 / 起

```bash
systemctl restart lp-monitor
systemctl stop lp-monitor
systemctl start lp-monitor
```

## 改配置

```bash
vi /etc/lp-monitor/config.json   # root:lpmon 0640
systemctl restart lp-monitor
```

改完先跑一次探针：

```bash
runuser -u lpmon -- env TZ=Asia/Shanghai LP_MONITOR_CONFIG=/etc/lp-monitor/config.json \
  node /opt/lp-monitor/monitor.mjs --probe
```

## 测告警通道

```bash
runuser -u lpmon -- env TZ=Asia/Shanghai LP_MONITOR_CONFIG=/etc/lp-monitor/config.json \
  node /opt/lp-monitor/monitor.mjs --notify-test
```

Telegram 应收到一条“通道测试”。

## 换成长期常驻（24h 试跑结束后）

当前 `trial_hours: 24`，到点进程会正常退出、不再重启。
改成长期需要改代码里的 trial 判断（不能只改 config，校验会拒绝），步骤：

1. 备份 `monitor.mjs`；
2. 把 `trial_hours` 固定校验和 `trial_ends_at` 循环条件改成无限；
3. `node --check`；
4. 部署、`systemctl restart`；
5. 确认 `state.json` 里没有到期时间。

（P2 会把这部分做成配置项 `trial_hours: 0` = 永久。）

## 加一个新仓位

当前版本写死 NFT `2846725`，加仓需要改代码（P2 支持数组）。
临时方案：复制一份服务/配置，改 `token_id` 和端口，另起一个 unit。

## 日志轮转

`/etc/logrotate.d/lp-monitor`：

```
/var/log/lp-monitor/*.jsonl {
  daily
  rotate 14
  compress
  missingok
  notifempty
  copytruncate
}
```

## 安全

- `ufw` 只开 22；`fail2ban` 开 sshd
- 热钱包上线后：私钥 `/etc/lp-exec/wallet.env` 0600 root，绝不进 git/聊天
- 每月轮换 Telegram bot token（BotFather `/revoke`）
- 定期 `npm audit`（部署目录）

## 故障排查

| 现象 | 检查 |
|---|---|
| Telegram 没消息 | `--notify-test`；token/chat_id；服务器出网 443 |
| 一直 `consecutive_3_failures` | RPC 可达性；`curl -s https://bsc-dataseed.bnbchain.org` |
| 服务反复重启 | `journalctl -u lp-monitor -n 100`；内存 384M 上限 |
| 价格/区间不对 | `--probe` 输出；确认 NFT 未转移、池子未变 |
| 告警太吵 | 调 `near_boundary_fraction` 或加 dedupe（P2） |
