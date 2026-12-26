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

## 第五阶段 5.6 藏点爬虫

`benchmark_cache_crawler.py` 需要可信的重构前单文件版 `crawl_caches.py`（本次基线为 `96d5f00`），以及包含 `initdb`、`pg_ctl` 和 `postgres` 的本机目录。脚本会执行旧版文件。示例路径中的旧版文件需由调用者提供。

```powershell
python -B tests/benchmark_cache_crawler.py --reference test/phase56_before.py --pg-bin .runtime/phase4-postgres/node_modules/@embedded-postgres/windows-x64/native/bin
```

仅使用临时回环 PostgreSQL 实例和模拟 HTTP 响应。每轮预置 504 个藏点，地图分两页返回 1,053 个条目，其中 3 个应被过滤。覆盖普通与 Premium 藏点、藏主变更、坐标回填、城市失效、锁定、删除、详情页不可用和范围外记录。每轮逐字段核对最终 1,054 条记录，比较地图偏移量和各藏点的详情页请求次数，并核对提交与重连次数。

预热旧版一次后，每种场景新旧各执行 6 轮，交替先后顺序。计时从调用爬虫入口到关闭数据库连接，包含模拟请求、解析、读写及重连。关闭日志和等待，不计入建库、预置数据和结果比对时间。

| 场景 | 旧版中位数 | 新版中位数 | 耗时变化 |
| --- | ---: | ---: | ---: |
| 正常扫描 | 187.343 ms | 181.780 ms | −2.97% |
| 第二页首次为空，重试成功 | 201.503 ms | 191.923 ms | −4.75% |
| 首次提交前断线 | 343.318 ms | 337.047 ms | −1.83% |
| 首次提交成功但确认丢失 | 369.675 ms | 348.446 ms | −5.74% |

48 轮数据均一致。空页场景共 564 次模拟请求，其余场景各 563 次。两种断线场景均只重连一次。结果只反映本次本机测试，无法据此推断线上请求和数据库传输耗时。

## 第五阶段 5.7 普通及归档日志爬虫

对比脚本会运行旧版代码。请将 `--reference` 指向同时包含可信旧版 `crawl_logs.py` 和 `crawl_archived_logs.py` 的目录，本次基线为 `7eaf2ce`。只使用临时本机 PostgreSQL、模拟 HTTP 响应和临时断点文件。

```powershell
python -B tests/benchmark_log_crawlers.py --reference test/phase57_before --pg-bin .runtime/phase4-postgres/node_modules/@embedded-postgres/windows-x64/native/bin
```

每轮预置 4 条历史记录。两个藏点分别返回两页共 105 条事件，另一个返回完整空页。核对 207 条最终日志、3 个采集日期、请求顺序、返回统计和归档断点。断点比较忽略动态时间，跨故障场景比较忽略回滚可能消耗的自增主键。正常场景重复运行一次，检查没有新增、更新或重复记录。

旧版预热一次，各场景交替先后顺序，每版 6 轮，共 72 轮。计时包含分组采集、解析、数据库读写、故障重连和归档断点写入。排除初次连接、建库、数据预置、主动等待、重复运行和结果校验。

| 流程 | 场景 | 旧版中位数 | 新版中位数 | 耗时变化 |
| --- | --- | ---: | ---: | ---: |
| 普通 | 正常采集 | 135.783 ms | 137.390 ms | +1.18% |
| 普通 | 提交前断线 | 289.792 ms | 285.823 ms | −1.37% |
| 普通 | 提交确认丢失 | 344.900 ms | 352.079 ms | +2.08% |
| 归档 | 正常采集 | 228.218 ms | 225.745 ms | −1.08% |
| 归档 | 提交前断线 | 493.401 ms | 479.803 ms | −2.76% |
| 归档 | 提交确认丢失 | 549.109 ms | 537.244 ms | −2.16% |

以上场景均一致。另行模拟第二页 LogID 无效，验证旧版归档流程会误标完成，新版在两次尝试失败后保留原记录和采集日期，只把失败藏点留待重采。恢复后核对全部日志字段与正常采集一致。该修复场景不纳入耗时统计。实测结果只覆盖本机环境，无法推断线上网络耗时。

## 第五阶段 5.8.1 至 5.8.3 用户分析

`test_cohort_dashboard_metrics.py` 纳入了原有的 53 项本地回归测试。`test_cohort_recovery.py` 覆盖连接重试、事务设置、异常重跑、观察期边界和旧字段回退。可单独离线运行。

```powershell
python -B -m unittest tests.test_cohort_dashboard_metrics tests.test_cohort_recovery
```

