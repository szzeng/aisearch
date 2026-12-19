# P4-CATALOG-IO-PRIORITY-UNIFY-A — 执行报告

状态：**IN PROGRESS / VALIDATION PENDING**。基线 HEAD `45018eb547b8c726bd1f00e8aabe886bd506edc8`；未提交、未推送。原有发布文档改动保留。此报告是阶段性结果，不代表全项目资源治理完成。

## 访问路径盘点（初步）

| 主要入口 | 类型 / 分类与执行位置 | 连接、保护与决定 |
|---|---|---|
| Catalog `db.py` / `sqlite_io.py` | P0–P3 混合；调用者所属线程 | 每个 Catalog 的连接及锁；`BEGIN IMMEDIATE` 仅 BEGIN BUSY 有界重试，事务体和 COMMIT 不盲重试；保留。 |
| 搜索、普通浏览、时间轴、回忆、地图、人物及合集主要查询 | 用户等待 P1；Catalog 两线程查询池；搜索可能使用投影写 | 每次任务线程自有连接，取消时 interrupt，关闭时 drain；来源明细单独准入，回忆有界查询与身份/修订缓存；保留。全部调用链和慢聚合竞争尚未测完。 |
| 人物、收藏、普通/人物合集、图库注册及重命名 | P1；前台写 Worker | 有界队列，线程自有 Catalog，接受后即使 HTTP 取消仍完成；本轮仅队列分级。 |
| 图库统计 reserve/save | P3 可重建持久化，线程写 Worker；用户手动刷新等待读取结果 | 读取与持久化分离，保存失败不遮蔽读取；本轮为人工写保留排队容量及有界优先。 |
| 百度坐标批量保存/自动开关 | 来源可能为用户或自动；写 Worker | 不将业务事实当可丢弃缓存，暂保留原分类；实际流量待测。 |
| 地点创建、修改、单项/批量人工关联 | P1；本轮转入写 Worker | 同一 PlaceService 事务、revision、outbox 投影，线程自有连接；原请求侧初始化保留。实际启动恢复仍可能同步执行。 |
| 智能合集改名、删除、排除及恢复排除 | P1，写 Worker | 沿用实例身份、revision、事务和人工排除语义；进入既有有界写队列。 |
| 智能规则创建/替换、搜索保存、图库删除、扫描登记、调度控制 | P0/P1 混合；部分 async 路由直接同步访问 | 创建/替换依赖会话、规则校验及持久发布；扫描登记/控制涉及生命周期。仍可能阻塞事件循环，不能机械迁移；保留待进一步分析。 |
| 扫描、文件哈希、内容绑定 | P2，后台线程；SQLite 与原图磁盘 I/O | 多处有界写事务及扫描恢复；文件读取、哈希和锁持有范围尚需逐路径及争用验证。 |
| 语义建库、索引 outbox、搜索投影 | P1/P2 混合，后台及搜索工作线程；SQLite + LanceDB | `process_batch` 的 authority 复查、引擎写与确认在一个写事务中，以保持 revision 次序；不可机械拆分或中途让步。后台批次公平性未证实。 |
| 人脸检测/索引、OCR、拍摄时间、GPS/地点解析 | P2，任务执行及线程自有 Catalog | 结果写和领取/确认/lease 控制不可一概降级；完整资源锁顺序和各阶段争用尚未覆盖。 |
| 缩略图/预览、清理、备份和维护 | P1/P3、P0/P2 混合；媒体/磁盘与后台路径 | 原图、缓存和备份 I/O 不等于 SQLite 锁等待；未做 HDD 或真实库观察，逐路径盘点未完成。 |

查询池排队、API 事件循环、BEGIN 等待、SQL、事务持锁、COMMIT、LanceDB、磁盘和 GPU 是不同成本；当前没有完整逐段测量，不能归因于某一个锁。已有查询指标 `catalog_queue_ms` 和 SQLite BEGIN BUSY 错误详情继续使用；本轮未增加常驻诊断。持锁者未知时不能推断。

## 发现与改动

1. 原写 Worker 4 个等待位置全部可被统计占用，且 FIFO 使已排队统计先于人工操作。确定性夹具的两项新断言在基线均失败；修改后最多 3 个总等待位置可被辅助统计填充，剩余 1 个保留给普通写；类内 FIFO，连续最多两次普通写后给等待中的统计一次机会。已执行事务不抢占，所有已接受 Future 仍 drain。百度坐标不作辅助分类。
2. 地点创建、修改、人工关联和批量关联原先直接在 async handler 内运行同步 SQLite 写，锁等待可阻塞事件循环。改为复用已有 Worker；请求侧初始化、验证和 PlaceService 内原事务/投影不变。
3. `IndexCoordinator.process_batch` 内 LanceDB 与 SQLite 同处关键事务以保护版本顺序；本轮不拆事务。尚未证明实际后台连续写造成前台饥饿，也未实施 B2 协调，不把该项判定为已解决。

