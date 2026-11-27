# 部署清单（离线准备，尚未部署）

## 0. 原则

- 本轮只改本机离线文档/代码/测试
- 不执行下面的部署命令
- 换文件前暂停自动执行 timer，等当前 oneshot 自然结束
- 预检查只用 `--dry-run`，禁止用 `--auto` 做“预检查”
- 普通代码回滚**不得恢复旧 ledger.db**
- 数据库备份只用于独立灾难恢复；恢复数据库需要另行方案和授权，不属于普通代码回滚

## 1. 文件与依赖

### 代码（必需）

部署路径以服务器实际路径为准；源码对应本仓库文件。

- `/opt/lp-policy/policy-executor.py` ← `policy/policy-executor.py`
- `/opt/lp-policy/policy-watch.py` ← `policy/policy-watch.py`
- `/opt/lp-policy/post_exit_swap.py` ← `policy/post_exit_swap.py`
- `/opt/lp-policy/exec/clmm_quote.py`
- `/opt/lp-policy/exec/swap_router.py`
- `/opt/lp-policy/exec/approval_check.py`
- `/opt/lp-policy/exec/approval_cache.py`
- `/opt/lp-policy/exec/quote_tokens.py`
- `/opt/lp-policy/exec/exec_metrics.py`

本次改动包含 `policy-watch.py`，必须和 executor 一起备份、一起回滚。

### 配置

- `/etc/lp-policy/post-exit-swap.json`
- `/etc/lp-monitor/7702839.json`
- `/etc/lp-monitor/2864636.json`
- `/etc/systemd/system/lp-policy-executor.service`
- `/etc/systemd/system/lp-policy-executor.timer`
- `/etc/systemd/system/lp-pipeline.service`
- `/etc/systemd/system/lp-pipeline.timer`
- `/opt/lp-scripts/healthcheck.sh`

timer 如果本次需要修改，必须纳入备份和回滚。

### 依赖

- Python 3（stdlib：sqlite3/json/urllib）
- `onchainos` CLI（TEE 会话）
- BSC RPC
- Telegram bot token/chat id
- `/opt/lp-analyze/watchlist`（pipeline stage）
- SQLite ledger `/var/lib/lp-ledger/ledger.db`
- actions 表 `type` 列；旧 schema 无 type 会退回旧过滤

## 2. 备份

### 2.1 代码/配置/unit

必需文件逐个备份。任一步失败立即停止，不使用 `|| true` 吞掉失败：

```bash
set -euo pipefail
ts=$(date +%s)
printf '%s\n' "$ts" | tee /root/lp-deploy-backup-ts

cp -a /opt/lp-policy/policy-executor.py "/opt/lp-policy/policy-executor.py.bak-$ts"
cp -a /opt/lp-policy/policy-watch.py "/opt/lp-policy/policy-watch.py.bak-$ts"
cp -a /opt/lp-policy/post_exit_swap.py "/opt/lp-policy/post_exit_swap.py.bak-$ts"
cp -a /opt/lp-policy/exec "/opt/lp-policy/exec.bak-$ts"
cp -a /etc/lp-policy/post-exit-swap.json "/etc/lp-policy/post-exit-swap.json.bak-$ts"
cp -a /etc/lp-monitor/7702839.json "/etc/lp-monitor/7702839.json.bak-$ts"
cp -a /etc/lp-monitor/2864636.json "/etc/lp-monitor/2864636.json.bak-$ts"
cp -a /etc/systemd/system/lp-policy-executor.service "/etc/systemd/system/lp-policy-executor.service.bak-$ts"
cp -a /etc/systemd/system/lp-policy-executor.timer "/etc/systemd/system/lp-policy-executor.timer.bak-$ts"
cp -a /etc/systemd/system/lp-pipeline.service "/etc/systemd/system/lp-pipeline.service.bak-$ts"
cp -a /etc/systemd/system/lp-pipeline.timer "/etc/systemd/system/lp-pipeline.timer.bak-$ts"
cp -a /opt/lp-scripts/healthcheck.sh "/opt/lp-scripts/healthcheck.sh.bak-$ts"
```

