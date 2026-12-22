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
