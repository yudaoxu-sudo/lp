# ExitHelper owner 迁移到 Safe(2/3)方案

## 现状

```
合约:0xcE819afA4bD15E6c9d23A817e91805e00C6fb3A4
owner:0x30B2dbc73811079D0d3E0dD1f2b2fFFD1A15c866(OKX Agentic 热钱包)
pendingOwner:0x0
paused:false
模型:Ownable2Step
```

## 关键权衡

`ExitHelper.exit()` 是 `onlyOwner`。

如果 owner 换成 Safe:

- ✅ 热钱包被偷也动不了合约
- ❌ **自动止损失效**:每次撤池都要 Safe 里 2/3 签名
- ❌ Telegram `/exit`、policy executor 都不能再自动执行 Pancake 仓位

也就是说:

> **Safe 和“自动执行”在现在的合约里是互斥的。**

## 三个选项

### A. 保持热钱包 owner(现状)

- 自动执行可用
- 风险:热钱包私钥泄露 = 合约控制权丢失
- 缓解:合约里不放钱;`exit` 的收款人是 `owner()`,但 owner 可以改 router/whitelist

### B. owner 迁 Safe,放弃自动执行

- 最安全
- 每次撤池人工在 Safe 里确认
- 适合“仓位少、人工盯”

### C. 改合约,拆出 executor 角色(推荐长期)

```
owner(Safe 2/3):
  - 改 router / whitelist / pause
  - 指定/撤销 executor
  - 收款人

executor(热钱包,可轮换):
  - 只能调 exit()
  - 收款人强制为 owner()
  - 不能改任何配置
```

这样:

- 热钱包被偷 → 最多触发一次 exit,钱还是打到 Safe
- 自动止损照常工作
- 风险可控

代价:要改合约 + 重新部署 + 重新审计。

## 如果现在就要迁 Safe(选项 B)

### 1. 创建 Safe

1. 打开 `safe.global`,网络选 BNB Chain
2. 创建 Safe,owner 建议:
   - OKX Agentic Wallet `0x30b2…c866`
   - 一个硬件钱包
   - 一个备份钱包
3. 阈值 2/3
4. 部署,记下 Safe 地址

### 2. 当前 owner 发起转移

从 OKX 钱包调用:

```bash
cast calldata "transferOwnership(address)" <SAFE>
# 或用 onchainos:
onchainos wallet contract-call --chain bsc \
  --to 0xcE819afA4bD15E6c9d23A817e91805e00C6fb3A4 \
  --input-data <calldata>
```

### 3. Safe 接受所有权

在 Safe App 里发起:

```
to:0xcE819afA4bD15E6c9d23A817e91805e00C6fb3A4
contract:ExitHelper
method:acceptOwnership()
```

2 个 owner 签名后执行。

### 4. 验证

```bash
cast call 0xcE819... "owner()(address)"
# 应等于 Safe 地址
cast call 0xcE819... "pendingOwner()(address)"
# 应为 0x0
```

### 5. 迁移后

- 停用/改造自动 executor 的 Pancake 执行路径
- `/exit` 改成“生成 Safe 交易草稿”,人工确认
- BNCB 仓位的自动止损改为告警 + 人工

## 我的建议

现在合约里没有资金,**不必急着迁**。

真正要自动化 + 多签,应该按 **选项 C** 改合约:

- 新增 `executor` 角色
- `exit()` 允许 owner 或 executor
- 收款人固定 `owner()`
- owner 可轮换 executor

这是一个干净的“热执行 + 冷控制”模型。等你决定要不要做,我再安排改合约和测试。
