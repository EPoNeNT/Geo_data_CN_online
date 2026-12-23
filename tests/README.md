# Offline regression tests

From the repository root, run:

```powershell
python -B -m unittest discover -s tests -p 'test_*.py'
```

The suite uses fixtures, fake database connections and HTTP responses. It does not run collectors or connect to production. New tests cover owner identity preservation, archived crawl limits and failure handling, static publication rollback, and the policy that existing database observations remain usable when collection fails.

`test_rank_contract.py` additionally compares the JavaScript ranking SQL in the sibling `Geodataing` project with the Python generator using an in-memory SQLite compatibility layer. It checks fixture behavior rather than PostgreSQL performance or deployment readiness. It skips explicitly when the sibling repository or Node is unavailable. The optional YAML parser check skips when PyYAML is not installed.

Only this `tests/` directory is automatically discovered. Local diagnostic and maintenance scripts in `test/` remain separate because some of them connect to or modify a real database.

## 第四阶段性能复测

以下脚本不随单元测试自动执行。在仓库根目录运行。耗时用于比较同一环境中的新旧实现，不作为固定的通过门槛。

```powershell
python -B tests/benchmark_avatar.py
python -B tests/benchmark_certitude.py
python -B tests/benchmark_certitude.py --pg-bin .runtime/phase4-postgres/node_modules/@embedded-postgres/windows-x64/native/bin
python -B tests/benchmark_cohort.py --read-only-neon
```

- 头像测试使用固定乱序输入和模拟数据库，比较排序、切分和写入内容。默认每批 100 条。线上头像采集通常攒满一批就写入，单批收益很小。
- Certitude 链接测试包含索引构建和序列化。传入 `--pg-bin` 时还会在临时目录初始化本机 PostgreSQL，要求目录中有 `initdb`、`pg_ctl` 和 `postgres`。可改用已有安装路径。测试仅连接回环地址，独立于项目数据库，结束时关闭实例并清理数据。
- 用户分析测试需要项目的 `DATABASE_URL`。使用同一个只读、可重复读事务，按旧、新、新、旧、旧、新的顺序执行六次 `EXPLAIN ANALYZE`，再执行两次查询比较全部结果。每条语句限时 75 秒。会消耗数据库计算资源。

本次基线结果如下，前三项本地脚本各取五轮中位数，线上 SQL 每版取三轮中位数。

| 场景 | 原耗时 | 新耗时 | 校验 |
| --- | ---: | ---: | --- |
| 头像 100 条 | 0.058 ms | 0.059 ms | 1 批，顺序一致 |
| 头像 10,000 条 | 284.776 ms | 6.656 ms | 100 批，顺序一致 |
| 5,000 条审核记录、2,000 个链接 | 927.829 ms | 11.841 ms | 保存内容及顺序一致 |
| 本机 PostgreSQL，50 页，每页 20 条和 1 个断点 | 241.735 ms | 42.242 ms | 提交 1,050 次降至 50 次，最终记录和断点一致 |
| Neon 用户分析，2017-01-01 至 2026-12-22 | 7,204.761 ms | 5,601.694 ms | 21,383 行逐行一致，临时写入块从 90,723 降至 67,098 |

## 第五阶段报表重构验证

在仓库根目录运行。将 `--reference` 指向重构前的单文件版 `generate_data.py`（本次基线为 `f1388ad`）。脚本会导入并执行该文件，请只使用可信代码。连接地址从环境变量 `DATABASE_URL` 或项目根目录的 `.env` 读取。

```powershell
python -B tests/benchmark_generation.py --reference test/phase5_reference_local.py --read-only-neon
```

脚本在一个只读、可重复读的事务中采集旧版查询结果，每条语句限时 90 秒，会消耗数据库计算资源。结果只保存在进程内存中。固定生成时间，缺失头像使用默认值，关闭头像等待和缓存写入。所有报表均写入临时目录。

两版按新、旧、旧、新、新、旧的顺序重放同一批数据。每轮核对查询顺序、SQL 和参数、头像回退次数、文件名、JSON 内容及文件字节。各取三轮耗时中位数，包含内存反序列化、报表计算、校验和写盘，不含在线查询、网络传输、头像抓取和版本间文件对比。

本次只读采集用时 436.829 秒，其中查询及取回数据用时 434.273 秒。两版的 129 条查询及参数一致，均有 2 次头像回退。总览、玩家榜、藏点榜、城市榜和生成时间文件在六轮重放中均与基线逐字节一致。

| 版本 | 第 1 轮 | 第 2 轮 | 第 3 轮 | 中位数 |
| --- | ---: | ---: | ---: | ---: |
| 重构前 | 2.395 秒 | 2.478 秒 | 2.343 秒 | 2.395 秒 |
| 重构后 | 2.379 秒 | 2.380 秒 | 2.375 秒 | 2.379 秒 |

按未舍入的中位数计算，重构后耗时减少约 0.65%，在本次测量波动范围内。该测试不能推断线上端到端耗时变化。

## 第五阶段 5.4 和 5.5 配置与数据库连接

`test_runtime_startup.py` 覆盖无凭据导入、配置优先级、普通和 Premium 账号隔离、部分初始化失败、重复关闭、重连后表结构检查、连接选项及重试间隔。运行完整离线测试即可包含这些检查。

对比脚本需要本地 PostgreSQL 工具和可信的旧版源文件。将 `--reference` 指向含有 `runtime_utils.py`、`crawl_caches.py`、`crawl_logs.py` 的旧版目录，本次基线为 `34a001f`。脚本会导入该目录的代码。测试目录和数据库在运行结束后自动清理，旧版源文件由调用者管理。

```powershell
python -B tests/benchmark_runtime.py --reference test/phase54_before --pg-bin .runtime/phase4-postgres/node_modules/@embedded-postgres/windows-x64/native/bin
```

脚本启动仅监听本机的临时 PostgreSQL，使用合成数据，每轮重置 100 个藏点，更新状态，写入 1,000 条日志及 100 个采集日期。先用旧版正常写入预热一次，再按场景交替先后顺序各测十轮。计时包括建立连接、表结构检查、写入、提交、必要的重连重放和关闭连接。建库、重置和逐行校验不计时。

| 场景 | 旧版中位数 | 新版中位数 | 耗时变化 |
| --- | ---: | ---: | ---: |
| 正常提交 | 362.440 ms | 359.465 ms | −0.82% |
| 提交前关闭连接 | 596.005 ms | 607.280 ms | +1.89% |
| 提交成功后关闭连接并模拟确认丢失 | 940.117 ms | 968.493 ms | +3.02% |

60 轮均通过逐行校验。相同场景下所有字段一致，跨场景比较排除回滚后可能跳号的数据库自增主键。两种断线场景都只重放一次，最终无重复或缺失。各场景两版耗时范围均有重叠，本次结果不能证明稳定提速或推断线上网络耗时。
