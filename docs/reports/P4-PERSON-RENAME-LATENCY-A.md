# P4-PERSON-RENAME-LATENCY-A 执行报告

状态：**IMPLEMENTED / USER CHECKED**（CLI 合成诊断、用户指定的独立 Sol 轻度复核已完成；用户反馈浏览器测试可以，未逐项说明覆盖）。基线 f7c18b3；用户要求 CLI 验证，浏览器由用户自行测试。未访问真实图库，未提交或推送。

普通 label 改名在事务中只读取一次 PERSON_BUNDLE，按原快照构造修改后的名字、name_key、revision；别名和链接格式不变。前端成功后关闭弹窗、通知其他窗口、更新当前标题及 revision，异步读取权威人物详情，不重载人物照片；其他写操作仍走原刷新流程。可见人物目录或待整理区域按需刷新。首轮未修改搜索投影及候选索引；续测后已按下述方式批处理，事务顺序及派生契约不变。定向测试验证快照与数据库重读一致、重放及现有索引流程；本轮没有完整证明所有索引状态。

## 上轮性能证据与当时的缺口（已由下方续测补充）

隔离合成库（1 万资产，分别 100/1000/5000 个关联脸，均无已发布人脸索引、无确认图片向量），同一进程交替运行原双读取和现单读取，各 3 次服务调用中位数：6.84→6.61、54.05→47.14、300.67→267.29 ms。原实现由脚本重建，仅切换该函数；操作历史随运行增长，样本少，非严格同初始状态配对、非 HTTP 或端到端时延，不能证明稳定提速或排除回退。脚本：`$env:PYTHONPATH="$PWD\src;$PWD\tests"; .venv/Scripts/python.exe tools/benchmark_person_rename_latency.py .tmp/rename-diag/NEW-UNUSED-DIR`；输出 `test-results/rename-latency-benchmark.txt`。先前 100 脸 cProfile 观察到 523 次 SQLite execute，派生维护约 3ms / 5ms 总调用；没有已发布索引，无法断定真实主瓶颈。一次重复快照读取省去 3 条 SELECT，未量化整条链路前后 SQL 总数。

**当时未完成**：全部/部分已发布候选索引与已确认图片向量的 1 万资产矩阵、空关联对照、API/worker 排队/写锁/事务/快照序列化/投影/人脸索引分段计时、前端真实刷新和完整端到端对照；故无法判断真实等待主因、证明明显改善或无回退。共享投影及索引批处理未实施，因当前诊断不足以确定其耗时和安全收益。必须完成这些证据及按需优化后才可宣称任务完成。独立 DS-H 完整受影响面工程审查待用户手动安排；不冒称自行检查是独审。

## 验证

- `pytest -q` 指定任务卡六个人物相关集成文件及三个相关 UI 文件：70 passed，`test-results/rename-latency-final.xml`，退出 0。新增单测核对包含别名及人脸链接的快照与实际数据库一致；UI Node 测试检查改名不请求照片并更新名字与 revision。
- 人物操作日志 GC 与图库保留：70 passed，`test-results/rename-latency-retention.xml`，退出 0。
- 额外人物 regroup + 全部旧 `test_api_frontend.py`：118 passed、14 failed，退出 1，`test-results/rename-latency-extra-rerun.xml`。失败均为未改首页、搜索及地点静态内容断言；未在基线重跑逐项核实，不能写成已证实基线失败。此前误指定不存在的测试文件导致退出 4（`rename-latency-extra.xml`），未执行任何测试，后以正确文件重跑。
- 受影响 Python/test Ruff、compileall、Node 语法、diff-check 通过。未做全仓回归、模型、真实图库、真实浏览器或发行验收。

用户浏览器建议核对：人物相册内改名后标题和照片/滚动/查看器状态，返回列表名称；同名冲突和确认合并；其他窗口及可见人物工具面板同步。浏览器结果待反馈，不视为已通过。

## 2026-12-18 续测：索引状态、瓶颈及修复

在隔离合成库对同一进程交替重建原逻辑与现逻辑，各三次，采用认证后的 ASGI API、实际人物写入 Worker 和 SQLite 事务；非网络 HTTP、非浏览器，诊断用 trace 会增加开销。10,000 资产，每次分别关联 10、100、1,000、5,000 个脸和同数不同资产；索引均为无、50% 或全部发布（人脸候选和图片向量比例一致）。每次复位派生状态，但人物名称、revision、操作记录随样本递增，不是克隆数据库的严格配对。队列空闲、无后台消费者竞争。SQL 计数是 SQLite trace 回调次数（包括触发器重复执行），不是数据库往返次数。下表为 API 毫秒中位数，前→后：

| 关联脸数 | 均未发布 | 均部分发布 | 均全部发布 |
|---:|---:|---:|---:|
| 10 | 8.40→7.78 | 9.14→8.12 | 8.85→7.80 |
| 100 | 12.55→9.93 | 20.46→18.84 | 28.37→22.52 |
| 1,000 | 72.08→43.52 | 140.10→99.30 | 269.17→162.91 |
| 5,000 | 325.50→211.06 | 999.09→532.14 | 3,431.22→529.63 |

5,000 脸全部发布时，事务中位数 3426.25→525.50ms；快照读取 36.16→25.25ms，快照 JSON 序列化 22.07→20.90ms，图片投影 475.88→239.56ms，候选索引 2706.10→123.86ms，搜索队列写入 55.06→33.19ms，commit 70.21→49.28ms；SQLite trace 次数 55,035→30,084。Worker 排队 0.08→0.07ms，BEGIN 到写事务取得约 0.14→0.08ms；这些小数仅为空闲合成环境观察。各项中位数独立计算、区间嵌套，不能直接相加。操作记录写入未单独计时；序列化已分开计时。