## 验证及边界

- 原始失败：`test-results/catalog-priority-baseline.xml`，两个目标断言失败；已按改动后定向重跑通过。
- 最终受影响组合：`test-results/catalog-priority-final.xml`，62 passed；含人物 Worker、收藏、统计持久化、地点 API 和新队列测试。共享回归 `test-results/catalog-priority-shared.xml`，21 passed，含人物/地点交错、地点流程、BUSY、读取消和投影争用；两组为不同选择的组合证据，不称全量测试。
- 独立合成 SQLite 写竞争：`test-results/catalog-priority-background.xml`，1 passed；一次人物改名耗时约 5.8 ms，期间观察到 56 次模拟后台空更新提交。此为单次本机观察，不是生产扫描/索引基线、稳定加速比或延迟保证；真实后台推进及持续流量公平性仍未验证。
- 地点写锁测试曾首次出现持锁线程超时警告，原因是测试在持锁期间首次调用请求侧初始化；修正测试预初始化后包含在 62 项最终组合中，无该警告。此发现也说明首次初始化/恢复本身可能同步阻塞，不能把修复扩展宣称到启动路径。
- 复现命令：`.venv/Scripts/python.exe -m pytest -q tests/unit/test_catalog_write_priority.py tests/integration/test_p4_person_write_worker.py tests/integration/test_p4_foreground_catalog_write_lane.py tests/integration/test_source_statistics_persistence.py tests/integration/test_p2_place_api.py tests/integration/test_p4_place_map_api.py tests/integration/test_p2_place_dataset_api.py --junitxml=test-results/catalog-priority-rerun.xml --basetemp=.pytest-tmp/catalog-priority-rerun`。其他原始 XML 保留于 `test-results/`。Ruff 和 `git diff --check` 通过。
- 阶段性尚缺（下文继续验证已有补充）：真实后台建库与搜索/浏览/人物写的联合确定性复现；耗时查询与普通浏览争用；各后台阶段公平性、前后锁等待/持锁/COMMIT 分段；完整访问矩阵；地点、人物、统计和共享队列受影响面**独立** Sol / low 复核；真实设备/HDD/GPU/真实图库未验证。本轮未访问真实图库、未运行发布级全量。
- `P4-CATALOG-CONCURRENCY-STABILITY` 与 `P4-FOREGROUND-WRITE-FAIRNESS-A` 历史 B2 状态不变；新结果不足以关闭 B2 或专项。


## 继续验证与复核准备

- 生产扫描路径：使用项目内合成照片，确定性暂停在第一个文件已处理后的安全边界，扫描仍 active 时完成健康、普通浏览、人物浏览、文本搜索和人物改名；释放后四个文件处理完毕、扫描成功。另一测试在真实扫描文件处理的 SQLite 写事务内人工设置屏障，确认人物写已进入 BEGIN 等待，健康及普通浏览成功；释放后人物写提交且扫描成功。该人为持锁实验是功能与恢复证据，不证明真实磁盘负载的延迟或长期公平性。
- 来源明细准入、取消、普通浏览余量，查询排队取消与 SQLite interrupt，以及搜索投影有界争用回归纳入合并测试。其他高耗时查询同时占满两个查询 worker 仍可能造成排队，未证明所有查询都有优先级；不盲增线程。
- 统计队列补充确定性持续入队：不断补充人工操作时，等待中的统计按最多两次连续人工写获得机会；FIFO 与已接受写的关闭 drain 保留。
- 地点人工关联：请求取消后操作提交，重试命中原操作，revision 只增加一次；另一次取消后关闭仍完成写入并释放 Worker。既有地点与人物交错、批量、revision、投影规则回归保留。
- 智能合集改名、删除、排除和恢复排除迁入现有写 Worker，保留事务、实例及 revision 判定；写锁下改名等待时健康 API 可用。智能规则创建/替换、搜索结果保存仍含同步事务，涉及会话凭证、依赖校验、发布结果和生命周期，未机械拆开；scheduler 暂停/恢复仍同步写，P0 控制不能简单塞入会被普通业务占满的队列，需单独治理。
- 首次智能合集完整组合 `test-results/catalog-priority-smart.xml` 中心跳用例因 `lease_until_ms` 余量 32ms 低于断言要求 40ms 而失败；同时间另一组合在运行，但根因未证实。串行重跑 `test-results/catalog-priority-smart-rerun.xml` 为 54 passed，未更改该测试。保留首次失败。
- 当前实验没有复现普通后台连续写令前台长期饥饿，且仍无真实索引 drain 长时争用基线；不据此断言所有后台阶段公平。未改 B2、SQLite 锁序、后台 lease 或 LanceDB 确认协议；未测真实 GPU、机械硬盘及真实图库。

