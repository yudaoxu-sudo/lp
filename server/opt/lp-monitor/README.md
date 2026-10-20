# BSC LP 只读监控：NFT #2846725

独立 Node.js 进程部署在 `159.138.146.37`，由 systemd 管理。只使用 `eth_chainId`、`eth_blockNumber`、`eth_getBlockByNumber`、`eth_call`；没有钱包、私钥、签名或交易广播代码。

## 安装

本次服务器执行的安装命令：

```bash
cd /root/lp-monitor-deploy
chmod 700 install.sh
./install.sh
```

从本地重建一台未安装的服务器时，上传本目录的 `monitor.mjs`、`monitor.test.mjs`、`package.json`、`package-lock.json`、`config.json`、`lp-monitor.service` 和 `install.sh` 后执行以上命令。安装器会拒绝覆盖已有配置或试运行状态，不会意外重置 24 小时计时。

## 一致性及价格

每 60 秒执行一轮，三个 HTTPS RPC 各自验证 chainId=56。取第二高的已验证链头减 3 块，所有合约读取固定此高度；比较区块 hash、ownerOf、完整 positions、factory、getPool、完整 slot0 和两个代币 decimals 的原始 ABI 返回。至少两个来源完全一致才更新 `last_success_at`。拒绝超过 120 秒的陈旧区块、未来超过 30 秒的区块、错误链以及无法形成两票的快照。单个 RPC 故障时，另外两个可继续形成 quorum。

使用 ethers ABI 将 slot0.tick、tickLower、tickUpper 解码为有符号 int24。实际价格使用 `(sqrtPriceX96 / 2^96)^2 * 10^(decimals0-decimals1)`，单位为 token1/token0；同时记录反向报价。区间价格由 tick 换算。

“接近边界 10%”固定解释为**完整 tick 区间宽度的 10%**，不是现价距边界的 10%，也不是线性价格区间宽度的 10%。区间遵循 Uniswap `[tickLower, tickUpper)`，在区间内按距下/上边界的 tick 距离判断，恰好 10% 计入 near。五种状态：inside、near_lower、near_upper、below、above。

## 静默与告警

所有轮次写本地 JSONL 审计日志；普通成功样本不输出到 stdout，不触发 webhook。首次有效状态输出一次基线事件，此后只在状态/头寸变化、进入 near、越界、累计价格变化至少 5%、连续三轮失败、已告警故障恢复时输出。达到第三次失败只报一次，持续失败不重复；恢复只在重新获得两票后输出。

5% 以首次成功价格/最近一次价格变动告警价格为基准，不随每轮小幅变化漂移；比较 sqrtPriceX96 的平方，以 BigInt 整数计算阈值，避免浮点临界误差。人类可读价格使用浮点展示，但投票及价格变动门槛不依赖该展示值。

`webhook_url` 当前为空，无外部告警投递。未来配置 HTTPS webhook 后，告警队列持久化并重试，POST 失败不会改写链上采集成功时间。接收端应按事件去重；崩溃可能导致重复投递。24 小时结束后服务停止，未投递队列会保留但不再自动投递，不承诺此时排空队列。

## 24 小时试运行

首次正式启动将 `trial_started_at` 和绝对 `trial_ends_at` 保存到 `/var/lib/lp-monitor/state.json`。崩溃、手动重启或机器重启不会重置截止时间。到期结束本次只读试运行并正常退出；systemd 的 `Restart=on-failure` 不会重新启动正常结束的试运行。服务仍保持 enabled，但试运行结束后 active 应变为 inactive。延长运行需另行决定，不要直接删除状态文件。

部署完成不等于已经运行满 24 小时。起止时间及已完成轮次以状态文件为准。systemd 与 Node 时区均为 Asia/Shanghai；JSON 时间采用带 Z 的 UTC ISO8601，换算北京时间加 8 小时；样本日志文件日期按 Asia/Shanghai 分日。

## 文件

- `/opt/lp-monitor/monitor.mjs`：主程序。
- `/opt/lp-monitor/monitor.test.mjs`：14 项单元/故障注入测试。
- `/opt/lp-monitor/package.json`、`package-lock.json`、`node_modules/`：锁定 ethers 依赖；安装时 `npm ci --ignore-scripts`。
- `/opt/lp-monitor/install.sh`：安装器副本。
- `/etc/lp-monitor/config.json`：三个 RPC、阈值、空 webhook、试运行时长等配置。
- `/etc/systemd/system/lp-monitor.service`：低权限 lpmon 用户、自动启动、崩溃后 10 秒重启、目录隔离、384MB 内存上限。
- `/var/lib/lp-monitor/state.json`：试运行起止时间、最后成功、失败计数、上次状态、价格基准、投递队列，原子写入。
- `/var/log/lp-monitor/samples-YYYY-MM-DD.jsonl`：每轮审计，包括真实样本、失败和试运行结束记录。
- `/var/log/lp-monitor/alerts.jsonl`：真实告警事件。
- `/var/log/lp-monitor/simulation.jsonl`：明确标记 simulated=true 的本地模拟告警，不修改生产状态、不调用 webhook。
- `/root/lp-monitor-deploy/`：上传的安装源文件。

## 查看及模拟

```bash
systemctl status lp-monitor --no-pager
systemctl is-active lp-monitor
systemctl is-enabled lp-monitor
journalctl -u lp-monitor --since today --no-pager
cat /var/lib/lp-monitor/state.json
tail -n 1 /var/log/lp-monitor/samples-$(TZ=Asia/Shanghai date +%F).jsonl
cat /var/log/lp-monitor/alerts.jsonl
runuser -u lpmon -- env TZ=Asia/Shanghai LP_MONITOR_CONFIG=/etc/lp-monitor/config.json node /opt/lp-monitor/monitor.mjs --simulate
node --test /opt/lp-monitor/monitor.test.mjs
```

修改配置后 `systemctl restart lp-monitor`；截止时间仍保持原值。`--probe` 只做真实链上只读采集并输出，不写生产状态，不启动试运行计时。`--simulate` 只写独立模拟文件。

官方地址来源：[Uniswap BNB Deployments](https://developers.uniswap.org/docs/protocols/v3/deployments/v3-bnb-deployments)。NFT Manager 为 `0x7b8A01B39D58278b5DE7e48c8449c9f4F5170613`，Factory 为 `0xdB1d10011AD0Ff90774D0C6Bb92e5C5c8b4461F7`，运行时再核对 NFT manager 的 factory 返回。