本次对比以 `22ed4a2` 的 `cohort_dashboard.py` 为基线。两版分别模拟连接失败、用户查询中断、质量查询中断和分析中断，均保留原文件，已取得的连接均关闭，排除故障后重跑成功。新版另验证了只读事务设置失败时不会开始查询。故障由离线测试注入，未中断真实数据库连接。写文件期间的故障不在本轮范围内。

下列命令会导入并执行指定的旧版 Python 文件，请使用可信的本地基线。需要配置 `DATABASE_URL`，会消耗 Neon 计算和传输资源。

```powershell
python -B tests/benchmark_cohort_dashboard.py --reference "旧版脚本路径.py" --read-only-neon
```

脚本先核对入口函数签名和两条 SQL，再在同一只读、可重复读事务中分别执行两版查询，按顺序比较全部用户字段和质量统计。原始记录留在内存中。两版使用同一份输入和固定生成时间，把汇总报表写到临时目录，每轮逐字节核对 JSON 和 HTML。各预热一次，交替先后顺序各计时六次，取中位数。另各运行一次测量 Python 分配峰值，排除已加载的输入和数据库连接。

2026-12-23 实测，起始日为 2017-01-01。两版 21,384 行用户数据、5 项质量统计均一致。整体和中国分组各 40 个季度。JSON 为 849,891 字节，HTML 为 551,796 字节，所有轮次均与基线一致。

| 项目 | 重构前 | 重构后 | 变化 |
| --- | ---: | ---: | ---: |
| 分析计算 | 2.39434 秒 | 2.11585 秒 | −11.63% |
| HTML 渲染 | 15.13 毫秒 | 14.53 毫秒 | −3.97% |
| 本地生成合计，含序列化和写入 | 2.42652 秒 | 2.14891 秒 | −11.44% |
| Python 分配峰值 | 33.204 MiB | 33.148 MiB | −0.17% |

数据库读取另计，两版各测一次，依次为 134.123 秒和 127.594 秒。两条 SQL 均未变化，读取耗时包含传输和行转换，无法据此判断数据库性能提升。本地结果仅代表本次机器和样本。

## 第五阶段 5.9 注册日期与首个找到国家

离线回归覆盖日期和国家独立重试、私密和零次找到判定、登录失效、已有国家保护和数据库重试。以下基准测试单独执行，需要可信的旧脚本（本次基线为 `794e213`）、本地保存的真实个人页面、PostgreSQL 工具和 `DATABASE_URL`。请勿提交原始页面。

```powershell
python -B tests/benchmark_regdates.py --reference "旧版脚本路径.py" --pg-bin .runtime/phase4-postgres/node_modules/@embedded-postgres/windows-x64/native/bin --pages test/regdate_debug_pages --read-only-neon
```

Neon 仅使用只读可重复读事务，不访问线上个人页面。检查时用户表共 55,917 条，注册成功但国家为空的记录为 0。新旧默认队列及 `--missing-only` 队列均为空。另取 500 条真实注册日期、国家和状态，使用替代用户名与 GUID，在临时本机 PostgreSQL 中构造每人 11 条日志。分别验证候选顺序和写入后的全部字段。每项先预热，再交替新旧顺序，以下为最后一轮完整基准的中位数。

| 测试 | 每版次数 | 旧版 | 新版 |
| --- | ---: | ---: | ---: |
| 6 份真实个人页面的日期及次数解析 | 30 | 0.592 ms | 0.593 ms |
| Neon 仅缺失用户查询，包含传输 | 4 | 1000.722 ms | 1030.025 ms |
| 本地 500 名候选用户筛选 | 6 | 8.026 ms | 7.784 ms |
| 本地 500 条分批更新并回读验证，每批 50 条 | 6 | 17.545 ms | 17.250 ms |

页面解析、无冲突候选和正常写入结果一致。Neon 同一查询在前一次完整测试中耗时 1000.437 和 1006.448 ms，线上空队列测试不能推断完整采集速度。

- 限制 10 人并加入一条改名冲突，旧版只选中 9 人，新版选中 10 人，冲突记录一致。
- 清空 20 条国家信息，旧版漏选全部 20 条，新版全部选中。用原样本补回后逐字段一致，重放不同国家不会覆盖已补齐的值。
- 在本地数据库对单批 500 条记录注入故障。提交前断线时，旧版报错并保留 0 条，新版重连后恢复 500 条。提交成功但确认丢失时，旧版报错，新版自动重放，最终两版均为 500 条且无重复。
