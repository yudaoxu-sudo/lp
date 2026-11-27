# 主进程 Pipeline

## 流程

```
候选 CSV/JSON
→ enrich（可选）
→ admission
→ playbook
→ staging
→ 决策卡
```

## 命令

```bash
python3 pipeline.py \
  --input candidates.csv \
  --out-dir /var/log/lp-pipeline/$(date +%F) \
  --enrich
```

输出：

- `cards.json`
- `cards.md`
- `staging.json`（`--write-staging` 时）

## 输入

支持：

- scanner `latest.json`（`top` 数组）
- JSON 数组
- CSV（字段名需含 chain/symbol/contract/pool/category 等）

## 决策卡字段

```
sample_id / chain / symbol / pool
category / regime / confirmation
coverage_15m / fee / TVL
admission / admission_warnings / needs
playbook(decision/strategy/stop)
```

## 规则

- `position_cap` 永远 null
- `auto_execute` 永远 false
- 缺 security / coverage / exit_slippage / regime → `observe + needs_*`
- 不伪造数据
- 不写真实 watchlist（除非显式 `--write-staging`）

## 测试

```bash
python3 -m pytest tests/test_pipeline.py -q
```

## 监控接 playbook

`monitor/playbook_alerts.py` 是纯函数；Node `monitor.mjs` 通过配置：

```json
{ "strategy": "B_no_swap" }
```

在状态变化时追加：

- `playbook_exit_below`
- `playbook_out_above_hold_quote`
- `playbook_exit_range`

## 限制

- 旧事件 CSV 缺 TVL/security，会全部 observe；真实 scanner 输出才有 liq/vol
- 行情分类器仍需人工确认
