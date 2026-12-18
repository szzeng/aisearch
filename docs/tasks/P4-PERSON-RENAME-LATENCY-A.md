# P4-PERSON-RENAME-LATENCY-A — 人物改名端到端性能优化

**状态：IMPLEMENTED / USER CHECKED**

**优先级：P2**

**项目类型：个人本地智能相册，轻量专项优化。**

**代码基线：** GitHub master，`f7c18b3f22fe91d588ccd41c1baabd4c1ef6eba3`（2026-12-17）。

## 一、目标

解决图库达到上万张照片后，普通人物改名需要等待几十秒的问题。

本卡只针对普通人物改名，不重构整个 PersonService，不改变人物识别算法。

最终目标：

1. 普通改名只执行必要的人物数据更新。
2. 避免重复读取和逐条数据库操作。
3. 不重新加载没有发生变化的照片列表。
4. 不让无关页面刷新阻塞改名完成。
5. 保留搜索数据的一致性和原有业务契约。
6. 明确区分 Worker 排队、数据库锁等待、业务执行和前端刷新时间。

## 二、第一阶段：完整链路性能诊断

实施前以最新 master 为准，重新检查以下文件：

- `src/photo_search/web/persons-albums.js`
- `src/photo_search/api/routes.py`
- `src/photo_search/api/context.py`
- `src/photo_search/api/person_writes.py`
- `src/photo_search/persons/service.py`
- `src/photo_search/persons/operations.py`
- `src/photo_search/persons/bundle.py`
- `src/photo_search/places/revision.py`
- `src/photo_search/indexing/store.py`
- `src/photo_search/face/processor.py`

### 1. 分阶段计时

使用 `performance.now()` 和 `time.perf_counter_ns()`，建立完整耗时记录。

前端：
- 点击保存到发出 API 请求。
- API 请求等待时间。
- 收到 API 响应的时间。
- 前端刷新开始及结束时间。
- 当前人物标题更新完成时间。

后端：
- PersonWriteWorker 入队时间。
- Worker 实际开始执行时间。
- SQLite 写事务开始及提交时间。
- 人物快照读取及构造时间。
- 人物操作记录序列化和写入时间。
- 搜索投影维护时间。
- 人脸候选索引维护时间。

分别记录：
- Worker 排队时间。
- SQLite 写锁等待时间。
- 事务实际执行时间。
- 前端刷新时间。
- 总端到端时间。

诊断数据仅用于本次测试，不增加常驻日志、数据库字段或无界性能记录。

### 2. 记录实际关联规模

不能只使用图库总照片数量作为性能指标。

需要分别记录：

- 图库总资产数。
- 当前人物关联的 face_person_links 数量。
- 去重后关联的人脸数量。
- 去重后关联的照片资产数量。
- 当前 generation 已发布的人脸候选索引数量。
- 已确认的图片向量数量。
- 当前前台写入队列等待数量。
- 后台索引及投影队列积压情况。

明确区分图库总量和当前人物的实际关联规模。

### 3. 确定真正的瓶颈

输出一份简短诊断结果，判断主要耗时属于：

A. 前端刷新。

B. 人物快照读取和序列化。

C. 搜索投影及图片索引 outbox 维护。

D. 人脸候选索引维护。

E. Worker 排队。

F. SQLite 写锁争用。

不能未经测量直接认定其中某个环节是唯一原因。

## 三、第二阶段：前端改名专项优化

重点修改：

`src/photo_search/web/persons-albums.js`

当前普通改名成功后使用通用 `refreshAfterWrite()`，会执行较大范围的页面刷新。

### 1. 为普通改名建立专用成功处理路径

普通改名成功后：

- 立即关闭改名窗口。
- 立即显示成功提示。
- 更新当前人物的显示名称。
- 更新当前人物 revision。
- 更新当前人物相册标题。
- 保留当前照片列表及滚动位置。
- 保留当前照片查看状态。

如果需要核对服务端规范化后的正式名称，允许进行一次轻量人物详情读取，但不得重新加载照片列表。

### 2. 取消不必要的完整刷新

普通改名不应该无条件执行：