逐项核对备份存在；不存在就停止：

```bash
set -euo pipefail
ts=$(cat /root/lp-deploy-backup-ts)
test -n "$ts"
for f in \
  /opt/lp-policy/policy-executor.py \
  /opt/lp-policy/policy-watch.py \
  /opt/lp-policy/post_exit_swap.py \
  /opt/lp-policy/exec \
  /etc/lp-policy/post-exit-swap.json \
  /etc/lp-monitor/7702839.json \
  /etc/lp-monitor/2864636.json \
  /etc/systemd/system/lp-policy-executor.service \
  /etc/systemd/system/lp-policy-executor.timer \
  /etc/systemd/system/lp-pipeline.service \
  /etc/systemd/system/lp-pipeline.timer \
  /opt/lp-scripts/healthcheck.sh
do
  test -e "$f.bak-$ts"
done
```

可选文件如果实际不存在，明确记录“不存在”，不要用 `|| true`，也不要用同一个 `ts` 伪造：

```bash
# 记录实际状态；不存在不是失败，但必须有记录
for f in /opt/lp-policy/post_exit_swap.py /etc/lp-policy/post-exit-swap.json; do
  if [ -e "$f.bak-$ts" ]; then
    echo "PRESENT $f.bak-$ts"
  else
    echo "NOT_PRESENT $f.bak-$ts"
  fi
done
```

实际使用前：

- 所有路径使用已记录的同一个 `/root/lp-deploy-backup-ts`
- 不混用不同 `ts`
- 不得留下未替换的 `<ts>` 占位
- 备份缺失就不要继续替换/回滚

### 2.2 ledger.db 一致性备份

ledger 正被多个服务写入，**不得直接 `cp`**。

使用 SQLite online backup API 或 `.backup` 命令，不改 journal 模式，不停止其它业务：

```bash
set -euo pipefail
ts=$(cat /root/lp-deploy-backup-ts)
test -n "$ts"
sqlite3 /var/lib/lp-ledger/ledger.db ".backup '/var/lib/lp-ledger/ledger.db.bak-$ts'"
```

或：

```bash
set -euo pipefail
ts=$(cat /root/lp-deploy-backup-ts)
test -n "$ts"
python3 - "$ts" <<'PY'
import sqlite3, sys
ts = sys.argv[1]
src = sqlite3.connect('/var/lib/lp-ledger/ledger.db')
dst = sqlite3.connect('/var/lib/lp-ledger/ledger.db.bak-' + ts)
with dst:
    src.backup(dst)
dst.close()
src.close()
PY
```

验证备份：

```bash
set -euo pipefail
ts=$(cat /root/lp-deploy-backup-ts)
test -e "/var/lib/lp-ledger/ledger.db.bak-$ts"
sqlite3 "/var/lib/lp-ledger/ledger.db.bak-$ts" "PRAGMA integrity_check;"
```

数据库备份用途：

- 仅用于独立灾难恢复
- **不属于普通代码回滚**
- 普通代码回滚恢复旧代码/配置，但不恢复旧 `ledger.db`
- 任何数据库恢复都必须单独评估、单独授权，避免覆盖备份后新增的 actions/交易事实、破坏去重与对账

## 3. 冻结与替换

### 3.1 暂停 timer，不 stop oneshot

只暂停自动调度：

```bash
systemctl stop lp-policy-executor.timer
```

不要 `systemctl stop lp-policy-executor.service`，这会终止在途 CLI/回执等待。

### 3.2 等当前 oneshot 自然结束

```bash
systemctl show -p MainPID --value lp-policy-executor.service
systemctl is-active lp-policy-executor.service
```

要求：

- `MainPID=0`
- `is-active` 为 `inactive` 或 `failed`
- 不是 `activating`、不是仍有子进程

维护窗口内阻止手动执行：

- 不运行 `--auto`
- 不运行 `--once --confirm`
- 可使用现有维护标记机制（如有）阻止 healthcheck 自愈；不要为此新增自动重试

