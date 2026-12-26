# Geo Data v3.0

这是一个用于采集、整理并生成 Geocaching 中国区统计数据的 Python 项目。数据源主要来自 Geocaching 页面和接口，数据存储在 Neon PostgreSQL，最终输出静态 JSON 文件供前端项目使用。

本仓库不包含任何密钥、数据库连接串或 Cookie。运行前需要通过本地 `.env` 或 GitHub Actions Secrets 提供环境变量。

## 功能概览

- 增量抓取中国区 cache 数据，同步 cache 基础信息和状态。
- 根据地理边界将 cache 归属到城市。
- 增量抓取 cache 日志，识别 FTF，并回填用户 GUID。
- 为玩家排行榜补充头像 URL 缓存。
- 爬取用户的 Geocaching 注册时间及**首个找到 cache 所在国家**，写入 `"user"` 表。
- 回填 `caches.owner_guid` 和 `logs.user_guid`（通过详情页提取 + logbook API 分页获取）。
- 基于数据库生成前端使用的静态 JSON 数据。
- 通过 GitHub Actions 支持定时运行和手动运行。

## 主要脚本

| 脚本 | 作用 |
| --- | --- |
| `crawl_caches.py` | 按网格抓取藏点列表，核对状态和坐标，写入 `caches`。 |
| `assign_cities.py` | 根据 `map_cities` 边界更新 `caches.city`。 |
| `crawl_logs.py` | 抓取 cache 日志，写入 `logs`，并更新 `logs_crawled_at` 等增量字段。 |
| `crawl_archived_logs.py` | 采集归档藏点日志，按藏点保存完成断点和失败记录。 |
| `crawl_user_regdates.py` | 从 GUID 聚合出待抓取用户，爬取注册时间与首个找到的 cache 所在国家，写入 `"user"`。 |
| `generate_data.py` | 从数据库生成 `public/data/*.json` 静态数据。 |
| `seed_map_cities_once.py` | 一次性导入 `china_cities.json` 到 `map_cities`。 |
| `runtime_utils.py` | 公共运行时工具，包括环境变量校验、日志配置和登录失效判断。 |

### test/ 目录下的工具脚本

| 脚本 | 作用 |
| --- | --- |
| `test/backfill_guids.py` | 回填 `caches.owner_guid` 和 `logs.user_guid`。cache 全部填完后自动切换到 logs-only 模式。 |
| `test/fetch_first_find.py` | 补全 `"user"` 表中所有缺失的 `reg_place`（通常为第一个找到 cache 的国家；网站 Find 为 0 且数据库内 DNF 全部在大中华区同一地区时归入该地区）。 |
| `test/fetch_user_regdates_once.py` | 一次性全量回填所有日志用户的注册时间。 |
| `test/debug_airq_timeout.py` | 诊断用户 profile 页面请求超时问题。 |
| `test/analyze_airq_html.py` | 分析用户 profile 页面体积异常原因。 |

## 目录结构

```text
.
├── .github/workflows/crawl.yml     # GitHub Actions 工作流
├── crawling/                       # 藏点和日志的请求、解析、写入及爬取流程
├── generation/                     # 报表查询、排名计算、头像和城市统计
├── cohort/                         # 用户分析查询、统计规则和行为分析
├── cohort_dashboard.py             # 生成本地用户分析报表
├── public/data/                    # 生成的静态 JSON，已被 git 忽略
├── sql/                            # Neon/Postgres 初始化 SQL
├── test/                           # 本地测试脚本、实验脚本和测试数据，已被 git 忽略
├── assign_cities.py
├── crawl_caches.py
├── crawl_logs.py
├── crawl_archived_logs.py
├── crawl_user_regdates.py
├── generate_data.py
├── seed_map_cities_once.py
├── runtime_utils.py
├── china_cities.json
├── .claude/                        # Claude Code 配置，已被 git 忽略
├── .gitignore
├── README.md
└── requirements.txt
```

## 环境要求

- Python 3.11+
- PostgreSQL / Neon
- PostGIS 扩展

安装依赖：

```bash
pip install -r requirements.txt
```

## 环境变量

导入爬虫或报表模块时无需提供数据库地址和 Cookie。运行命令时才检查必需配置和初始化日志。已设置的进程环境变量优先，GitHub Actions 继续使用各步骤配置的 Secrets。

- 普通藏点、日志、静态报表和通知命令从进程环境读取配置。使用本地 `.env` 时，请先将所需变量载入当前终端。
- 归档日志命令启动时按原值读取项目根目录的 `.env`，保留旧 Cookie 回退规则。认证诊断只读取 `--env-file` 指定的文件。
- 城市分配、注册日期、用户分析和私密注册地补录命令可以通过 `python-dotenv` 加载项目根目录的 `.env`。未安装该包时请使用进程环境变量。

