# 真实 swap 测试（2026-10-26）

## 账户

- Google 登录
- `0x30B2dbc73811079D0d3E0dD1f2b2fFFD1A15c866`
- `yudaoxu@gmail.com`

## 测试交易

卖出:

```
0.02 BNCB
```

买入:

```
USDT
```

报价:

```
quote_out = 0.109623040826820737 USDT
min_out   = 0.108526810418552528 USDT
impact    = 0.05%
path      = BNCB → BTCB → Cake → USDT
```

## 链上结果

- approval tx: `0xfe8338d7d5b89a87dd06ec40df6afed6f3f3d8af09be25e633acdf586cf4bb39`
- swap tx: `0xc8992ca7af95453783a5161984738b367239c4828ecba9d165c905de02eafa0b`
- status: `0x1`
- block: 129925620
- gas used: 494,910

## 到账

```
USDT: 1.929654 → 2.039274
增加: 0.109620 USDT
```

实际:

```
0.109620 USDT
vs quote 0.109623
滑点约 0
```

## Gas

```
BNB: 0.0005654 → 0.0005349
消耗: 0.0000306 BNB
约 $0.0227
```

## 余额

```
USDT 2.0393
BNB  0.0005349
BNCB 0.0028776
```

现货总值约 **$2.63**。

## LP

```
NFT 7702839
BNCB/WBNB
$9.81
未动
```

## 结论

- 真实签名/广播成功
- 报价 → min_out → swap → 回执全通
- 滑点 0
- 成本约 $0.0227 gas
- 测试没有动 LP

## 未覆盖

- 没有触发 policy-executor 的“撤池后余额差”分支
- 这次是现货 BNCB → USDT,不是 LP 撤池
- 但走了同一个 `execute_plan`/`onchainos swap execute` 链路

## 代码分支测试

`tests/test_policy_executor_post_exit.py`

- 模拟撤池前后余额差
- 触发 `post_exit_swap`
- 校验 `token_in`、`min_out`、写入 `actions.details`
- 不广播真实交易

Python 全量:**244 passed**
Node monitor:**15 passed**