### 3.3 超时/unknown 处理

如果等待超时，或 `actions` 出现 `unknown` / `broadcast_unknown` / `claimed_unknown`：

1. 停止本次维护流程
2. 先跑只读对账
3. 核对 tx/余额
4. **不要自动 kill**
5. **不要自动重播**

替换文件只能在确认 `MainPID=0` 且 inactive 后进行。

## 4. 回滚

### 4.1 先关闭自动卖

```bash
python3 - <<'PY'
import json
p = '/etc/lp-policy/post-exit-swap.json'
d = json.load(open(p))
d['enabled'] = False
d['execute'] = False
open(p, 'w').write(json.dumps(d, indent=2))
PY
```

### 4.2 恢复代码/配置/unit

```bash
set -euo pipefail
ts=$(cat /root/lp-deploy-backup-ts)
test -n "$ts"

# 1) 先暂停 timer；不要 stop executor.service
systemctl stop lp-policy-executor.timer

# 2) 确认当前 oneshot 已自然结束
pid=$(systemctl show -p MainPID --value lp-policy-executor.service)
state_rc=0
state=$(systemctl is-active lp-policy-executor.service) || state_rc=$?
# inactive/failed 的返回码通常为 3，必须由下方状态校验处理。
case "$state_rc" in
  0|3) ;;
  *) echo "refuse: unable to read executor state (rc=$state_rc)"; exit 1 ;;
esac
[ "$pid" = "0" ] || { echo "refuse: executor MainPID=$pid"; exit 1; }
[ "$state" = "inactive" ] || [ "$state" = "failed" ] || { echo "refuse: state=$state"; exit 1; }

# 3) 逐项核对备份存在
for f in \
  /opt/lp-policy/policy-executor.py \
  /opt/lp-policy/policy-watch.py \
  /opt/lp-policy/post_exit_swap.py \
  /opt/lp-policy/exec \
  /etc/lp-policy/post-exit-swap.json \
  /etc/lp-monitor/7702839.json \
  /etc/lp-monitor/2864636.json \
  /etc/systemd/system/lp-policy-executor.service \
  /etc/systemd/system/lp-policy-executor.timer \
  /etc/systemd/system/lp-pipeline.service \
  /etc/systemd/system/lp-pipeline.timer \
  /opt/lp-scripts/healthcheck.sh
do
  test -e "$f.bak-$ts"
done

# 4) exec 目录：先移开当前目录，避免 cp 嵌套成 exec/exec.bak-*
test ! -e "/opt/lp-policy/exec.current-$ts"
if [ -e /opt/lp-policy/exec ]; then
  mv /opt/lp-policy/exec "/opt/lp-policy/exec.current-$ts"
fi
cp -a "/opt/lp-policy/exec.bak-$ts" /opt/lp-policy/exec
test -f /opt/lp-policy/exec/swap_router.py

# 5) 普通文件
cp -a "/opt/lp-policy/policy-executor.py.bak-$ts" /opt/lp-policy/policy-executor.py
cp -a "/opt/lp-policy/policy-watch.py.bak-$ts" /opt/lp-policy/policy-watch.py
cp -a "/opt/lp-policy/post_exit_swap.py.bak-$ts" /opt/lp-policy/post_exit_swap.py
cp -a "/etc/lp-policy/post-exit-swap.json.bak-$ts" /etc/lp-policy/post-exit-swap.json
cp -a "/etc/lp-monitor/7702839.json.bak-$ts" /etc/lp-monitor/7702839.json
cp -a "/etc/lp-monitor/2864636.json.bak-$ts" /etc/lp-monitor/2864636.json
cp -a "/etc/systemd/system/lp-policy-executor.service.bak-$ts" /etc/systemd/system/lp-policy-executor.service
cp -a "/etc/systemd/system/lp-policy-executor.timer.bak-$ts" /etc/systemd/system/lp-policy-executor.timer
cp -a "/etc/systemd/system/lp-pipeline.service.bak-$ts" /etc/systemd/system/lp-pipeline.service
cp -a "/etc/systemd/system/lp-pipeline.timer.bak-$ts" /etc/systemd/system/lp-pipeline.timer
cp -a "/opt/lp-scripts/healthcheck.sh.bak-$ts" /opt/lp-scripts/healthcheck.sh

# 6) 恢复配置后强制关闭自动卖
python3 - <<'PY'
import json
p = '/etc/lp-policy/post-exit-swap.json'
d = json.load(open(p))
d['enabled'] = False
d['execute'] = False
open(p, 'w').write(json.dumps(d, indent=2))
PY
python3 - <<'PY'
import json
d = json.load(open('/etc/lp-policy/post-exit-swap.json'))
assert d.get('enabled') is False and d.get('execute') is False
PY

systemctl daemon-reload
systemctl restart lp-monitor@7702839 lp-monitor@2864636

# 7) 普通故障回滚结束：timer 保持暂停
if systemctl is-active --quiet lp-policy-executor.timer; then
  echo "refuse: timer should stay stopped after rollback"
  exit 1
fi
```