数据库连接失败时按现有 `DATABASE_CONNECT_*` 设置重试。藏点和日志爬虫在断线后可以重新执行整个可重复写入的批次，最多尝试三次。日志爬虫每次重新连接都会检查日志表结构，归档任务在提交成功后才推进断点。邮件发送不参与数据库批次重试。

必需：

| 变量 | 说明 |
| --- | --- |
| `DATABASE_URL` | Neon/PostgreSQL 连接串。 |
| `GEOCOOKIE_NONPREMIUM`（兼容 `GEOCACHING_COOKIE`） | 普通 cache 和日志爬虫使用的 Cookie。`REG_COOKIE` 只用于用户注册信息补抓，不能替代此变量。 |
| `GEOCOOKIE_PREMIUM` | Premium 账号 Cookie，用于抓取 Premium cache 相关数据及查看其他用户 finds。 |

可选：

| 变量 | 说明 |
| --- | --- |
| `GEOCACHING_MAP_VERSION` | 手动指定 Geocaching 地图接口 release 版本。 |
| `LOG_TO_FILE` | 设为 `1` / `true` 时输出脚本日志文件。 |
| `USER_REGDATE_TIMEOUT_SECONDS` | 注册时间请求超时时间（默认 45s）。 |
| `USER_REGDATE_MAX_RETRIES` | 注册日期和首个找到国家各自的最大尝试次数，包含首次请求（默认 3）。 |
| `USER_REGDATE_MAX_LOGIN_REQUIRED` | 本轮累计收到要求登录的响应达到此数时，保存当前批次并停止（默认 20，最小 1）。 |
| `USER_REGDATE_DELAY_SECONDS` | 注册时间爬取用户间延迟（默认 1.6s）。 |
| `USER_REGDATE_BATCH_SIZE` | 注册时间结果批量写入大小（默认 50）。 |
| `USER_REGDATE_LIMIT` | 限制单次注册时间爬取的用户数量（默认 500）。 |
| `USER_REGDATE_STREAM_MAX_BYTES` | 注册时间页面流式读取上限（默认 200KB）。 |
| `AVATAR_MAX_RETRIES` | 头像爬取的单用户重试次数。 |
| `AVATAR_FETCH_DELAY_SECONDS` | 头像爬取用户间延迟。 |
| `AVATAR_REQUEST_TIMEOUT_SECONDS` | 头像请求超时时间。 |
| `FIRST_FIND_TIMEOUT_SECONDS` | 首个找到 cache 查询超时（默认 45s）。 |
| `FIRST_FIND_DELAY_SECONDS` | 首个找到 cache 查询用户间延迟（默认 1.0s）。 |
| `CERTITUDE_PUBLICATION_PAGE_LIMIT` | 每个地区每次最多读取的发布时间列表页数（默认 100；0 表示不限页数）；命令行可用 `--publication-page-limit` 覆盖。 |
| `CERTITUDE_ACTIVITY_PAGE_LIMIT` | 每次地区活动扫描最多读取的 dashboard 页面数（默认 100；至少为 1）；命令行可用 `--activity-page-limit` 覆盖。 |
| `CERTITUDE_REQUEST_DELAY_SECONDS` | Certitude 来源请求间隔（默认 1.5 秒）。 |
| `CERTITUDE_MAX_RETRIES` | Certitude 单次请求的常规尝试次数，包含首次请求（默认 3）。 |
| `CERTITUDE_STARTUP_RETRY_DELAY_SECONDS` | 抓取开始时，若 Certitude 首页的常规尝试均未通过且最后返回 403 或 429，额外等待后补试一次（默认 600 秒，设为 0 禁用）。若网站要求等待更久或返回访问验证，本轮停止请求。 |
| `CERTITUDE_REQUEST_TIMEOUT_SECONDS` | Certitude 来源请求超时（默认 30 秒）。 |
| `CERTITUDE_FRESHNESS_HOURS` | 标记旧采集结果的时间阈值（默认 48 小时）。 |

手动完整描述排查由 `audit_certitude_usage.py` 执行：`--limit` 默认 `0`（全部 Mystery，包括归档），`--restart` 从头开始完整扫描（默认恢复未完成任务，完整结束后下次默认重新开始），命令行显式传入 `--apply-exclusions` 才启用数据库自动排除（Actions 的 `audit_apply_exclusions` 默认勾选），`--output-dir` 指定报告目录。手动 Actions 模式 `certitude-audit` 的超时为 360 分钟。排查需要普通和 Premium Geocaching Cookie，并恢复、续存加密普通账号会话状态；每日 Certitude job 仍只匿名读取 dashboard，不请求 cache 描述。

