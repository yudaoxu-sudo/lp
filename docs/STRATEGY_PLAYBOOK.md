# LP 策略 Playbook v0

> 只读决策表，不自动下单，不设仓位上限。仓位由用户决定，止损必选。

## 回测结论（15 条正负事件，3 天，5%）

| 策略 | 正样本中位 | 负样本中位 | 负样本 p10 |
|---|---:|---:|---:|
| B_no | 107.4 | 62.9 | 0.2 |
| CJ | 103.3 | 100.6 | 0.2 |
| hold | 103.4 | 81.3 | 50.1 |
| A | 95.7 | 22.2 | 8.8 |

价格止损 fixed10：

| 组 | B 无止损 | B fixed10 | CJ | hold |
|---|---:|---:|---:|---:|
| 正样本中位 | 101.3 | 101.6 | 103.3 | 103.4 |
| 负样本中位 | 27.5 | 62.9 | 100.6 | 81.3 |
| 负样本 p10 | -5.5 | 0.2 | 0.2 | 50.1 |

## 决策表

| 行情 | 状态确认 | 决策 | 策略 | 止损 |
|---|---|---|---|---|
| pump/up | confirmed | trade | B_no_swap | 价格 -10%，移动 -10%，出界 |
| pump/up | weak/conflict | observe | 无 | — |
| chop | confirmed | trade | CJ | 出界退出 |
| chop | weak/conflict | observe | 无 | — |
| down/slow | 任意 | no_lp | hold | — |
| unknown | 任意 | observe | 无 | — |

## 规则

1. B 只做上涨/暴涨，不做下跌摊平。
2. B 必须带止损；fixed10 能改善中位，但 p10 仍 0.2，不能扛尾部。
3. CJ 不是下跌保护：先跌破会全变 base；先涨破才保 quote。
4. 真暴跌时 hold 的 50% quote 更稳。
5. A 永久禁用。
6. 不设仓位上限；只给风险提示。

## 数据门槛

- 15m coverage >=50%
- 主 pool 核实
- fee 已知或显式 assumption
- TVL 事件时点优先；当前快照必须标 current/approx
- 新池 0-7 天只观察/小仓
- 7-14 天独立观察层
- 美股按交易时段折算 coverage，休市 observe

## 奖励

- USD 奖励按面值
- token 奖励打折
- points 不计 USD
- 交易赛只按交易量发奖的，不算 LP 收益

## 实现

`policy/lp_playbook.py`

```python
from policy.lp_playbook import decide
decide("meme", "up", "confirmed", 0.9, "full")
```

输出：

```json
{
  "decision": "trade",
  "strategy": "B_no_swap",
  "stop": {"price_stop_pct": 10, "trailing_stop_pct": 10, "out_of_range": true},
  "position_cap": null,
  "auto_execute": false
}
```

## 限制

- 15 条样本，仍少
- 5 条负样本 TVL 是 current
- 正负 TVL 口径不完全一致
- 状态分类器 walk-forward 低于基线
- 不能当最终实盘参数
