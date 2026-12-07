# 隔离压测

`test_journal.py` 与 `test_claim_flow.py` 可以在本地直接运行，检查记录恢复、重复昵称、令牌保密与领奖核验。并发脚本用于独立测试实例，**不要指向正式服务**。

`setup.py` 在服务器上复制程序与静态资源，默认生成 800 条虚构名单。默认源目录是 `/opt/ny-party-lottery`，测试目录是 `/tmp/ny-lottery-loadtest`；可通过 `NY_LOTTERY_SOURCE`、`NY_LOTTERY_TEST_ROOT` 和 `NY_LOTTERY_TEST_USERS` 修改。测试服务应绑定 `127.0.0.1:18080`，并设置独立的 `ADMIN_TOKEN=loadtest-admin-only` 和足够的文件描述符上限。

`sse_sink.py` 在测试服务器本机建立持续连接；`run.py` 测试游戏扫码、加入与交卷，`run_round1.py` 测试第一轮祝福与令牌发放。两个请求脚本使用 `aiohttp`，默认通过两个 SSH 转发端口 `18084`、`18085` 访问测试服务；运行前确认端口与隔离实例对应。以下命令在不同终端中同时启动：

```bash
python3 loadtest/sse_sink.py --users 800 --game 2 --output /tmp/game2-sse.json
python loadtest/run.py --users 800 --game 2 --no-sse --output loadtest/game2-800.json
```

第一轮祝福压测使用 `python loadtest/run_round1.py --users 1000 --output loadtest/round1-1000.json`，同样仅指向隔离实例。

输出 JSON 文件已被 Git 忽略。不要把包含真实参与者数据的报告提交到仓库。

1000 人隔离测试结果见 [`docs/load-test-1000.md`](../docs/load-test-1000.md)。

昵称与领取令牌的新流程及复测结果见 [`docs/nickname-tokens.md`](../docs/nickname-tokens.md)。