排查报告将本轮已检查数（`checked`）、尚未检查数（`unchecked`）、请求失败且待重试数（`failed`）和已读取但待确认数（`unknown`）分别统计，`pending` 包含尚未检查、待重试及旧规则待复查项（`ruleRecheckPending`）。页面已明确登录、但正文触发登录或会员关键词判断时，只保留待确认，不当作账号失效中止；真正登录页或访问失败仍停止并说明藏点编号与原因。列表发现失败或仍有待重试请求时返回失败状态，已保存的断点不受影响，再次运行时不要勾选 `audit_restart` 即可续跑。

跨运行保存 Cookie 续期使用 `GEOCACHING_COOKIE_STATE_KEY`，普通账号和 Premium 共用已有的密钥，各自保存加密文件。密钥可用 `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` 生成，只放入本地 `.env` 或同名 GitHub Actions Secret。末尾的 `=` 是密钥的一部分，复制时不要包含外层引号。本地可用 `GEOCACHING_COOKIE_STATE_FILE` 和 `GEOCACHING_PREMIUM_COOKIE_STATE_FILE` 分别指定路径，默认是 `.runtime/geocaching-auth/nonpremium.enc` 和 `.runtime/geocaching-auth/premium.enc`。

常规和归档日志抓取以及 `diagnose-auth` 都会恢复并保存两个账号各自的加密状态。其他缓存抓取继续使用普通账号的状态。两个工作流使用同一并发组，避免同时更新同一账号。更换 `GEOCOOKIE_NONPREMIUM` 或 `GEOCOOKIE_PREMIUM` 只会使对应账号的旧状态失效。续期取决于 Geocaching 是否下发新的 Cookie。若会话已过期或被撤销，需要先更新对应的 Secret，再运行 `diagnose-auth` 验证。

## Certitude 每日静态数据

