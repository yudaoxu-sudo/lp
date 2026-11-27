# 上线状态（2026-10-28）

## 已部署

- 服务器: `root@159.138.146.37`
- release:
  - `release/lp-exit-20261028.tar.gz`
  - sha256 `2349eb97f34bf929b302ad62070c3c3d70c5cf1a033e855ed130791472b7b9e7`
- 部署时间: 2026-10-28 19:58 CST
- 备份 ts: `1793188665`
- ledger online backup: `integrity_check ok`
- 服务:
  - `lp-policy-executor.timer: active`
  - `lp-monitor@7702839: active`
  - `lp-monitor@2864636: active`
  - `lp-pipeline.timer: active`
- 配置:
  - `post-exit-swap.json`: `enabled=true`, `execute=true`
- dry-run:
  - `items: []`
  - `blocked: []`
  - `manual_required: false`
- reconcile:
  - `pending: []`

## 哈希核对

本地与服务器一致:

- `policy-executor.py`
- `policy-watch.py`
- `post_exit_swap.py`
- `exec/swap_router.py`
- `exec/approval_check.py`

## 当前仓位

- `BNCB/WBNB` 7702839: `in_range`, 约 $9.8; 未触发
- `BTW` 2864636: `out_above`, monitor only; 不在 executor BINDINGS
- 2846725 / 7688824: closed

## 测试

- Python: 279 passed
- 独立 claim: 3/3
- 原退出: 4/4

## 仍未实现

- emergency_exit 独立 3 批卖出
- `needs_reconcile` 自动恢复
- 多主机共享 SQLite
- 真实链上重测本轮改动

## 回滚

使用备份 ts `1793188665`；普通代码回滚不恢复 ledger.db，数据库恢复需单独授权。
