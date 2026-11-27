# 实盘 dry-run 报告（2026-10-26）

## 1. 真实 scanner

第一次:

- 扫描 80 池
- qualified 7
- top: X Layer USDC、Solana LAUNCH/REMUS/STONK、X Layer FAB

第二次:

- 扫描 40 池
- qualified 2
- ETH EVMZONE、PEPINA
- errors: robinhood/arc HTTP 429

## 2. 真实 pipeline

第一次 top5:

```
count 5
admit 0
observe 5
```

原因:

- X Layer USDC 是 64 位 V4 poolId,coverage 不支持
- Solana 顶级池 coverage 抓取失败
- 全部缺 fee/regime

第二次 ETH:

```
count 2
admit 0
observe 2
```

- EVMZONE coverage 0.1414,低于 50%
- PEPINA coverage 限流后为空
- fee 字段 scanner 未给
- 结论:不硬放行

## 3. 撤池卖币 dry-run

WBNB → USDT:

```
quote 739.928 USDT
min_out 732.529 USDT
path WBNB → USDC → USDT
impact -0.04%
```

未执行。

## 4. 真实 swap 阻塞

`onchainos wallet status`:

```
loggedIn: false
```

`baw` 未安装/无会话。

所以现在不能签名真实 swap。
不是代码问题,是钱包登录/会话问题。

## 5. 测试

- Python: 243 passed
- Node monitor: 15 passed
- compileall: 无错误

## 6. 结论

1. scanner + pipeline 真实跑通,但候选全部 observe
2. 原因:V4/coverage/fee,不是 admission 误杀
3. 撤池卖币 dry-run 通过
4. 真实 swap 需要登录钱包
5. 不应该放量

## 7. 待办

- scanner 增加 V4/42 位 pool 过滤
- fee 缺失时用 pool API 补
- coverage 429 重试/缓存(已加,仍需观察)
- 登录 onchainos 后做极小 swap
