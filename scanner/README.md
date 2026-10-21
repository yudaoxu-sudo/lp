# scanner — 服务器侧候选扫描（v0）

不依赖 Cue：每 5 分钟拉 7 条链的 GeckoTerminal trending pools，按信号分筛选，输出 `latest.json`，可选推 Telegram。

## 评分

- 换手 3–20：+30
- 池龄 1–72h：+30
- 24h 涨跌 -10% ~ +200%：+20；跌破 -10%：-20（下跌池不进 top）
- 换手 > 50：-60（刷量降权）
- `chg > 500%` 或 `< -90%`：anomaly，直接排除
- 池龄 < 1h：只观察
- 合格线：60

## 运行

```bash
sudo install -d -o lpmon -g lpmon /var/lib/lp-scan /var/log/lp-scan /etc/lp-scan
sudo install -o lpmon -g lpmon -m 0644 scan.mjs /opt/lp-scan/scan.mjs
sudo install -m 0644 lp-scan.service /etc/systemd/system/
sudo install -m 0644 lp-scan.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now lp-scan.timer
```

`/etc/lp-scan/env`（0600）：

```
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
```

## 已知限制

- robinhood / arc 可能 429，当前记为 source_errors，不影响其他链。
- 只做候选发现，不做官方活动核验（那部分仍由 Cue 做）。