- `refreshPeopleViews()` 的完整刷新流程。
- 当前人物照片重新加载。
- 不相关的待整理人脸刷新。
- 不相关的忽略人脸刷新。
- 不相关的人物合集成员刷新。

通过现有 `notifyPeopleChanged()` 等机制标记人物目录数据已变化。

当用户返回人物列表、切换到相关页面或其他窗口需要刷新时，再按需刷新。

如果人物工具面板确实处于可见状态且需要更新名称，只刷新必要的可见数据。

### 3. 保持其他操作原有流程

以下操作继续使用原有刷新逻辑：

- 人物合并。
- 人脸归属修改。
- 人物拆分。
- 人脸重新分组。
- 批量人脸整理。

不得为了普通改名优化而影响这些操作。

## 四、第三阶段：后端数据库操作优化

### 1. 优化人物快照读取

检查：

`src/photo_search/persons/operations.py`

当前 `_apply_rename()`：

- 修改前读取一次完整 PERSON_BUNDLE。
- 修改数据库。
- 修改后再次读取完整 PERSON_BUNDLE。

优化方案：

1. 修改前只读取一次完整 PERSON_BUNDLE。
2. 修改人物名称、name_key 和 revision。
3. 基于原始快照构造修改后的快照。
4. 不再重复读取没有变化的别名和人脸关联记录。

要求：

- 修改后的快照必须与重新读取数据库得到的真实结果完全一致。
- 保持原 PERSON_BUNDLE 格式。
- 保留现有 operation response 重放能力。
- 不改变 operation_id、request_id 和 payload_sha256 规则。

不得仅为了减少读取而改变持久化数据契约。

### 2. 优化搜索投影队列写入

检查：

- `_assets_of_faces()`
- `_queue_assets()`
- `publish_derived()`
- `revision.bump_filter_revision()`
- `IndexCoordinator.schedule_projection_refresh()`

当前 `_assets_of_faces()` 已经采用 400 条分块查询，不要无依据重复改造。

重点优化：

- `_queue_assets()` 目前逐个资产执行 INSERT。
- `schedule_projection_refresh()` 目前逐个资产检查 retention barrier 和已确认图片向量。
- 必要时使用批量查询和 executemany。
- 保持 asset_id 去重。
- 保留现有投影 revision。
- 保留每个资产对应的 outbox 事件及幂等语义。

对于 `schedule_projection_refresh()`，它属于共享索引模块。只有诊断确认它占据明显耗时时，才实施批量优化，并补充其他调用方的回归。

### 3. 优化人脸候选索引维护

重点检查：

- `_repair_candidates()`
- `queue_candidate()`
- `face_index_outbox`
- `face_index_entries`

当前每张脸需要分别读取人脸记录、检查当前 generation 的 entry，并安排候选索引更新。

优化方向：

1. 分块批量读取受影响的人脸。
2. 批量查询当前 generation 已发布的 entry。
3. 批量计算每张脸所需的下一 projection_revision。
4. 使用批量写入方式生成对应 outbox。
5. 批量更新对应 entry 的 PENDING_REPAIR 状态。

可以在 `face/processor.py` 中增加复用现有规则的批量接口，但不能复制一套不一致的事件生成逻辑。

必须保留：

- 每张脸独立的 projection_revision。
- 现有确定性 event_id。
- payload_checksum。
- 当前 generation 判定。
- outbox 幂等。
- PENDING_REPAIR 状态。
- 后台 replay 确认机制。

不得对未发布的人脸创建不必要的候选索引任务。

### 4. 搜索一致性不可削弱

普通改名后仍然保留现有 authority → derived 处理顺序。

必须确保：

- catalog_filter_revision 按原有规则递增一次。
- cause 继续使用 PERSON_CHANGED。
- 每个受影响资产仍然正确安排搜索投影队列。
- 已有图片向量的投影刷新仍然正确。
- 当前 generation 已发布的人脸仍然正确安排候选索引维护。
- 后台消费者仍然可以正常完成重放。

所有必须原子提交的数据库操作仍在原有 Catalog.write() 事务中完成。

不得将必要的权威数据或队列登记随意移到事务外异步执行。

