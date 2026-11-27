# 系统审核报告（2026-10-26）

## 测试

- Python: **279 passed**
- Node monitor: **15 passed**
- `compileall`: pipeline/policy/exec/scanner/watchlist/enrich/analyze/monitor 无语法错误

## 已完成

### 主进程

`pipeline.py`

```
候选 → enrichment → admission → playbook → cards → staging
```

- `demo` 完整候选:admit → B_no_swap → staged 1
- 缺 security/TVL/regime → observe + needs

### 策略

- `policy/lp_playbook.py`
- `docs/STRATEGY_PLAYBOOK.md`
- `policy/policy-executor.py` 自动 soft/hard stop

### 撤池后卖币

- `policy/post_exit_swap.py`
- `exec/clmm_quote.py`
- `exec/swap_router.py`
- `exec/approval_check.py` + `exec/approval_cache.py`
- `exec/quote_tokens.py`
- `exec/exec_metrics.py`

### 配置

- `policy/quote-tokens.json`
  - BSC USDT
  - Base USDC
  - X Layer USDG `0x4ae46a509f6b1d9056937ba4500cb143933d2dc8`
- `policy/post-exit-swap.example.json`

### Dry-run

WBNB → USDT:

- quote 739.928 USDT
- min_out 732.529 USDT
- path WBNB → USDC → USDT
- 未执行

## 新增验证

- `tests/test_policy_executor_post_exit.py`
  - mock 撤池前后余额差
  - 验证 `post_exit_swap` 计划写入 actions.details
  - 不广播

## 2026-10-27 补齐

- gas_guard + healthcheck 扩展
- BTW 2864636 monitor strategy
- soft_stop 撤一半函数/测试
- pipeline server 部署 + 30min timer
- healthcheck: gas、pipeline 新鲜度、executor timer

## 未完成/风险

1. `lp close` 只做 remove 预览;实际退出用 `lp exit`(已有 3 批 swap)
2. 授权缓存只做 preflight;`onchainos swap execute` 内部仍会查
3. 本地 CLMM 只覆盖区间内单池
4. 没有真实 swap 执行;只 dry-run
5. min_out 依赖报价,极端行情仍可能滑点
6. pipeline 还没在真实 scanner `latest.json` 上跑
7. 行情分类器仍低于基线,只能人工确认

## 结论

主进程、策略、监控、撤池后卖币链路已打通并有测试。
下一步不是继续加模块,是:

1. 用真实 scanner 输出跑 pipeline
2. 小额真实 swap dry-run → 极小资金
3. 记录失败率/滑点
4. 补 `lp close` 自动卖