查询计划确认原人脸 outbox 按脸取 MAX 逐次全表扫描；当前先分 400 条读取相关脸及当前 generation，按批聚合既有 revision，再调用原 `queue_candidate()` 生成事件。仍按批扫描历史 outbox，极大积压时工作量仍受历史总量影响，未改变 Schema。图片投影按资产索引分 400 条读取，沿用 `_schedule_existing()` 的同事务 retention barrier、事件生成和 pending repair；此前 EXPLAIN 显示无索引提示的 IN 可能选 state 索引扫全体 confirmed，因此限定现有 migration 0044 的资产索引。搜索资产队列仍逐项写入，5,000 脸下约 33ms，保留既有语义。

额外以 10,000 个其他人脸的既有 `PENDING` outbox 事件模拟未消费积压，无真实后台消费者：5,000 脸全部发布 API 9195.95→431.44ms，候选维护约 9,000→134.19ms，trace 55,035→30,084；完整历史数据及对照见 `test-results/rename-states-pending.log` 和 `.tmp/rename-diag/state-backlog-pending/results.json`。另做 10,000 `CONFIRMED` 历史事件对照，结果在 `test-results/rename-states-backlog.log`。模拟记录未通过真实后台消费，不能代表真实积压或并发写入。

人为阻塞 Worker 和另一 SQLite 写连接约 250ms 的验证：队列场景 API 277.18ms、排队 267.01ms、SQLite 等待 0.04ms；锁场景 API 330.99ms、排队 0.09ms、SQLite 等待 321.08ms，见 `test-results/rename-contention.log`。分别是一次故障注入观察，不说明实际图库争用。当前未验证真实浏览器刷新时间及总端到端耗时；因此不声称已找到真实图库几十秒的唯一原因，也不作延迟保证。样本小、未隔离系统噪声或后台写，不能排除所有场景回退。

复现（先为每次选择未存在的项目本地目录）：

```
$env:PYTHONPATH="$PWD;$PWD\src;$PWD\tests"
.venv/Scripts/python.exe tools/benchmark_person_rename_states.py .tmp/rename-diag/UNUSED-MATRIX
.venv/Scripts/python.exe tools/benchmark_person_rename_states.py .tmp/rename-diag/UNUSED-PENDING 10000 PENDING
.venv/Scripts/python.exe tools/benchmark_person_rename_contention.py .tmp/rename-diag/UNUSED-CONTENTION
```

每轮断言各受影响资产搜索队列、已发布人脸和已确认图片向量的事件集合、独立 revision、确定性人脸 event_id、payload checksum、PENDING_REPAIR、PERSON_CHANGED 与单次 filter revision；未发布人脸/无向量不生成多余任务。新增测试覆盖历史不同 revision、错误 generation、不存在索引、跨 400 分块、重复资产、多 generation、候选与投影中途故障事务回滚；真实候选索引及图片索引重放通过。与原有名称冲突、请求重放/冲突、旧精简回执和资产保留保护测试共同验证。结果：受影响组合 191/191、共享纠错/拆分/地点等 87/87、候选真实重放及视频脸 42/42、搜索一致性 48/48；后续新增测试为增量证据，不称一次完整全量。

新增故障注入测试前两次因测试夹具重复资产 SHA 和重复 artifact 逻辑键失败，分别保留 `rename-projection-fault.xml`、`rename-projection-fault-rerun.xml`；改用独立资产与输入 revision 后 `rename-projection-fault-rerun2.xml` 通过。原 14 项额外前端静态失败仍未逐项基线复验。当时用户浏览器验收与独立 DS-H 全受影响面审查均未完成；其后用户指定 Sol 轻度复核，结果见下。


本轮收尾时工作区出现并行的个人相册界面及其测试/文档改动，本任务未修改或覆盖这些文件；对应其他任务验收不在本报告范围。


## 独立轻度复核与头像修复

用户指定独立 Sol 轻度复核。Sol 6.2 low 只读核对了本任务代码、直接路径、关键不变量及已有 JUnit 摘要；未自行重跑测试或浏览器。发现写前照片页或人物目录请求可能迟到覆盖改名结果，且旧 request_id 重放回执可能回退已更新名称；已分别增加相册 revision/身份保护、写后失效旧目录请求、回执 revision 检查。跨窗口变更通过轻量人物详情刷新当前相册。复看确认原问题及旧回执边界已修复，未发现新的确定问题。用户选择的轻度复核不等同于 DS-H 完整受影响面工程审查；后者未进行。

用户反馈改名后当前头像消失。人物详情的原始 avatar_face_id 与相册有效头像语义不同，详情也不含 thumbnail_url；现只把详情名称和 revision 应用于当前相册，保留相册已计算的头像 ID 与缩略图。Node 行为测试模拟原始头像为空、无缩略图的详情，断言头像字段和实际 img 地址保留，并覆盖旧照片页、目录请求、旧回执及跨窗口交错。最终受影响 UI/人物相册 JUnit 43/43，`test-results/rename-review-avatar-final.xml`，退出 0；Node 语法、Ruff、diff-check 通过。浏览器由用户验收，头像和实际交互仍待用户验证。

2026-12-18 用户反馈浏览器测试可以，未逐项说明测试覆盖；真实图库后台并发、真实端到端耗时和 DS-H 完整审查仍未验证，不推断这些项目通过。用户授权提交并推送。