## 五、第四阶段：操作记录与数据安全

本次遵循最新 P4-UNDO-SIMPLIFY-A 的产品决策。

不恢复用户撤销、人物历史面板或补偿撤销 API。

但是必须保留现有必要的内部数据：

- person_operations。
- person_operation_items。
- request_id 和 payload_sha256。
- 原操作响应重放能力。
- 必要的历史兼容和资产引用保护。

当前完整 PERSON_BUNDLE 仍可能承担上述内部职责。

因此，本任务不擅自删除、缩短或改变人物操作快照的持久化格式。

如果未来发现快照持久化本身占据主要耗时，可以提出独立的数据契约优化建议，本次先不扩大范围。

## 六、第五阶段：性能验证

使用隔离合成图库和临时数据库，不访问真实照片库。

### 1. 测试规模

以 10,000 个图库资产为主要测试环境，设置不同人物关联规模：

| 测试场景 | 图库资产数 | 当前人物关联人脸 |
|---|---:|---:|
| 小型 | 10,000 | 100 |
| 中型 | 10,000 | 1,000 |
| 大型 | 10,000 | 5,000 |

另增加一个对照场景：

图库资产 10,000，人物只关联少量照片，用于确认改名是否存在与当前人物无关的全图库扫描。

### 2. 索引状态

覆盖：

- 当前人脸候选索引全部已发布。
- 部分已发布。
- 尚未发布。
- 图片向量全部已确认。
- 部分资产没有已确认图片向量。

确保测试能够验证原有派生队列是否正确，而不是只测试一个没有索引数据的简单数据库。

### 3. 性能对比

使用同一合成数据和相同环境，优化前后进行多次测试，比较中位数。

至少输出：

- API 完整响应耗时。
- Worker 排队耗时。
- SQLite 写锁等待耗时。
- 数据库事务耗时。
- 前后快照耗时。
- 图片投影维护耗时。
- 人脸候选索引维护耗时。
- 前端刷新耗时。
- SQL 操作数量。

不预设必须提升 30% 或某个绝对毫秒数。

以减少不必要的工作、明显改善实际等待时间且不引入性能回退为验收标准。

如果主要耗时来自 Worker 排队或后台持续写锁争用，应单独报告，不擅自扩大本任务的并发调度范围。

## 七、必须通过的业务回归

### 人物改名

- 原人物 ID 不变化。
- 人脸归属不变化。
- 照片归属不变化。
- 人物头像不无故变化。
- 名称规范化规则不变化。
- revision 正确更新。

### 同名处理

- `/persons/{person_id}/label` 同名冲突仍要求显式确认合并。
- `/persons/{person_id}/name` 原有同名合并行为不变。
- 大小写比较遵循最新 P4-PERSON-NAME-CASE-A 规则。

### 幂等和兼容

- 相同 request_id 重放返回原操作结果。
- 不同 payload 继续正确拒绝。
- 原操作响应结构不变化。
- 现有精简回执和旧记录读取兼容。
- 不改变现有失效资产清理保护。

### 搜索和索引

- 搜索结果能够及时反映新人物名称。
- 搜索过滤 revision 正确。
- 图片向量投影队列正确。
- 人脸候选索引队列正确。
- 后台 replay 能正常完成。

### 前端

- 改名成功后当前人物标题及时更新。
- 不重新加载无变化的照片。
- 不丢失滚动位置和当前浏览状态。
- 返回人物列表时能够正确刷新新名称。
- 多窗口及可见人物工具面板不会继续显示过期名称。

## 八、测试范围与限制

优先复用：

- `tests/integration/test_p4_person_name_case.py`
- `tests/integration/test_p3_person_operations.py`
- `tests/integration/test_p3_person_api.py`
- `tests/integration/test_p4_person_write_worker.py`
- `tests/integration/test_p4_foreground_catalog_write_lane.py`
- `tests/integration/test_p4_person_albums.py`

增加必要的批量投影、人脸候选索引及前端刷新专项测试。

执行：

- 相关定向 pytest/JUnit。
- Ruff。
- compileall。
- 相关 JavaScript `node --check`。
- `git diff --check`。

不要求：

