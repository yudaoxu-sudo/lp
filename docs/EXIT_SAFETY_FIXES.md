# 资金退出问题修复

## 范围

仅本机离线代码/测试/文档。未部署、未重启、未改线上配置、未登录/签名/授权/转账/交易。

## 根因 0:alert 被当成执行完成

### 问题

`policy-watch` 会写:

```
type=alert
reason=hard_stop
at>=since
```

原 `action_blocks` 只按:

```
position_id / reason / at
```

过滤，不看 `type`，所以**正常告警**会让 `build_plan.items=[]`，soft_stop 同样中招。

### 修复

`action_blocks` 真实 schema 只认:

```
type IN ('policy_exit','post_exit_swap')
```

`alert` 不再阻断执行。

兼容旧 schema：没有 `type` 列时退回旧查询。

### 回归

- `tests/test_action_blocks.py`
  - alert 不阻断
  - policy_exit 阻断

## 1. emergency_exit

### 问题

`policy-watch` 产生 `emergency_exit`，原 executor 只接 `soft_stop/hard_stop`，`items=[]`。

### 修复

`emergency_exit` 进入全撤分支:

```python
remove_amount(liquidity, "emergency_exit") == liquidity
```

`build_plan` 生成 full liquidity remove 项。

`policy-watch` 文案改为“紧急退出，全撤”。

### 回归

`tests/test_policy_emergency.py`:

- `liquidity_remove == liquidity_before`

## 2. swap 业务结果

### 问题

原 `execute_plan` 只按 `returncode` 统计:

```python
ok = sum(1 for r in results if r.get("returncode", 0) == 0)
```

runner 返回 `{ok:false,error:reverted}` 也会 `ok=1,failed=0`。

### 修复

`success / failed / unknown` 分类:

- `ok=false` / `error` → failed
- `ok=true` 但无 `txHash/data` → unknown
- 有 txHash 才核对 receipt
- receipt 失败 → failed
- receipt 缺失/异常 → unknown
- `balance_fn` 核对到账，低于 `min_out` → failed
- 缺失 tx hash + `receipt_fn` → unknown

`policy-executor` 生产路径传入:

```python
receipt_fn=receipt
balance_fn=erc20_balance
```

### 回归

`tests/test_post_exit_result.py`

## 3. 撤池成功、卖币失败

### 问题

撤池确认后 `execute_swap_plan` 返回 failed，仍写:

```
actions.level='success'
```

### 修复

拆成两条动作:

#### policy_exit

```
level=exit_confirmed
exit_tx
swap_status
```

#### post_exit_swap

```
level=success 或 needs_reconcile
swap_status
pending_swaps
exit_tx
swap tx（能解析时）
```

失败/未知时:

```
policy_exit: exit_confirmed
post_exit_swap: needs_reconcile
```

不会整体写成 success。

### 只读对账

```bash
python3 policy/policy-executor.py --reconcile
```

只列出 `needs_reconcile`，不执行、不重新撤池。

## 独立回归

脚本:

```
/Users/xuyufan/Documents/ChatGPT/lp/review/offline_exit_regressions.py
```

结果:

```
4 tests OK
```

## 项目回归

```bash
python3 -m pytest \
  tests/test_action_blocks.py \
  tests/test_policy_emergency.py \
  tests/test_post_exit_result.py \
  tests/test_policy_executor_post_exit.py \
  tests/test_policy_reconcile.py -q
```

```
14 passed
```

全量:

```bash
python3 -m pytest -q
```

```
262 passed
```

## 剩余边界

- `emergency_exit` 现在会全撤，但仍需人工/后续确认是否自动卖
- `needs_reconcile` 支持只读对账，没有自动恢复
- 不会为卖币失败再次撤池
- `pending_swaps` 只记录本次 token/amount，不卖无关存量
- 本轮没有真实链上复测
- 没有部署/重启/改线上配置

## 第二版审查补充

### A. 完整 stdout 先解析再截断

生产分支现在:

1. 保留完整 `raw_stdout` 的临时引用
2. 先用完整文本分类 + 提取 txHash
3. 只把 `raw_stdout[-2000:]` 放进 results 日志
4. `_business_status` 记录分类结果,最终不再解析截断文本

回归: `tests/test_exit_stream_review.py::test_long_stdout_parses_full_before_truncate`

### B. 到账查询失败必须 unknown

`balance_fn` 配置后:

- `before_out` 查询抛错 → `receipt_error=before_balance:...`
- `after_out` 查询抛错 → `receipt_error=after_balance:...`
- 任一失败 → `unknown`
- 不因为 receipt=0x1 就写 success
- 不自动重播

回归: `tests/test_exit_stream_review.py::test_balance_before_error_is_not_success`

### C. reconcile 字段分离

`reconcile_rows` 现在输出:

```
exit_tx        ← details.exit_tx(撤池 tx)
swap_tx_hash   ← post_exit_swap 行的 tx_hash(卖币 tx)
swap_status
pending_swaps
```

不再把 `row.tx_hash` 一律当 `exit_tx`。

回归: `tests/test_exit_stream_review.py::test_reconcile_separates_exit_and_swap_tx`

### D. 混合腿

`swap_evidence_and_pending` + executor:

- 成功腿:保留 `tx_hash` / `received`
- 失败/未知/拒绝腿:进 `pending_swaps`
- 只要有 refused/failed/unknown,整体 `swap_status` 不为 success
- 成功腿不会再进 pending,避免人工恢复重复卖

回归:

- `tests/test_mixed_swap_evidence.py`
- `tests/test_mixed_executor_legs.py`

### E. emergency_exit 说明

当前:

```
emergency_exit → full liquidity removal
```

自动 post-exit sell 仍按配置执行。

**仍未实现:独立 3 批紧急卖出、独立紧急授权/人工二次确认。**

不把“授权缺失”写成既成事实；只说明当前是 full removal 分支。

## 第二版测试结果

```bash
python3 -m pytest -q
```

```
268 passed
```

独立脚本:

```
4 tests OK
```

## 第三版补充:receipt 成功后余额/报价/planner 中断

### 问题

撤池 receipt 已 `0x1`,紧接着 `after0/after1` 的 `erc20_balance` 抛 RPC timeout:

- `execute` 直接退出
- `actions` 仍是 `level=pending, phase=broadcast`
- `--reconcile` 空
- 实际撤池已成功,但待对账看不到

### 修复

撤池 receipt 成功后**立即**:

```
UPDATE actions SET level='exit_confirmed'
details.exit_tx = tx
details.token0/token1/owner
details.before_balances
```

之后余额差、quote、planner、approval、swap 任一步异常:

- 写 `post_exit_swap` 行
- `level=needs_reconcile`
- `swap_status=unknown`
- `amounts_confirmed=false`
- 保留 `exit_tx`、token0/token1、owner、before_balances、error
- 数量无法确认时标 `unknown`,不猜
- 不自动重播
- 不再撤池

### 回执未知

`receipt(tx)` 本身失败时:

```
level=pending
details.phase=broadcast
details.error
```

`reconcile_rows` 会列出:

```
status=broadcast_unknown
exit_tx
```

### 只读对账

`reconcile_rows` 现在列:

- `needs_reconcile`
- `pending` / `broadcast_unknown`
- 分离 `exit_tx` / `swap_tx_hash`
- `amounts_confirmed`
- `before_balances`
- `error`

### 回归

- `tests/test_receipt_balance_interrupt.py`
  - receipt 成功后余额 RPC 失败
  - planner/quote 异常
  - broadcast unknown 入 reconcile

## 第三版测试

```bash
python3 -m pytest -q
```

```
274 passed
```

## P0 审计修复:exit_confirmed 孤行

问题:

```
receipt 0x1
→ policy_exit level=exit_confirmed 已提交
→ 进程在写 post_exit_swap 行之前终止
→ reconcile_rows 只查 needs_reconcile/pending/broadcast/reserved
→ 该行不可见
```

修复:

- `reconcile_rows` 纳入 `level='exit_confirmed'`
- 建立已有 `post_exit_swap` 的 `(position_id, exit_tx)` 覆盖集合
- 没有对应卖币行的 `exit_confirmed` 标:

```
status = exit_confirmed_unknown
```

- 输出保留:
  - `action_id`
  - `position_id`
  - `exit_tx`
  - `token0/token1`
  - `owner`
  - `before_balances`
  - `error`
  - `pending_swaps`
- 有对应 `post_exit_swap` 行则不重复列
- 不自动重播、不再次撤池

回归:

- `tests/test_reconcile_orphan_exit.py`
  - 孤行可见
  - 已有 post 行不误报

## 最终测试

```bash
python3 -m pytest -q
```

```
279 passed
```
