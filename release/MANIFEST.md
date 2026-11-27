# LP Exit Release 2026-10-28

离线 release,未部署。

| 文件 | SHA256 | 字节 |
|---|---|---:|
| `policy/policy-executor.py` | `43702145a90769bf03d1d3e5f6e1a11941433e772375f180f739d4fbd817adf2` | 29785 |
| `policy/policy-watch.py` | `4541f63373461dddb5b0968adb6be97ea478c519727d43468136869c54222c81` | 18580 |
| `policy/post_exit_swap.py` | `460c760cc56e8768db17238a1b9be742723d06a67240674957ab989baf000d67` | 13985 |
| `exec/clmm_quote.py` | `e3088862e18e30731007303832485b0ad3e3dccb9c32760e6a6757293dbd48b0` | 2741 |
| `exec/swap_router.py` | `aa8ec4ba38ae7d38a085b445d83f5adfa8dc732577cb763740107d8d5e2d32e8` | 4393 |
| `exec/approval_check.py` | `2381550f00aee51986d475f1d84ad89219b3a8ac5df462a5574fcd65df10e798` | 2058 |
| `exec/approval_cache.py` | `0fd35a4aa8b7e212e31f502d6096a8e15b8c57603e05f9517cad0142cd5debd8` | 1881 |
| `exec/quote_tokens.py` | `3e6d02f242c3262c1aea9513d9f2f0ec2edd85d1aac77d80ef2711034bdd4ac3` | 1017 |
| `exec/exec_metrics.py` | `8ff3769d2efeb815925c7b754362de2a8aa39f054aa68b6387d25e2ef707b5ca` | 769 |
| `policy/quote-tokens.json` | `cc0233cb533b9bf044562d4e710207cb4a7e4923c167b1372fb01b88dbff02ce` | 295 |
| `policy/post-exit-swap.example.json` | `d245a72d08013d5d946fb727a8d0c3bfeadc2d0291474abe34cfc16c889f693f` | 251 |
| `server/etc/configs/_etc_lp-policy_post-exit-swap.json` | `54081dc8c73ff15b6a6a713835290fa76d2f6a4c9bf9c15b4c05849c6f0def36` | 312 |
| `docs/DEPLOYMENT_CHECKLIST.md` | `11f3ff635eb17b23b6f57f7e1b5682c26b77c582af54e247d781a19fc2c013b6` | 12489 |
| `docs/STRATEGY_EXECUTION_COVERAGE.md` | `cd8485ee1b3e9899a73bab1f078997c457fa3efcfeceb9e7fb6f2caa9b45cde5` | 1707 |
| `docs/EXIT_SAFETY_FIXES.md` | `2169a9d90c4fa0bc5a0cea1d70afa449e45e5798d46ac2176cc43b69c336215b` | 7479 |
| `release/lp-exit-20261028.tar.gz` | `2349eb97f34bf929b302ad62070c3c3d70c5cf1a033e855ed130791472b7b9e7` | 31706 |

## 测试

- Python: 279 passed
- 独立 claim: 3/3
- 原退出: 4/4

## 上线前门禁

1. 只读 `--dry-run`,逐项复核 items/blocked
2. 暂停 executor.timer,等 MainPID=0/inactive
3. 备份全部文件+ledger online backup
4. 恢复配置后确认 enabled=false/execute=false
5. `--reconcile` 无 claimed/broadcast/exit_confirmed 孤行未处理
6. 现场只读预检查通过后再授权执行
