# LP 通用风控策略（适用于所有项目）

## 分类与仓位

| 类型 | 单仓上限 | 区间宽度 | 禁止 |
|---|---|---|---|
| 稳定币对 | 30% | 1–2% | 杠杆 |
| 主流币对 | 15% | 8–15% | 超过 3 倍宽 |
| meme | 5% | 20–30% | 满仓/追高 |
| 新币 | 2% | 20–30% | 开盘 30 分钟内进 |

- **仓位大小完全由用户决定，系统不拦、不限**
- TVL/成交/卖出滑点只作为提示（如“出场可能砸盘，建议分批”）
- 止损仍然强制执行：-10% 软止损、-18% 硬止损、出界 30 分钟、急跌/TVL -50% 紧急退出

## 入场前检查（防卖不出去）

1. 池子 TVL ≥ 仓位 50 倍；24h 成交 ≥ TVL
2. 按“跌到下沿的币量”模拟卖出，滑点 >5% 拒绝
3. 买卖税 >5% 拒绝，>10% 拉黑
4. owner 未放弃 / 有 mint/blacklist 权限 → 拒绝
5. 前 10 地址：只提示，不拦截
6. LP 未锁：只提示，不拦截
7. **仓位大小完全由用户决定**；系统只给容量/滑点参考，不设上限
7. 只有 1 个池子/1 条路由 → 仓位减半

## 建仓与继续追

- 三批：50% / 30% / 20%
- 第二批：24h 守住下沿 + FeeAPR >30%
- 第三批：突破上界回踩确认
- 加仓间隔 ≥6h；同一 token 24h 最多 2 次
- 不再追：出界 +3% 超 30 分钟、FeeAPR <15%、24h 被止损 2 次（拉黑 7 天）

## 止盈

| 触发 | 动作 |
|---|---|
| 区间位置 80% | 撤 30–50% |
| 出上界 +3% 持续 30 分钟 | 全撤锁 USDT |
| 未领手续费 ≥ 本金 20% | 领费 + 撤 30% |
| 7 天 FeeAPR <15% | 撤/重开 |

## 止损

| 触发 | 动作 | 级别 |
|---|---|---|
| NetPnL ≤ -10% | 撤 50% | P1 |
| NetPnL ≤ -18% | 全撤 | P0 |
| 出下界 -3% 持续 30 分钟 | 软止损 | P0 |
| 24h 跌 >25% 或 TVL -50% | 紧急全撤 | P0 |
| IL >10% | 减仓 50% | P1 |

暴跌顺序：先撤流动性，再分 3 批卖币（每批滑点 ≤5%，私有 RPC/MEV 保护）。

## 满手币应急

1. 查路由/税费
2. 有路由：3 批卖，每批 1/3，间隔 15 分钟
3. 无路由/税 >10%：认栽，不补仓
4. 禁止下跌中加仓摊平（除非预设最多 2 批 DCA）

## 状态机

```
candidate → approved → entering → in_range
in_range → near_upper → out_above → take_profit / exit
in_range → near_lower → out_below → soft_stop / hard_stop → exited
any → emergency_exit
exited → cooldown(6h) → candidate / blacklist(7d)
```

## 当前实现

- ✅ `ledger/ledger.py`：SQLite positions/snapshots/actions，每分钟写一次
- ✅ `policy/policy-watch.py`：NetPnL 软/硬止损、出区间 30 分钟 P0/P1 告警
- ✅ GSTOCK 已撤池（2026-10-21，tx `0x7599e4f6…`）
- ✅ `policy/pre-entry-check.py`：蜜罐/税/owner/黑名单/深度/滑点硬拦截；top10/LP 锁仓只提示并限仓
- ✅ `lp-analyze`：币种 → 全池对比/安全/区间/滑点
- ⏳ lpexec 预览/幂等/死手开关、ExitHelper、30 天回测（等 Opus 额度恢复继续）

## 参数

见 `/etc/lp-policy/policy.json`。

## 统一 CLI（服务器已安装 `lp`）

```bash
lp analyze PENGU --usd 50 --chain bsc   # 币种/池子分析
lp precheck PENGU --usd 50              # 入场前安全检查
lp status                               # 当前未关闭仓位
lp report --days 7                      # 周期报表
lp open --intent FILE --confirm HASH8   # 执行已预览 intent
lp close --nft 123 --ratio 0.5          # 预览撤池
```