每日 Actions 工作流通过独立的 `crawl-certitude` job 匿名读取 Certitude 各地区按发布时间倒序排列的列表，按本地 Mystery（类型 8）缓存筛选并刷新匹配验证页的计数和公开名单，结果写入 Neon。首次扫描会遍历每个地区的完整列表；后续从已扫描的发布时间边界和可续跑游标继续。本地 Mystery GC 集合变化时会重新开始列表扫描，确保新导入的旧发布日期缓存也会被发现；缓存的其他元数据或状态变化不会重置扫描。近期活动列表仍按地区每日增量检查，失败或未完成的详情会重试。Certitude [官方说明](https://www.certitudes.org/questions)指出，已归档的验证页会从 Dashboard 隐藏，未发布数月的方案会自动删除；因此本项目不承诺发现当前不可见的历史页。`generate-data` 中的 Certitude 生成步骤仅读取已保存的数据。完整链路按 `crawl-caches → crawl-logs → crawl-certitude → generate-data` 执行；只有 cache 和 logs 阶段使用 Geocaching 账号 Cookie 续期状态。Certitude job 不使用 Geocaching 或 Certitude 登录 Cookie，也不采集或保存答案。

每个静态批次固定包含 16 个文件：`manifest.json` 和 15 个区域/藏点状态范围 JSON。范围文件包含题目摘要、榜单和关系数据；不生成单题或合并题目详情文件。点击玩家查看关联藏点时，使用范围文件中的缓存摘要和榜单关联 GC 列表。manifest 使用 schema version 2；每批写入独立版本目录并在完成后原子切换入口，既有已发布版本保留。

生成时在同一只读事务中读取已有 `"user"` 表，按去掉首尾空格、忽略大小写的用户名唯一匹配。匹配后使用数据库规范用户名，在解题榜、出题榜及 `graph.players` 中提供 `guid`；未匹配、重名冲突或 GUID 缺失时为 `null`，未匹配者保留来源名称。不会新增用户、补抓资料或改写已保存的 Certitude 名单，也不会把 Certitude 来源用户编号当作 Geocaching GUID。统计键和去重口径保持不变。

人工确认未实际采用 Certitude 的藏点记录在项目根目录的 `certitude_exclusions.json`，格式为 `"GC编号": "排除原因"`。目前包含 `GC721K1`。生成时按父级 GC 编号统一排除它及其全部验证页，不计入任何范围的题目、总览、榜单、关联列表或关系图；数据库原始记录和采集流程保留。删除人工清单中的对应项后，如没有 Neon 自动排除项，下一次生成会重新纳入该藏点。不根据零成功、零尝试或公开名单为空自动排除题目。清单缺失或格式错误时停止本次生成，保留已发布数据；文件路径以脚本所在目录为准。

手动 `audit-certitude-usage` 扫描所有数据库 Mystery（含归档），在完整身份匹配且描述非空、无 Certitude 直链或歧义证据时，可将已有 Certitude 记录标为自动排除；没有已知 checker 的藏点不会因此排除。发现的链接保存为待详情核验记录，供下一次常规 Certitude 采集读取。未知、解析失败或请求失败不会排除，也不会覆盖旧的有效观测。每项结果与断点写入现有 `certitude_descriptions.record.usageAudit` 和 `certitude_activity_scans` 的 `usage-audit:all`，不新增数据库表或迁移。自动排除保存在 Neon；生成时在同一只读事务中合并数据库自动排除与 `certitude_exclusions.json`，手动清单优先。成功复查为有链接只清除自动排除标记，不修改手动清单。删除手动 JSON 条目只在该项没有自动排除标记时恢复纳入。

排查只写数据库和报告，不运行 Git、生成或发布。报告目录包含 `report.json` 与 `certitude_exclusions.json`；文件仅列 GC 编号、状态、原因、计数和时间，不包含原始 URL 查询参数、页面 HTML、答案、Cookie 或凭据。页面 URL 仅供后端请求使用。只有完整匹配的非空描述能产生自动排除。排查直接识别描述中的 Certitude HTML 链接，包括标准图片按钮、HTML 转义参数和阶段编号；普通图片、纯图片正文、普通脚本或嵌入内容不再阻止“未引用”的判断。登录或 Premium 限制、解析错误、内容不完整、空描述、仅有未识别的 Certitude 文字或属性线索、短链接仍保留待确认。部分有效结果可独立保存，但不代表完整历史世界覆盖。

每项排查记录保存 `ruleVersion`。新版会自动补查旧规则因普通图片或交互内容而待确认的项目，即使上一批已完成，也会复用原批次补查受影响项；已确认的其他结果不因此全部重爬。不在本次 Mystery 范围内的旧待确认项目不触发升级补查。如需放弃断点并强制重新全量检查，可使用 `audit_restart`。本次补查完成后，再次手动运行仍按全量排查模式开始新一轮。

按数据需求 v1.4.1，manifest 只提供版本、生成时间、筛选范围和文件路径。范围文件不再输出采集覆盖信息、藏点的中间计算字段、出题者的重复认证总数和关系边的 GC 列表；关联藏点列表保留在玩家及出题者榜单中。生成时仍用数据库来源记录校验去重和统计结果，校验器也接受旧文件保留的额外字段。

本地可分别运行采集与生成：

```bash
python crawl_certitude.py --publication-page-limit 100 --activity-page-limit 100
python generate_certitude.py
```

本地执行并应用自动排除可运行 `python audit_certitude_usage.py --limit 0 --apply-exclusions --output-dir <报告目录>`；`--restart` 开始新一轮，不传 `--apply-exclusions` 时只做诊断。Actions 中选择 `certitude-audit`，对应的 `audit_apply_exclusions` 默认勾选。

每个地区的发布时间列表默认每次最多读取 100 页，设为 `0` 可取消页数上限；首次扫描读取到末页，后续仍遵循增量时间边界。可通过 `CERTITUDE_PUBLICATION_PAGE_LIMIT` 或 `--publication-page-limit` 调整；活动扫描同样默认最多读取 100 页，可通过 `CERTITUDE_ACTIVITY_PAGE_LIMIT` 或 `--activity-page-limit` 调整。手动 Actions 的 `certitude` 模式提供 `publication_page_limit` 输入，默认 100。扫描使用 dashboard 实际筛选和下一页链接；达到上限会保存游标供后续续扫。恢复时先重新读取地区筛选列表，再读取保存的游标。活动索引发现近期变化，失败或未完成的 checker 会保留待处理状态并在后续重试。来源时间与缓存响应信息只用于保守识别近期活动窗口；窗口边界可能重复检查少量记录，以避免漏掉边界活动。公开活动年龄是经过的秒数，不是活动发生的绝对时间；精确 `latestActivityAt` 仍来自 checker 详情页。手动 Actions 的 `certitude` 模式只采集并写入 Neon，不生成或发布文件；完成采集后，可选择 `generate` 模式生成和发布数据，该模式不会启动 Certitude 爬虫，并保留原有的用户注册时间补抓流程。`both` 模式及定时运行会执行完整链路。已核验的链接不会因单次扫描缺失而重置；未映射题目和未知角色会保留为未知状态。Certitude 静态数据不包含 Found it 状态。

采集器使用 `certitude_descriptions`、`certitude_checkers`、`certitude_snapshots` 和 `certitude_activity_scans` 四张表；也可手动执行 `sql/certitude_setup.sql` 初始化。未完成各地区首次发布时间列表遍历和静态数据生成时，生成结果不代表发现范围已完成。后续前端应先读取 `/data/certitude/manifest.json`，并在同一 `datasetVersion` 下读取其余文件。

## 数据库表

项目依赖以下主要表：

| 表 | 说明 |
| --- | --- |
| `caches` | cache 主表，包含 GC code、坐标、类型、状态、城市、发布时间、FP、owner_guid 等信息。 |
| `logs` | cache 日志表，保存各类日志事件、LogID、用户、访问日期、FTF 标记及 user_guid，不保存 LogText。 |
| `crawl_progress` | cache 网格抓取进度表。 |
| `map_cities` | 城市边界表，使用 PostGIS geometry。 |
| `user_avatars` | 玩家头像 URL 缓存表。 |
| `"user"` | 用户注册时间与首个找到 cache 国家缓存表。 |

`"user"` 表字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `user_name` | TEXT | 用户名（主键）。 |
| `guid` | TEXT | 用户 GUID。 |
| `registration_date` | DATE | Geocaching 注册日期。 |
| `reg_place` | TEXT | 分析用地域归属：通常为第一个找到 cache 所在国家；网站 Find 为 0 且数据库内 DNF 全部在 China、Hong Kong、Macao、Taiwan 中同一地区时也记为该地区。不是注册地、居住地或国籍。 |
| `fetch_status` | TEXT | 注册日期抓取状态（`ok`、`not_found`、`request_failed` 等）。国家缺失时可单独重试。 |

初始化城市边界前，需要确保 PostGIS 可用。可参考 `sql/neon_city_setup.sql` 和 `seed_map_cities_once.py`。

## 藏点爬虫

运行入口为 `python crawl_caches.py`。本地诊断脚本仍可从 `crawl_caches` 导入 `DatabaseManager`、`process_cache_item`、`safe_fetch` 等接口。

| 模块 | 职责 |
| --- | --- |
| `crawling/cache_api.py` | 账号会话、地图版本检测、地图和详情页请求 |
| `crawling/cache_parser.py` | 地区和范围过滤、字段标准化、差异比较、详情页坐标及藏主标识解析 |
| `crawling/cache_repository.py` | 查询已有记录，写入整页变更、状态和坐标 |
| `crawling/cache_status.py` | 筛选未出现的藏点，检查归档、锁定和删除状态 |
| `crawling/cache_crawler.py` | 网格分页、空页重试、藏主变更处理和坐标回填 |

每个网格每页最多 1,000 条，最多 10 页。首次请求或重试返回的网格总数超过 10,000 条时，立即停止本次爬取，不写入当前页。每页变更单独提交，数据库断线时重放该页的数据库操作，无需重新请求地图。网格扫描失败会终止本次运行，保留此前已提交的页面。所有网格完成后才核对未出现的藏点，候选超过 100 个时跳过归档检查。详情页无法判断状态时保留原记录。

## 日志爬虫

`crawl_logs.py` 和 `crawl_archived_logs.py` 保留原有命令行参数。两者共用请求、解析、日志匹配和数据库写入逻辑。

| 模块 | 职责 |
| --- | --- |
| `crawling/log_api.py` | 获取日志访问令牌、识别游客页及登录失效、请求分页并报告是否完整 |
| `crawling/log_parser.py` | 日期和 LogID 标准化、FTF 标记、日志字段提取 |
| `crawling/log_matching.py` | 同一 LogID 去重、历史记录匹配、确定需要新增、更新或移除的事件 |
| `crawling/log_repository.py` | 表结构检查、筛选藏点、写入日志及采集日期 |
| `crawling/log_crawler.py` | 普通日志的分组、范围筛选、重试与批量提交 |
| `crawling/archived_log_crawler.py`、`archived_log_summary.py` | 归档任务重试、断点保存、失败记录和变更汇总 |

同一藏点和账号的 Found it、Attended 分别保留访问日期最新的一条，同日取较大的 LogID。其他日志按 LogID 区分，同一天的多条留言可以同时保留。日志正文仅用于判断 FTF，不写入数据库。

两种爬虫都只提交完整采集的日志簿。成功读取的空日志簿可以更新采集日期。归档任务遇到分页不完整时会从第一页重新采集，耗尽该藏点的尝试次数后写入失败记录，保留旧日志、采集日期和已有断点。其他成功的藏点仍可提交。默认续跑会重采失败项，提交成功后才清除其断点文件中的失败标记。失败历史文件按行追加保存。

## 本地运行

推荐完整顺序：

```bash
python crawl_caches.py
python assign_cities.py
python crawl_logs.py
# 一次性全量日志（含归档缓存）
python crawl_logs.py --full
# 每月补齐用：无 last found 或一个月以上没有新 Found 的活跃缓存
python crawl_logs.py --full-active
# 定向重爬当前仍有日志缺少 LogID 的缓存
python crawl_logs.py --missing-log-id
python test/backfill_guids.py         # 回填 owner_guid 和 user_guid
python crawl_user_regdates.py         # 爬取注册时间 + 首个找到的国家
python generate_data.py
```

只生成静态数据：

```bash
python generate_data.py
```

小批量测试注册时间爬取：

```bash
python crawl_user_regdates.py --limit 20 --max-retries 1
```

回填 GUID：

```bash
# 检查状态
python test/backfill_guids.py --dry-run

# 回填 100 个 cache
python test/backfill_guids.py --limit 100

# 测试单个 cache
python test/backfill_guids.py --cache GC1001Y
```

补全 reg_place：

```bash
python test/fetch_first_find.py --limit 100
```

## 本地用户分析

配置 `DATABASE_URL` 后运行 `python cohort_dashboard.py`，打开 `analysis/cohort-dashboard/cohort-dashboard.html` 查看报表。同目录的 `cohort-dashboard-data.json` 包含汇总数据。可使用以下参数指定统计日期和输出目录。

```powershell
python cohort_dashboard.py --cohort-start 2017-01-01 --as-of 2026-12-23 --output-dir analysis/cohort-dashboard
```

默认统计从 2017 年 1 月 1 日起注册的用户，截止日期默认为运行当天。用户明细和质量统计在同一只读事务中读取，使用同一份数据库快照。注册留存按注册日期计算，城市分析另有以首次参与日期为起点的留存指标。观察期未满的用户不计入相应分母。

连接暂时失败时会按项目配置重试。查询或分析失败时，已有报表保持原样，排除故障后重新运行即可。两个输出文件依次写入，写入途中发生错误时应重新生成两份文件。

## 静态数据输出

沿用 `python generate_data.py` 和 `from generate_data import DataGenerator`。入口负责共享数据库连接、查询缓存、批次时间和文件发布，具体实现位于 `generation/`。

| 模块 | 负责内容 |
| --- | --- |
| `constants.py`、`database.py` | 地区、筛选条件、排名上限和数据库操作 |
| `overview.py`、`heatmap.py` | 总览、年度趋势、难度矩阵和热力图 |
| `ranking_queries.py`、`player_queries.py` | 报表使用的分组查询和诊断工具使用的单项查询 |
| `ranking_utils.py` | 并列排名、数量限制、趋势、增长率及分地区计算 |
| `player_rankings.py`、`cache_rankings.py`、`city_rankings.py` | 各榜单的筛选、展示字段和汇总数据 |
| `avatars.py` | 头像读取、缺失补抓、缓存写入和榜单头像填充 |

玩家、新人、活动和藏点榜默认展示前 50 条，末位同分最多扩展到 100 条。城市榜对应为 30 条和 60 条。排名按 1、2、2、4 的规则跳号。计算趋势时使用完整的上期排名。上期数量为零时，普通玩家榜的增长率为 `0`，新人、活动和藏点榜为 `null`。

`generate_data.py` 会输出：

| 文件 | 说明 |
| --- | --- |
| `public/data/overview.json` | 总览页数据。 |
| `public/data/player-rankings.json` | 玩家排行榜数据。 |
| `public/data/cache-rankings.json` | 藏点排行榜数据。 |
| `public/data/city-rankings.json` | 城市排行榜和城市详情数据。 |
| `public/data/generated-at.json` | 生成时间戳。 |

普通报表由 `static_publication.py` 的 `REPORTS` 统一管理。停用报表时将对应生成方法设为 `None`，保留文件名，直到所有发布目标都已清理。清单以外的文件不复制、不删除。生成和发布均检查整批报表的 `generatedAt` 是否一致。

`prepare_publication.py` 只用于工作流中的临时前端仓库副本。它会校验 Certitude 清单和 15 个范围文件，保留新版本与目标仓库清单原先指向的版本。任一检查失败时不提交、不推送。

## 系列申请邮件

管理员通知每四小时检查一次。审核结果通知按申请编号触发。两类任务分别使用工作流并发控制和数据库事务锁，同一申请的审核结果不会与其他申请共用工作流排队位置。邮件连接超时为 30 秒。

发送失败时不标记已通知。管理员通知会在下次定时运行时重试。审核结果通知可重新运行失败的任务，或手动运行 `notify.yml` 并填写原申请编号。若邮件服务器已接收邮件但数据库没有保存发送状态，再次运行可能重复发信。

## GitHub Actions

工作流默认只读代码仓库，检出代码后不保留 Git 凭据。业务凭据只提供给需要它们的步骤。部署使用独立的 SSH 密钥。

工作流文件：`.github/workflows/crawl.yml`

支持：

- 定时任务：每天 UTC 20:00 运行；每月 1 日 UTC 22:00 重爬无 `last_found_date` 或一个月以上没有新 Found 的活跃缓存日志。
- 手动运行：`mode=caches | logs | logs-full | logs-missing-id | logs-radius | both | generate | certitude | certitude-audit`。

当前流程：

- `caches`：运行 `crawl_caches.py`，然后运行 `assign_cities.py`。
- `logs`：运行 `crawl_logs.py`。
- `logs-full`：运行 `crawl_logs.py --full`，覆盖所有未删除缓存（含归档缓存）。
- `logs-missing-id`：运行 `crawl_logs.py --missing-log-id`，仅处理当前存在 `log_id IS NULL` 日志的未删除缓存。
- `logs-radius`：运行固定北京中心点 2 公里半径模式，处理所有非 404 缓存（含归档缓存）。
- 日志同步以 `LogID` 识别事件并以 API 当前字段为准；完整 logbook 出现同缓存、同用户的新 `LogID` 时，会移除 API 已不存在的旧事件。
- `certitude`：独立运行 `crawl-certitude` job，读取发布时间列表和地区活动增量，刷新匹配的验证页统计与公开名单并保存到 Neon。可用 `publication_page_limit` 输入设置每地区发布时间列表页数上限（默认 100，0 表示不限页数）；该 job 不使用 Geocaching Cookie 状态。
- `certitude-audit`：手动全量检查数据库内所有 Mystery（包括归档）的 Geocaching 描述，并发现历史上未知的 Certitude 链接。输入 `audit_limit` 默认 0（全部）、`audit_restart` 默认 false（未完成时续跑，完整完成后重新开始）和 `audit_apply_exclusions` 默认 true（关闭时仅诊断）；运行上限 360 分钟。该模式使用普通及 Premium Geocaching Cookie，恢复并保存普通账号加密会话状态，只写 Neon 和报告，不生成、发布或执行 Git 操作。
- `both`：依次运行 cache 抓取、城市归属、日志抓取、Certitude 采集、用户注册时间补抓、静态数据生成。
- `generate`：从现有数据库生成并发布普通报表及 Certitude 静态数据，不运行 Certitude 爬虫；保留原有用户注册时间补抓。
- 每日定时任务：运行完整链路，包含 Certitude 采集和 `crawl_user_regdates.py`。
- 每月定时任务：同样运行完整链路；日志阶段改为 `--full-active`，补齐 `last_found_date` 为空或早于一个月前的活跃缓存。

独立归档工作流 `.github/workflows/crawl-archived-logs.yml` 每两周运行一次。手动运行 `Archived Logs Crawler` 时，`mode=crawl` 执行归档日志抓取，可选 `limit`；`mode=diagnose-auth` 仅对归档缓存 `GC1036Q` 检查两个账号的详情页和日志接口，不连接或写入数据库。两种模式都使用两个账号各自的加密续期状态，使用已有的 `GEOCACHING_COOKIE_STATE_KEY` Secret。

需要在 GitHub Secrets 中配置：

- `DATABASE_URL`
- `GEOCOOKIE_NONPREMIUM`
- `GEOCOOKIE_PREMIUM`
- `GEODATAING_DEPLOY_KEY`

## 开发约定

离线回归测试运行 `python -B -m unittest discover -s tests -p 'test_*.py'`，说明见 `tests/README.md`。该目录中的测试会通过独立的 `Offline regression tests` 工作流自动检查，不需要数据库或账号凭据；不要对混有维护工具的 `test/` 目录进行自动发现。

普通报表会先在临时目录中完整生成和校验，再替换正式文件；生成失败不会发布已损坏的文件，普通替换异常会尝试恢复原文件。若恢复也失败，错误信息会给出保留恢复文件的目录。此机制不保证进程被强制终止时多个文件能同时切换。采集或注册资料补抓失败时，仍允许后续流程使用已有数据库内容生成，不增加网站状态提示。

- 主目录下的脚本是正式版本，用于 GitHub Actions。
- `test/` 目录用于本地测试、临时验证和实验脚本。
- 对 `generate_data.py` 的统计口径修改，应先在 `test/generate_data.py` 和相关测试中验证，再同步到主目录脚本。
- `public/`、`test/`、`.env`、`.claude/` 已被 git 忽略。
- 不要将数据库连接串、Cookie 或账号信息写入代码、README、日志或 Issue。
- Cookie 环境变量预处理时会自动最小化（仅保留 `gspkauth` 字段），避免 header 过大。
- 兼容仅复制 Cookie 值或带 `Cookie:` 前缀的完整请求头；外层引号会被移除，字段值内的编码不变。
- cache 和日志爬虫使用按账号隔离的 Cookie jar；跳转时继续携带认证 Cookie，并接收服务器返回的 Cookie 更新。不要再给这些请求手动添加固定的 `Cookie` 请求头，否则会覆盖 jar 中的新值。

## 常见问题

### Geocaching 返回登录页或 403

先运行只读诊断，不要仅根据“游客页”或 HTTP 403 就认定 Cookie 过期。详情页的 301/302 跳转可能导致固定 Cookie 请求头丢失；403 也可能来自访问限制。地图接口成功不代表日志详情页认证成功。

本地诊断（不连接数据库，不打印 Cookie、token 或页面正文）：

```bash
python diagnose_auth.py --env-file .env --compare-legacy --compare-full-cookie
# 必要时对照本地代理差异；正式爬虫仍沿用环境中的代理设置
python diagnose_auth.py --env-file .env --compare-legacy --compare-full-cookie --ignore-proxy
```

在 Actions 中手动运行 `Geocache Crawler`，选择 `diagnose-auth` 模式，可在 Ubuntu runner 上用同一份 Secrets 对比旧请求头、精简 Cookie jar 和完整 Cookie jar 三种方式，判断跳转丢失或 Cookie 精简是否影响认证。完整 Cookie 仅用于诊断对照，正式爬虫仍沿用精简策略。该模式不会抓取并写入数据库，也不会生成或推送前端数据。

诊断输出包含实际使用的变量名、运行环境、认证字段长度和分段结构、每次跳转是否带 `gspkauth`、登录/游客状态、服务器 Cookie 的有效期和是否更新，以及日志接口的返回条数。不会打印 Cookie 值、token 或页面正文。只有正式使用的精简 Cookie jar 方式检查通过才返回退出码 0。请同步本地和 Actions 的 Cookie 后再比较，避免把两份不同的 Cookie 当作环境差异。普通日志爬虫优先使用 `GEOCOOKIE_NONPREMIUM`，不存在时才读取 `GEOCACHING_COOKIE`；不读取 `REG_COOKIE`。`diagnose_auth.py` 只在明确指定 `--env-file` 时读取本地文件，并保留已有进程环境变量的优先级。Actions 诊断的两个账号都可使用各自加密缓存中服务器续期后的 Cookie。旧请求头和完整 Cookie 对照仍使用配置的原始 Cookie。

Cookie jar 能在单次进程内接受网站提供的续期。退出登录可能撤销会话，Actions 缓存也可能过期或被清理。届时仍需手动更新 Cookie。工作流不保存账号密码、不自动登录；真实登录可能要求 CAPTCHA。

Cookie 的有效期不保证会话在这段时间内一直有效；浏览器退出登录等操作可能使服务器提前拒绝复制给 Actions 的凭据。若同一账号在本地和 Actions 的三种请求方式下都失败，服务器清除了 `gspkauth`，而另一账号正常，应先重新获取失败账号的 Cookie，而不是反复重跑或修改字段。建议普通账号和 Premium 账号分别使用独立浏览器配置文件，减少通过退出登录切换账号；复制 Cookie 后保留对应会话。更新同名 Actions Secret 和本地 `.env` 后先运行 `diagnose-auth`，确认通过再恢复正常爬取。跨运行保存续期 Cookie 也不能保证恢复已被服务器拒绝的会话。

### 某个用户请求超时或耗时很长

部分用户的 profile 页面体积异常大（About 栏目嵌入大量富文本），可能导致默认超时不够。`crawl_user_regdates.py` 已使用流式读取（只取前 200KB）来避免此问题。若仍有超时，可增大 `USER_REGDATE_TIMEOUT_SECONDS`。

### 注册时间补抓运行很久

`logs` 中用户数量较大时，首次补抓会很慢。可以先用：

```bash
python crawl_user_regdates.py --limit 100
```

确认行为正常后再放开限制。

### 用户首个找到 cache（reg_place）为 NULL

执行 `python crawl_user_regdates.py` 时，符合采集条件且注册日期已成功的用户如果国家为空，会直接补抓国家。网络中断、登录失效或无法识别页面时留空，下次再试。`--missing-only` 仍只处理用户表中不存在的记录。用户名冲突会在应用数量限制前排除。

仅在页面明确显示私密时记录 `private`，明确显示零次找到时记录 `no find record`。历史已有值不自动重查。批量写入断线时，使用相同结果重连重试，最多尝试三次。登录失效会让脚本以失败状态退出，自动工作流会显示警告并继续用已有资料生成报表。

### `assign_cities.py` 报 `map_cities` 为空

说明数据库中尚未导入城市边界。先运行 `seed_map_cities_once.py` 或使用对应一次性导入脚本。