### 当前最终代码的验证

- 串行合并受影响套件 `test-results/catalog-priority-final-continued.xml`：**153 passed，0 failed，0 skipped**；一条既有 pytest JUnit `record_property` 格式警告，不影响断言。覆盖写 Worker、地点与人物 API、统计缓存、读池取消、来源明细、BUSY/投影争用和智能合集。
- `test-results/catalog-priority-outbox.xml`：3 passed，真实 LanceDB 合成夹具覆盖 outbox drain 与前台写竞争、扫描并发及崩溃窗口重放；不代表真实模型或大规模吞吐。
- 前述心跳失败保留原始 XML；最终串行合并套件通过，但触发原因仍未确认。Ruff、`git diff --check` 通过。
- 需要独立审查全部当前变化，核对队列公平性、取消后持久化/关闭、地点 revision/outbox、智能合集身份/revision、扫描屏障与测试边界。尚未声称 Sol / low 审查已完成。


## 补充：写队列对照和用户追加界面改动

- 复现命令：`.venv/Scripts/python.exe tools/diagnostics/catalog_priority_queue_probe.py --output test-results/catalog-priority-queue-comparison.json`；以 Git `45018eb` 中原 Worker 对照当前 Worker，交替各 6 次，同一合成场景人为设置可重建统计任务 50ms。释放当前活动写后，旧版顺序为活动→统计→人工，人工队列等待中位数 **60.584ms**；新版顺序为活动→人工→统计，中位数 **0.032ms**。该差异来自刻意设置的阻塞夹具，仅说明队列先后次序，不是端到端、真实 SQLite 锁持有、真实图库或稳定加速比；原始样本见 JSON。SQLite 本轮没有实施 B2 协调或改变事务，不能声称 SQLite 锁等待已优化。
- 独立复核已覆盖此前代码变更，未发现明确阻断缺陷；使用实际当前模型，**Sol / low 档位未核实**。复核指出真实持续建库公平性、重查询争用和各阶段等待/锁持有的完整前后证据有限；此前心跳时间断言首次失败后重跑通过，根因仍未知。新增对照脚本与界面变更的独立增量复看通过；模型档位未核实。
- 按用户追加要求移除普通/智能照片合集的“合集帮助”折叠说明，并删除无用 DOM 更新。前端定向组合 `test-results/catalog-priority-collection-help.xml` 26 passed。用户明确指定后续浏览器验收由其本人执行；本人此前仅在空的隔离合成图库查看了普通合集，未检查智能切换及窄窗口，整体浏览器验收 **PENDING**。


最终独立增量复核：队列对照的基线来源、交替样本与报告口径一致；合集普通/智能切换及加载代码保留。未发现阻断问题；审查模型/推理档位无法核实，不能称为 Sol / low 审查。用户自行进行浏览器验收。


## 继续执行：outbox 实际争用与 BUSY 分类缺陷

- 新增 `tests/integration/test_p4_02a_maintenance_entry.py::test_person_rename_waits_for_active_outbox_batch_and_both_finish`：使用 40 资产和 6 个合成 outbox 事件的真实 LanceDB 夹具，以事件屏障保证 apply 事务内确实有前台人物 `BEGIN IMMEDIATE` 等待；释放后人物修改成功、3 批 6 条全部确认、线程关闭。`test-results/catalog-priority-outbox-person.xml` 1 passed；一次观测人物总耗时 76.037ms，drain 7 次事务持有中位 1.190ms、最大 23.492ms（含人为屏障），BEGIN 等待中位 0.020ms、最大 0.041ms；样本很小且有人为阻塞，不代表真实延迟保证或跨阶段公平。
- 已确认现有共享函数 `indexing/maintenance.py:is_busy_rejection` 只看错误文本及部分错误类型，没有校验 `details.phase` 和 `sqlite_errorcode`；其被索引 drain 的重试和 `search/documents.py:catch_up` 的 LAGGING 降级共同使用。可将 COMMIT/事务体的 `database is locked` 误识别为 BEGIN 争用；搜索可吞掉模拟 COMMIT 失败，索引维护则可能把事务已运行后的失败按可重试拒绝处理。故障注入 `test-results/catalog-priority-busy-baseline.xml` 为 2 passed、6 failed，临时复现代码 `.tmp/catalog-priority-busy-probe.txt`；是当前基线已确认缺陷，不是本轮代码导致。
- 本卡要求不改变现有 BUSY 分类，并要求改变重要事务恢复协议时单独确认，因此未擅自修改该共享判断。拟收紧为 `CATALOG_UNREADABLE` 且阶段为 `begin_immediate` 且 SQLite 主码为 `SQLITE_BUSY`（含扩展码），其他阶段/缺少码时原样抛出；须覆盖生产 outbox 的开始失败、提交失败及恢复，搜索 LAGGING 与错误传播，兼容原有测试桩，并对完整受影响面独立审查。该重要数据安全问题未解决，专项不得 PASS。
- 继续盘点：拍摄时间 `enqueue_targets` 在一次事务中遍历输入目标，目标数可能随图库增长；OCR GPU 调度会在模型槽内进行部分持久控制操作，lease 续期另有线程。二者未作机械重排或拆事务；实际规模下持锁和模型槽竞争未测。人工事实、索引版本、任务 lease 与锁序保持原样。


