# 真实全流程测试（2026-10-27）

## 测试仓

用 0.5 USDT 开了极小 PancakeSwap V3 仓位：

- 池：BNCB-USDT（PancakeSwap V3，0.25%）
- NFT：`7717256`
- 区间 tick：`15950 – 17950`
- 实际价值：约 **$0.496**

## 交易

### 1. approve

```
tx 0x9713184d62f6d0248d9a2c09ad2ccf277dfcd06dd018342949c24014134772fa
status 0x1
gas 46,194
```

精确授权 0.5 USDT，没有用无限授权。

### 2. 开仓

```
tx 0x2d3cebd7b4ad459ea2f311b9076e1369ea4103fb13fd61795929d459b200a5c5
status 0x1
gas 998,106
```

### 3. policy-executor 撤池

```
tx 0xc56c0cb9356c48ce0b49e00d9ba7314e38030d36ac8bcfc6970e654739b9fc29
```

撤池后余额差：

- BNCB: `0.043494479506601533`
- USDT: `0.259...`

### 4. 自动卖

```
tx 0x791e060232d73eefd64008e34047b598dc2b9c733fe048132ad675e32b1f9750
```

结果：

```
卖出 0.043494479506601533 BNCB
quote 0.238059306418940525 USDT
min_out 0.235678713354751104
到账 0.238014085840264588 USDT
price impact 0.18%
```

## 结果

- 测试 NFT 7717256 已撤池、已卖
- 原 BNCB/WBNB NFT 7702839 **未动**
- 原 LP 价值约 **$9.805**
- 钱包 USDT 约 **2.038**
- BNB gas 约 **0.000433**

## 成本

测试总 gas 约:

```
0.0001015 BNB ≈ $0.075
```

## 验证点

```
加池:真实
撤池:真实
余额差:真实
quote:真实
min_out:真实
自动卖:真实
回执:0x1
原 LP:未动
```

## 测试

- Python: 244 passed
- Node monitor: 15 passed