`exec` 复制失败时，当前目录仍保留为 `exec.current-$ts`。不要直接删除：

```text
mv /opt/lp-policy/exec /opt/lp-policy/exec.failed-$ts
mv /opt/lp-policy/exec.current-$ts /opt/lp-policy/exec
```

不要用 `rm -rf` 清目录。

### 4.3 不自动恢复执行

普通故障回滚后：

- `executor.timer` 保持暂停
- `post-exit-swap.json` 保持 `enabled=false`、`execute=false`
- 不自动恢复交易

只有在以下全部完成后，才允许另行走授权流程开启 timer：

1. 恢复后 fresh `--dry-run`
2. `--reconcile` 人工核对
3. 明确恢复执行授权

本节不提供自动开启 timer 的命令。

### 4.4 不恢复 ledger.db

普通代码回滚**不要**执行：

```text
cp ledger.db.bak-* ledger.db
```

原因：

- 备份后新增的 actions/交易事实会被覆盖
- 去重和 `--reconcile` 会被破坏
- 数据库恢复需要独立方案和授权

回滚后保留 actions 表；`--reconcile` 仍可查历史中断。

## 5. 当前仓位（离线不能断言不触发）

历史约 $9.8、区间内**不足以断言不会立即触发**。部署前必须核对：

- `value.json` 的 `at` 是否新鲜（建议 < 5 分钟）
- `state.json` 的 `last_success_at`
- `policy_state` 的 state/since
- 当前 NetPnL / 出界 / TVL
- threshold 证据

离线状态：

| 仓位 | 离线结论 |
|---|---|
| BNCB/WBNB 7702839 | **待核对**：历史约 $9.8；必须用新鲜快照 + policy_state + 阈值确认 |
| BTW 2864636 | **待核对**：monitor only，不在 executor BINDINGS |
| NVDAx-USDG #60791 | 不在本 BSC executor 范围 |

## 6. 预检查（只读）

```bash
python3 /opt/lp-policy/policy-executor.py --dry-run
```

禁止用 `--auto` 做预检查。

必须逐项复核：

- `items` 是否为空
- `blocked` 是否有条目
- 每个 item 的 state / liquidity / token / owner
- `confirm` 只作为本次 dry-run 计划标识，不执行

## 7. 上线验收

1. `systemctl is-active lp-policy-executor.timer lp-monitor@7702839 lp-monitor@2864636`
2. `--reconcile` 只读输出；如有 `claimed_unknown` / `broadcast_unknown` / `exit_confirmed_unknown` / `needs_reconcile` 先处理
3. `healthcheck.sh` 无 gas/pipeline/executor 问题
4. `/var/log/lp-pipeline/latest/cards.json` 1 小时内更新
5. 观察 24h：无重复 policy_exit；无未知卖出；gas 不低于 0.0002 BNB
6. 任何未知：不自动重播，先对账

## 8. 本轮状态

- 未部署
- 未重启
- 未改线上配置
- 未登录/签名/授权/转账/交易
