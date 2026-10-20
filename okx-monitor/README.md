# okx-monitor — OKX 钱包 PancakeSwap V3 仓位监控

- 每 60 秒读 NFT 仓位（positions）+ 池子 slot0
- 3 个 BSC RPC，取中位数
- 告警：出区间、接近边界（10%）、价格变动 ≥5%、连续 3 次读取失败、恢复
- Telegram 推送；样本写 `/var/log/lp-okx-monitor/samples.jsonl`

## 部署

```bash
install -d -o lpmon -g lpmon /opt/lp-okx-monitor /etc/lp-okx-monitor /var/lib/lp-okx-monitor /var/log/lp-okx-monitor
install -o lpmon -g lpmon -m 0755 okx-monitor.py /opt/lp-okx-monitor/
install -o root -g lpmon -m 0640 config.example.json /etc/lp-okx-monitor/config.json
install -m 0644 lp-okx-monitor.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now lp-okx-monitor
```

## 当前仓位（2026-10-20）

- NFT `7688824`，PancakeSwap V3 USDT-GSTOCK 1%
- 区间 tick `52600–55800`，约 GSTOCK $0.00377–$0.00519
- 入池约 5.42 USDT + 1,329 GSTOCK（~$11.26）
