# 候选池 v2：资产无关的 LP 准入

## 目标

不限定币种/资产类别，只筛“有高收益源、能退出、适合某策略”的池。

覆盖：

- meme / 妖币
- alpha / 山寨
- X Layer 美股 LP
- 主流币
- 平台激励池

交易赛按交易量发奖，不属于 LP 收益，单独处理。

## 收益口径

```
净收益 =
  手续费 APR
+ 平台奖励 APR（打折后）
+ 价格趋势收益
- 无常损失
- 滑点/gas/MEV
- 奖励 token 贬值/锁仓/不到账
```

奖励不能直接当现金：

- `usd`：按面值
- `token`：默认 50% 折扣；锁仓 >30 天再打 5 折
- `points`：不计入 USD APR，只提示
- 到期 <7 天：5 折
- 已过期：拒绝

## 候选字段

```json
{
  "chain": "x-layer",
  "symbol": "AAPLx",
  "contract": "0x...",
  "pool": "0x...",
  "category": "stock",
  "quote_symbol": "USDC",
  "age_hours": 48,
  "liquidity_usd": 500000,
  "volume_24h": 250000,
  "fee": 0.003,
  "fee_source": "pool_fee",
  "coverage_15m": 0.92,
  "pool_verified": true,
  "exit_slippage_pct": 2.0,
  "security": {
    "is_honeypot": false,
    "cannot_sell_all": false,
    "buy_tax_pct": 0,
    "sell_tax_pct": 0,
    "owner_renounced": true,
    "is_mintable": false,
    "can_take_back_ownership": false,
    "hidden_owner": false,
    "owner_change_balance": false,
    "slippage_modifiable": false,
    "transfer_pausable": false,
    "is_blacklisted": false,
    "is_open_source": true,
    "is_proxy": false,
    "lp_locked_pct": 0
  },
  "reward": {
    "apr_pct": 40,
    "type": "usd",
    "token": "",
    "expiry_days": 30,
    "lock_days": 0
  },
  "regime": "up",
  "market_hours": "us_equity",
  "market_open": true
}
```

## 四层准入

### 第一层：安全/结构硬门槛

任一失败直接拒绝：

- 蜜罐、不能全卖
- 买卖税 >5%（>10% 拉黑）
- owner 未放弃
- 可增发、可收回 owner、隐藏 owner、owner 可改余额、税率可改、可暂停转账
- 黑名单功能
- 未开源
- 主池未核实
- 退出滑点 >5%
- TVL = 0
- 安全数据缺失（fail-closed）

### 第二层：可交易性

- TVL、24h 成交、退出滑点
- 15m coverage
- 池龄分层：

| 池龄 | 处理 |
|---|---|
| <1h | 只观察 |
| 1–6h | 只观察 |
| 6h–7d | 新池快通道，小仓 |
| 7–14d | 独立观察层 |
| ≥14d | 成熟池 |

### 第三层：收益质量

- `fee_apr = fee × turnover × 365 × 100`
- `reward_apr` 按奖励规则打折
- 换手只分 band，不直接拒绝：

| 换手 | band | 处理 |
|---|---|---|
| <1 | low | 提示 |
| 1–10 | normal | 中性 |
| 10–50 | active | 正常 |
| 50–200 | high | 标记 |
| >200 | extreme | 标记，不自动拒绝 |

真实换手质量后续用钱包数、独立买卖家、买卖金额比、价格冲击、active liquidity 补。

### 第四层：策略适配

| 行情 | 策略 |
|---|---|
| pump / up | B_no_swap（优先） |
| chop | CJ |
| down / slow | no_lp |

不强制每个池都做；`observe` 和 `reject` 是正式结果。

## 决策

- `admit`：可进 watchlist
- `observe`：数据不足/新池/评分低/链只观察
- `reject`：安全、行情、滑点、奖励过期等硬失败

## 仓位

**不设仓位上限。**

`position_cap` 永远为 `null`。仓位由用户决定。

系统只给：

- 退出滑点
- 有效流动性
- 最大可承受损失
- 同 token/叙事相关性提示

止损必选。

## 美股 LP（X Layer）

- `category=stock`
- `chain` 必须是 `x-layer` / `x_layer`
- `market_hours=us_equity`
- 休市时 `observe`
- 开盘跳空、oracle 偏离、休市流动性单独提示

## 模块

`policy/candidate_admit.py`

纯函数，不联网、不交易。测试：`tests/test_candidate_admit.py`。

```bash
python3 policy/candidate_admit.py candidate.json
```

## 扫描输出

`scanner/scan.mjs` 的 `latest.json` 增加：

- `pool_full` / `contract` / `quote_contract`
- `quote_symbol`
- `fee`（小数）
- `category_hint` / `coverage_15m` / `reward` / `security`（扫描阶段为空）

扫描阶段不伪造 `security`、`coverage`、`regime`；这些由后续 enrichment 补。

## 只读管线

`scanner/admit_candidates.py`：

```bash
python3 scanner/admit_candidates.py \
  --input /var/log/lp-scan/latest.json \
  --output /var/log/lp-scan/admitted.json \
  --dry-run
```

- 缺字段 → `observe` + `needs_*`，不误判 `reject`
- 字段齐全 → 调 `candidate_admit.assess`
- 只写 `admitted.json`，不写 watchlist、不下单
- `position_cap` 永远 `null`

## 还没接

- 真实 security enrichment（GoPlus/RugCheck）
- 15m coverage enrichment
- point-in-time regime 分类
- admitted.json → watchlist staging

## Enrichment

扫描只给快照；准入前补三件事：

### 1. 安全

