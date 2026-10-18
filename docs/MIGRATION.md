# 迁移：换服务器 / 不用 Cue 也能跑

目标：**代码、配置模板、状态备份、部署脚本全在 git 里；换机器一条命令，Cue 只是可选的“大脑”。**

## 1. 什么进 git，什么不进

| 进 git | 不进 git（只在服务器/密码管理器） |
|---|---|
| `monitor/*.mjs`、测试、systemd unit | `/etc/lp-monitor/config.json`（含 Telegram token） |
| `config.example.json` | 热钱包私钥 `/etc/lp-exec/wallet.env` |
| `scripts/bootstrap.sh`、`backup.sh`、`restore.sh` | `state.json` 的运行副本（异地备份另存） |
| `docs/*` | 服务器 root 密码 / SSH 私钥 |

原则：**git 里永远没有秘密；秘密用环境变量或密码管理器注入。**

## 2. 换服务器（5 步）

```bash
# 1) 新机器（Ubuntu 22.04/24.04）
ssh root@NEW_IP

# 2) 拉代码
git clone git@github.com:yudaoxu-sudo/lp.git /opt/lp-src
cd /opt/lp-src

# 3) 注入秘密并安装
export LP_TELEGRAM_TOKEN='...'
export LP_TELEGRAM_CHAT='...'
sudo -E ./scripts/bootstrap.sh

# 4) 恢复状态（可选，保留 last_success_at / 失败计数）
sudo ./scripts/restore.sh /path/to/lp-backup-YYYY-MM-DD.tgz

# 5) 验证
sudo systemctl status lp-monitor
sudo -u lpmon env LP_MONITOR_CONFIG=/etc/lp-monitor/config.json node /opt/lp-monitor/monitor.mjs --probe
sudo -u lpmon env LP_MONITOR_CONFIG=/etc/lp-monitor/config.json node /opt/lp-monitor/monitor.mjs --notify-test
```

然后改 DNS / 关掉旧机器。Telegram bot 不用换，chat_id 不变。

## 3. 不用 Cue 也能跑

服务器这侧完全独立：

- 监控 → Telegram（不依赖 Cue）
- 执行（P4）→ `lpexec` CLI（不依赖 Cue）
- 扫描（P3）→ 服务器自己的 cron/systemd timer

Cue 不在时，你仍然会收到 Telegram 告警；只是“告警后的判断/确认单”需要你自己做，或者等 Cue 回来。

## 4. 状态备份

```bash
# 每天 03:00
0 3 * * * /opt/lp-src/scripts/backup.sh /var/backups/lp
```

备份内容：`config.json`、`state.json`、最近 3 天日志。**config 含 token，备份文件要 0600，别传公开网盘。**

异地备份建议：加密后放对象存储（rclone + age），或至少 `scp` 到另一台机器。

## 5. Cue 侧的“可迁移”

Cue 的触发器/提示词**不在这个 repo 里**，它们是 Cue 平台配置。为了不锁定：

- 触发器提示词原文放 `docs/cue-prompts/`（手动同步，不含密钥）；
- 确认单模板、策略卡放 `docs/`；
- 迁移到别的 agent 平台时，直接复用这些文本。

## 6. 版本与回滚

- `main` 永远是可部署状态；
- 改动用 PR/commit，服务器 `git pull` 后 `systemctl restart`；
- 回滚：`git checkout <prev-sha> && ./scripts/bootstrap.sh`（状态文件不动）。

## 7. 已知的单点

| 单点 | 现状 | 计划 |
|---|---|---|
| 服务器整机 | 无外部看门狗 | Cue 或第二台机器每 5 分钟查心跳 |
| Telegram bot | 单 token | 可换 bot，chat_id 不变 |
| 热钱包（P4） | 未上线 | 专用钱包 + 限额 + 白名单 |
| Cue webhook | 平台限制 | 私聊创建，或 SSH 轮询 fallback |
