# 部署状态（2026-10-27）

## 服务器

`root@159.138.146.37`

## 已部署

### policy-executor

- 文件: `/opt/lp-policy/policy-executor.py`
- 备份: `/opt/lp-policy/policy-executor.py.bak-*`
- 新依赖: `/opt/lp-policy/post_exit_swap.py`
- 新依赖: `/opt/lp-policy/exec/*.py`
- systemd: `Environment=PYTHONPATH=/opt/lp-policy`

### 配置

- `/etc/lp-policy/post-exit-swap.json`
  - `enabled: true`
  - `execute: true`
  - `quote_symbol: USDT`
- `/etc/lp-monitor/7702839.json`
  - `strategy: B_no_swap`
  - 已备份 `.bak-*`

## 服务状态

```
lp-monitor@7702839.service: active
lp-policy-executor.timer: active
```

executor 最近一轮:

```
items: []
```

说明没有 hard_stop 仓位触发。

## 真实测试

- 测试 NFT 7717256: 开仓 → 撤池 → 自动卖 → 已清
- 原 NFT 7702839: 未动，约 $9.8
- 真实 auto-sell: `0x791e0602...`
- 测试成本约 $0.075 gas

## 测试

```
Python: 244 passed
Node: 15 passed
```

## 2026-10-27 补齐

### pipeline

- `/opt/lp-pipeline`
- systemd `lp-pipeline.service` / `lp-pipeline.timer`
- 30 分钟一次
- 输出 `/var/log/lp-pipeline/latest/cards.json`
- 不写 staging

### healthcheck

- `/opt/lp-scripts/healthcheck.sh`
- 新增:
  - gas < 0.0002 BNB 告警
  - pipeline cards 超过 1h 告警
  - `lp-policy-executor.timer` 未运行告警

### BTW

- `/etc/lp-monitor/2864636.json`
- `strategy: B_no_swap`
- `strategy_note: manual only`

### soft_stop

- `remove_amount()`: soft 撤 50%，hard 全撤
- 测试覆盖

## 2026-10-28 正式部署

- release sha `2349eb97...`
- backup ts `1793188665`
- 代码/配置已替换,本地与服务器哈希一致
- `lp-policy-executor.timer` active
- `post-exit-swap.json`: enabled=true, execute=true
- dry-run: items=[], blocked=[]
- reconcile: pending=[]
- 当前 BNCB 7702839 in_range; BTW 2864636 monitor only