## 用户确认后的 BUSY 分类修复

用户明确授权收紧重试判断：仅 `CATALOG_UNREADABLE`、`phase=begin_immediate` 且 SQLite 主错误码为 `SQLITE_BUSY`（包括扩展码）视作事务开始前争用；COMMIT、事务体、`SQLITE_LOCKED`、没有结构化证据和其他异常向上报告。保留 `BUSY_MARKERS` 导出供兼容，但不再使用消息文本决定重试。Catalog 事务本身及 LanceDB/outbox 处理顺序未更改。

- 故障注入原始基线 `test-results/catalog-priority-busy-baseline.xml`：2 passed、6 failed；当前修复后 `test-results/catalog-priority-busy-targeted.xml`：14 passed。搜索故障注入在事务体执行后、真正提交前抛出模拟 COMMIT BUSY，核对事务回滚和错误传播；LanceDB 合成夹具在实际 apply 之后/SQLite 提交之前注入并回滚，核对无自动重试、待处理状态、后续单独恢复、无重复向量。故障为注入模拟，未声称模拟了所有 SQLite COMMIT 模糊结果。
- `test-results/catalog-priority-busy-regression.xml`：67 passed、0 failed、0 skipped；覆盖 outbox 维护全套、搜索投影争用、Catalog 写故障、扫描恢复与人物地点交错；`test-results/catalog-priority-busy-incremental.xml`：新增缺失结构化证据/不同错误类型 1 passed。两者为组合证据而非一次 68 项单次套件。旧测试故障桩增加真实 Catalog BEGIN 错误包含的结构化字段，未删断言。首次失败 XML 保留。Ruff 与 diff-check 通过。
- 此次错误判断影响索引维护重试及搜索 LAGGING 两个消费者；相关代码和新测试需按用户要求做最终独立完整受影响面复核。此前其他代码的独立审查不自动覆盖这次修改。浏览器由用户自行验收；真实持续建库与硬件规模不作承诺。


### 独立复核发现与修复：恢复错误遮蔽原错误

- 首轮独立复核发现：apply 事务体或 COMMIT 报错后，如果 revert 的 BEGIN 也报 BUSY，后者会遮蔽首个错误，使维护层仍可能自动重试。已通过故障注入复现，`test-results/catalog-priority-revert-baseline.xml` 失败记录保留。
- `process_next` 与 `process_batch` 都在 revert 失败时保留原始 CatalogError，并将 revert 异常作为 cause；非 Catalog 事务体错误沿用 `INDEX_SUBMISSION_FAILED` 包装并附恢复失败提示。IN_FLIGHT 事件遵循已有 claimable 恢复路径，不引入新事务或索引协议；本轮不猜测提交是否成功。
- 合成 LanceDB 故障注入覆盖单条/批量、Catalog COMMIT 错误/非 Catalog 事务体异常、revert BEGIN BUSY、无自动重试、IN_FLIGHT 保留、后续独立重放及索引无重复。`test-results/catalog-priority-busy-final.xml` **72 passed，0 failed，0 skipped**，覆盖索引提交/修复、outbox 幂等恢复、索引维护、搜索投影和 Catalog 锁故障；此前扫描组合 67 项属于旧代码下未受本次 store 修改影响节点的组合证据。Ruff、diff-check 通过。模拟在真实 SQLite 提交前注入错误，不能证明操作系统或硬件真实 COMMIT 不确定结果。
- 首轮独立复核的阻断问题已修，复核者已独立复看单条/批量错误链、IN_FLIGHT 恢复和 72 项 JUnit，未发现新增阻断问题；审查实际模型与推理档位无法核实。用户自行浏览器验收与真实设备观察仍待完成。

当前状态：**IMPLEMENTED / VALIDATION PENDING**。本次 BUSY 修复及独立复看完成；用户自行浏览器验收、真实持续建库公平性和硬件观察仍未完成，不声明专项完整 PASS。