- 全仓压力测试。
- 30 万张照片专项测试。
- GPU 或模型重新运行。
- 人脸向量重算。
- 数据库 Schema 迁移。
- 新增 Worker 或线程池。
- 修改 SQLite WAL、busy_timeout。
- Windows EXE 重新构建。
- 访问真实个人图库。
- 对真实人物进行批量改名。

## 九、最终交付

提供：

1. 改名前端到后端完整耗时对比。
2. 真正的主要性能瓶颈。
3. 优化前后 SQL 操作数量。
4. 修改文件及关键优化说明。
5. 前端是否消除了无关刷新。
6. 搜索投影及人脸索引一致性结果。
7. 幂等及旧数据兼容验证结果。
8. 测试结果、失败项及未验证范围。

如果优化后仍然存在较长等待，必须指出剩余瓶颈，不允许用 API 提前返回成功掩盖实际任务未完成。

## 十、执行纪律

- 本卡只针对普通人物改名。
- 先诊断，再优化，不盲目重构。
- 不改变人物合并、拆分和人脸纠错逻辑。
- 不引入新的架构。
- 不增加数据库 Schema。
- 不访问真实图库。
- 不提交、不推送、不创建 PR。
- 完成后停止，不自动扩展到其他人物操作。

**完成标准：普通人物改名不再触发不必要的全量刷新，后端数据库操作得到有效优化，原有搜索一致性、操作幂等和数据安全保持不变。**

**用户已要求执行；不提交、不推送、不操作真实图库。浏览器由用户自行验证。**
## 执行前性能设计
- 链路与风险：保存到 API、写队列、事务及页面可见更新；工作量随人物关联脸 K 和资产 A 增长，逐项查询与重复快照可能放大。
- 做法与边界：先用隔离合成库测量，保留事务、操作快照及派生队列语义；仅有证据时修改共享索引路径，复用既有预算，不设臆造时限。
- 验证与停止：定向 JUnit、同数据前后性能对照和 CLI 检查；浏览器由用户验收、独立 DS-H 受影响面审查待完成，缺项不标 PASS；不扩展至真实库或其他操作。
- 验证按 V3.1 §3.2/3.4 覆盖人物、索引、幂等和恢复；本范围无全量回归触发。


## 执行结果（2026-12-18）

**IMPLEMENTATION PARTIAL / VALIDATION PENDING**：已完成单次快照读取和改名专用前端刷新；目标 JUnit 70/70，操作日志与保留 70/70；额外旧前端静态断言 14 失败未逐项基线复验。合成服务层小样本对照不足以判断完整链路瓶颈或完成规定性能矩阵。浏览器由用户验收，DS-H 独立完整受影响面审查待完成；无 PASS。详见 [报告](../reports/P4-PERSON-RENAME-LATENCY-A.md)。


## 索引状态续测结果

合成 10,000 资产、10/100/1,000/5,000 脸及无/部分/全部索引；另测 10,000 人脸待处理事件和人工 Worker/SQLite 争用。候选修复与图片投影已按批读取并保留事件/屏障及原子性，相关定向、共享调用方、故障回滚与重放测试通过，详细计时和原始证据见[报告](../reports/P4-PERSON-RENAME-LATENCY-A.md)。真实浏览器、真实图库后台并发及独立 DS-H 审查待验，故仍为 VALIDATION PENDING。


## 用户指定轻度复核及头像修复

独立 Sol 6.2 low 发现迟到照片/目录响应及旧回执回退问题；均已修复并经同一复核者复看。用户反馈头像消失：轻量详情仅更新名称/revision，保留相册有效头像；增量 JUnit 43/43、Node/Ruff/diff-check 通过。轻度复核不等同 DS-H 完整审查，后者未进行；用户浏览器检查待完成。详见[报告](../reports/P4-PERSON-RENAME-LATENCY-A.md)。


## 用户浏览器反馈

用户反馈浏览器测试可以，未逐项说明覆盖，并授权提交推送。真实图库后台并发、真实端到端耗时及 DS-H 完整审查未验证；其他边界见[报告](../reports/P4-PERSON-RENAME-LATENCY-A.md)。