- EVM：GoPlus（含 X Layer chain id 196）
- Solana：RugCheck summary
- 字段缺失 → `security=None`，准入层 fail-closed
- 不把 RugCheck 没有的字段伪造成 GoPlus 结论

模块：`enrich/security.py`

### 2. 15m 覆盖率

- GeckoTerminal OHLCV
- expected 按连续窗口算
- 返回 `observed/expected/coverage/first_ts/last_ts/missing`
- 不插值

模块：`enrich/coverage.py`

### 3. Point-in-time 行情

- 1h bars，最近 7 天
- 7d 收益 + 实现波动 + 方向性效率
- 输出 `pump/up/chop/down/slow` + `confidence`
- 只用当前及以前数据，`point_in_time=True`

模块：`enrich/regime.py`

### 管线

```bash
python3 scanner/enrich_candidates.py \
  --input /var/log/lp-scan/latest.json \
  --output /var/log/lp-scan/enriched.json \
  --admit \
  --dry-run
```

- `enriched.json`：补安全/覆盖/行情
- `--admit`：同时输出 `admitted.json`
- 仍然不写 watchlist、不下单

### 4. category

`enrich/category.py`

优先级：

1. 显式 `category`
2. `is_stock` / `asset_class=stock`
3. X Layer + 股票 symbol/name hint
4. stable/major
5. 显式 incentive
6. 池龄 <30 天或换手 ≥10 → meme
7. 其余 → alpha

返回 `category` + `confidence` + `reasons`；不把同名币直接当股票。

### 5. exit_slippage

`enrich/slippage.py`

- 参考仓位默认 $100
- 同时给 $100 / $1k / $10k 的估计
- 只作容量参考，**不是仓位上限**
- 准入层用参考滑点做硬门槛

### 6. reward

`enrich/rewards.py`

- 只接受 `usd / token / points`
- 统一 `apr_pct / token / expiry_days / lock_days / source_url`
- points 保留但不折算 USD
- 真假/到账由人工或平台 API 核验

## Watchlist staging（只读）

`watchlist/stage_admitted.py`

```bash
python3 watchlist/stage_admitted.py \
  --input /var/log/lp-scan/admitted.json \
  --output /var/lib/lp-watch/staging.json \
  --ttl-days 7 \
  --dry-run
```

- 只收 `decision=admit`
- 校验 EVM/base58 地址
- 同链同 pool 去重
- 写 `staged_at` / `expires_at`
- `position_cap` 永远 `null`
- **不写 watchlist/config.json，不下单**

enrichment CLI 可串起来：

```bash
python3 scanner/enrich_candidates.py \
  --input /var/log/lp-scan/latest.json \
  --output /var/log/lp-scan/enriched.json \
  --admit --stage --dry-run
```

## Walk-forward 验证

`enrich/walkforward.py`：

```bash
python3 enrich/walkforward.py \
  --dir /tmp/solana_normalized \
  --step-hours 6 \
  --horizon-days 7 \
  --out /tmp/wf_solana.json
```

验证口径：

- 分类只用 `<= 当前 bar` 的数据
- forward return 只用于评估
- 按时间切 train 60% / validation 20% / test 20%
- 报告 confusion、per-class precision/recall、majority baseline、balanced accuracy

本地结果（Solana 26 池，22,345 个样本）：

| 指标 | 值 |
|---|---:|
| accuracy | 38.6% |
| majority baseline | 48.8% |
| balanced accuracy | 26.7% |
| pump precision | 16.9% |
| up precision | 12.4% |
| chop precision | 57.7% |

Base 21 池 accuracy 28.8%。

结论：**当前简单分类器低于多数类基线，不能单独用于自动策略路由。**
只能作为特征/提示；下一步要么加特征，要么改成“状态确认”而不是“预测未来”。

## 真实 API 联调

已验证：

- GeckoTerminal：Solana BONK 池 15m，1344/1344，coverage 1.0
- GoPlus：BSC 合约正常返回
- RugCheck：Solana BONK 正常返回

失败/缺字段仍然 fail-closed，不伪造安全结论。

## Staging 审批流

```bash
# 查看
python3 watchlist/approve_staged.py --list

# 批准
python3 watchlist/approve_staged.py \
  --approve <POOL> \
  --confirm <sha256(chain:pool)[:8]>

# 拒绝
python3 watchlist/approve_staged.py \
  --reject <POOL> \
  --confirm <sha256(chain:pool)[:8]>
```

- 默认只读
- 批准需要 confirm
- 过期 staging 不能批准
- 同链同 pool 不能重复
- 写入 config 后从 staging 移除
- 不交易、不签名

## 多信号状态确认

`enrich/state.py`

在 7d 方向之外，加：

- 方向性效率
- 成交量趋势
- 30d 位置（features 里保留）
- 输出 `confirmed / weak / conflict`

真实数据分布（Solana 26 池，6h 采样）：

| 状态 | 数量 |
|---|---:|
| chop confirmed | 10,764 |
| down conflict | 4,317 |
| up conflict | 2,706 |
| down weak | 2,600 |
| pump weak | 824 |
| pump confirmed | 78 |
| up confirmed | 1 |

说明：**趋势信号大多不确认，chop 占绝对多数。** 这和 walk-forward 结果一致。

因此：

- 默认 `require_state_confirmation=false`：只警告，不硬卡
- 严格模式才把 weak/conflict 改成 observe
- 不把 `strategy_hint` 当自动下单指令

## 结论

当前分类器只能做“状态提示”，不能做自动路由。
下一步需要更多信号（钱包流、active liquidity、买卖不平衡），而不是继续调阈值。
