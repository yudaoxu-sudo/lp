# 策略执行覆盖表

口径：

- **自动执行**：policy-executor 直接撤池/触发 post-exit，不依赖人工点击
- **仅告警**：只产生告警/建议，不自动撤池或卖币
- **人工处理**：需要人工判断/操作

| 策略 | 检测来源 | 自动执行 | 当前状态 | 缺口 |
|---|---|---|---|---|
| 净 PnL soft_stop（≤ -10%） | policy-watch.py NetPnL | **是** | 撤 50%，可 post-exit 卖 | 真实 soft_stop 半撤未链上复测 |
| 净 PnL hard_stop（≤ -18%） | policy-watch.py NetPnL | **是** | 全撤，可 post-exit 卖 | 无 |
| 紧急退出 emergency_exit | policy-watch.py 24h/TVL 跌 | **是** | full removal；post-exit 按配置卖 | 独立 3 批紧急卖出未实现 |
| 策略卡 -10% 止损 | lp_playbook / playbook_alerts | **否** | 当前实现是**仓位净值回撤**，不是 token 价格；纯函数未接生产 | 未接 monitor/executor |
| 移动止损 | playbook_alerts.py trailing_stop | **否** | 只有纯函数 | 未接 monitor/executor |
| CJ 出界 | monitor.mjs strategy=CJ | **否** | 只产 `playbook_exit_range` 告警 | 无自动退出 |
| 止盈 take_profit | policy-watch.py | **否** | 只产告警/建议 | executor 无 take_profit 分支 |
| 追涨 chase | policy-watch.py | **否** | 只产告警/建议 | executor 无 chase 分支 |

## 重要区分

```
净 PnL soft/hard = policy-executor 自动执行
策略卡 -10% = 当前只是净值回撤纯函数,未接生产,不自动执行
monitor 的 price_move_ge_5pct = 只告警,不是止损
```

- `monitor.mjs` 的 `playbook_exit_range` 只是 CJ 告警。
- `take_profit` / `chase` 的 action 文本只是建议。
- 不设仓位上限；本表只描述执行覆盖。
