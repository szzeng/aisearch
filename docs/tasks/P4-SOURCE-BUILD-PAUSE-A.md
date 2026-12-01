# P4-SOURCE-BUILD-PAUSE-A — 单图库建库暂停与恢复

**优先级：P1**

**项目性质：个人项目，优先简单、可靠、易维护。**

**执行基线：最新 master。**

**实施方式：现有建库流水线增量改造，不重构任务调度架构。**

## 一、目标

为图库管理中的单个图库增加：

- 暂停建库
- 继续建库

用户可以在建库过程中暂停后台任务，让 GPU 和其他计算资源得到释放；需要时继续执行。

核心要求：

1. 暂停不是取消，不能将任务标记为 FAILED。
2. 已经完成的工作必须保留。
3. 恢复后继续未完成的工作，不重复处理已经确认的照片。
4. 暂停期间不能长期占用 GPU 后台资源。
5. 扫描任务租约不能因暂停而过期。
6. 暂停、恢复、关闭之间不能引入新的死锁。
7. 不增加数据库表和 schema 迁移。

## 二、实施范围

本次仅支持：

- 单个图库。
- `POST /library/refresh` 的 `mode="build"`。
- 来源卡上正在执行的单图库建库任务。

明确不支持：

- 全部图库建库的暂停。
- 多图库合并建库的暂停。
- 日常快速刷新 `mode="refresh"`。
- 独立完整校验扫描 Runner。
- 搜索模型候选建库任务。

注意：不要与搜索模型管理中已有的模型候选暂停功能混为一谈。本任务针对的是图库来源的建库流水线。

## 三、实现设计

### A. 暂停控制器

重点文件：

- `src/photo_search/api/refresher.py`
- `src/photo_search/refresh/state.py`

复用现有 `LibraryRefresher` 单 Worker 架构。

增加独立的协作式暂停控制，建议使用线程安全的 `threading.Condition`。

不直接复用现有 `_cancel`。

区分三个状态：

| 状态 | 含义 |
|---|---|
| RUNNING | 正常执行 |
| PAUSING | 已收到暂停请求，等待安全检查点 |
| PAUSED | 已到达安全检查点，正在等待恢复 |

这些是运行控制状态，单独通过 `pause_state` 暴露。

不把 `PAUSED` 加入原有建库终态，也不改变 `SCANNING / INDEXING / SEARCH_READY / ENRICHING / COMPLETE / FAILED` 的原有含义。

要求：

1. 暂停请求只设置状态，不强制终止线程。
2. Worker 在安全检查点进入等待。
3. `Condition.wait()` 等待时必须释放 Condition 内部锁。
4. 恢复请求唤醒原 Worker，继续原来的执行流程。
5. 暂停与恢复重复调用必须幂等。
6. 暂停与建库自然完成发生竞态时，最终状态必须正确。
7. 程序关闭时必须能够唤醒暂停中的 Worker。

不新增独立后台线程执行暂停心跳。

### B. 扫描阶段与租约保护

重点文件：

- `src/photo_search/ingestion/scanner.py`
- `src/photo_search/jobs/queue.py`

这是本任务最重要的安全部分之一。

当前扫描器已经有：

- `cancel_check`
- `_Execution.maybe_extend()`
- `jobs.heartbeat()`
- 文件哈希分块检查点

默认任务租约为 120 秒。

现有 `ScanInterrupted` 会保留 RUNNING 任务及原租约，不能直接拿来实现暂停，否则立即恢复可能遇到 `LEASE_CONFLICT`。

要求：

1. 为暂停增加独立检查机制，不改变现有取消语义。
2. 文件枚举在安全批次边界检查暂停。
3. 哈希在读取分块边界检查暂停。
4. 文件稳定性等待期间支持暂停。
5. 暂停期间使用当前扫描 Worker 自身的短事务续租。
6. 复用 `_Execution.maybe_extend()` 和 `jobs.heartbeat()`，不重新设计租约协议。
7. 暂停等待期间不得持有 SQLite 写事务。
8. 恢复前确认当前任务仍有有效提交资格。
9. 续租失败时必须安全退出，不能让失去租约的旧 Worker 继续写入。

心跳通过现有 Worker 的定时等待机制执行，不创建额外心跳线程。

等待间隔必须根据租约长度设置，不能固定使用超过租约安全余量的时间。

单次不可中断的系统文件 I/O 不强制打断，完成当前安全操作后再暂停。

### C. Semantic 与 GPU 资源释放

重点文件：

- `src/photo_search/refresh/pipeline.py`
- `src/photo_search/runtime/background_slot.py`
- `src/photo_search/indexing/semantic.py`

当前语义建库使用持久 backlog 和分批处理。

要求：

1. 图片分类分页之间支持暂停。
2. 编码批次完成后支持暂停。
3. 暂停时先退出当前编码资源作用域。
4. 释放 `BACKGROUND_MODEL_SLOT` 及需要释放的 Encoder Worker。
5. 不得持有 GPU 资源进入长时间暂停等待。
6. 恢复后重新取得资源，并根据持久 backlog 继续处理。

特别注意：现有语义编码可能在多个批次之间持续持有模型资源。不能简单地在原循环中增加阻塞等待。

应采用最小改动，使暂停时能够先退出资源作用域，再等待恢复；未暂停时不应因为额外释放、重载模型而明显降低正常建库效率。

### D. Face 与 OCR

重点文件：

- `src/photo_search/refresh/pipeline.py`
- `src/photo_search/face/service.py`
- `src/photo_search/ocr/service.py`

这是另一个必须认真处理的部分。

当前 Face 刷新路径可能在整个处理期间持有后台模型资源；OCR GPU 路径也存在批次内持有资源的情况。

要求：

**Face**

- 当前图片处理完成后检查暂停请求。
- 不能在持有 `BACKGROUND_MODEL_SLOT` 时等待恢复。
- 需要将长时间连续处理调整为可在安全任务边界退出资源作用域的执行方式。
- 恢复后重新进入 Face 处理流程，利用现有任务幂等机制继续。

**OCR**

- CPU OCR 在当前任务完成后支持暂停。
- GPU OCR 在当前图片任务完成后检查暂停。
- 退出 GPU 资源作用域后才进入暂停等待。
- 未完成的任务保持可恢复状态。
- 不改变现有 CPU/GPU fallback 和任务租约协议。

不要为了暂停重写 Face/OCR 调度系统。

### E. 其它增强阶段

检查当前建库流水线实际执行的：

- 缩略图
- 拍摄时间
- GPS
- 地点解析及相关地点数据更新

优先复用现有分页、任务队列和 `_drain()`。

对于连续执行多个任务的循环，增加安全检查点。

对于没有内部检查点的单次处理，允许完成当前操作后再暂停。

不能在 SQLite 事务内部等待暂停。

不要求打断单张图片处理，也不需要为暂停而重新设计这些处理器。

### F. API

重点文件：

- `src/photo_search/api/routes.py`
- `src/photo_search/api/models.py`
- `src/photo_search/api/refresher.py`

新增：

- `POST /api/v1/library/refresh/pause`
- `POST /api/v1/library/refresh/resume`

请求携带 `source_id`。

服务端必须验证：

1. 当前存在活动建库任务。
2. 当前 `mode="build"`。
3. 当前任务恰好对应一个图库。
4. 请求的 `source_id` 与当前任务完全一致。

不符合条件时返回明确的 HTTP 409。

重复暂停和恢复应当幂等。

现有：

`GET /api/v1/library/refresh`

增加 `pause_state` 字段。

暂停时：

- `running=true`
- `worker_alive=true`
- `pause_state=PAUSED`

不能将暂停中的任务伪装成已经结束。

不新增独立状态查询接口。

### G. 前端

重点文件：

- `src/photo_search/web/app.js`
- `src/photo_search/web/index.html`

在正在建库的单图库来源卡上增加一个暂停/继续控制按钮。

| 状态 | 显示 |
|---|---|
| RUNNING | 暂停建库 |
| PAUSING | 正在暂停…（禁用） |
| PAUSED | 继续建库 |

要求：

- 仅对当前正在执行的单图库建库显示该按钮。
- 其他图库及排队任务不显示错误的暂停操作。
- 已暂停时明确显示「已暂停」。
- 保留原有进度数据。
- 暂停期间不显示建库失败。
- 恢复后使用现有 `pollRefresh()` 轮询机制。
- 保留请求失败反馈。
- 不重复创建按钮和轮询器。
- 不影响窄屏布局。

## 四、并发与死锁防护

必须遵守以下原则：

1. Condition 等待期间释放 Condition 锁。
2. 不在 SQLite 读写事务内部等待暂停。
3. 不在 `BACKGROUND_MODEL_SLOT` 持有期间等待暂停。
4. 不在 `ModelResourceGate` 独占期间等待暂停。
5. 暂停等待不能阻塞其他前台请求。
6. 不增加全局锁，不改变原有锁顺序。
7. 不允许恢复请求创建第二个 Worker。
8. 不允许旧 Worker 和新 Worker 同时执行同一个扫描任务。

特别检查暂停控制器与以下对象的锁顺序：

- `LibraryRefresher._lock`
- `RefreshStatus` 内部锁
- SQLite Catalog 写锁
- GPU 后台资源锁

不要在持有其中一把锁时调用可能等待另一把锁的阻塞操作。

## 五、生命周期与状态恢复

暂停状态只保存在当前进程内存。

不增加数据库持久化暂停标记。

正常暂停和恢复：

- 保留原 `refresh_id`。
- 保留当前扫描任务身份。
- 保留已完成的任务结果。
- 不清空待处理任务。
- 不重新创建扫描任务。

程序正常关闭：

- 设置原有关闭取消信号。
- 唤醒暂停等待中的 Worker。
- 继续使用现有安全关闭及资源清理流程。

程序异常退出或被强制终止：

- 不要求保留 PAUSED UI 状态。
- 已提交的任务结果保持不变。
- 尚未完成的任务由现有恢复机制处理。
- 不强行清除尚未过期的租约。

## 六、验收测试

个人项目只做定向测试，不要求全量压力测试。

建议使用 20～50 张合成照片和 Fake Encoder。

必须验证：

1. 单图库建库期间能够进入 PAUSING 和 PAUSED。
2. 暂停期间进度不继续推进，已完成数据不丢失。
3. 暂停期间前台浏览、搜索和人物修改正常。
4. Semantic 暂停时后台模型资源已释放。
5. Face/OCR 暂停时没有长期占用后台 GPU 执行槽。
6. 扫描暂停超过测试租约安全窗口后，任务仍由原 Worker 合法持有；恢复后同一 `scan_id`、`job_id` 正常完成。
7. 恢复后已确认的照片不重复编码。
8. 快速连续点击暂停和恢复不会产生状态错乱或重复 Worker。
9. 暂停与自然完成同时发生时不会出现错误终态。
10. 暂停期间关闭程序能够唤醒 Worker，不会无限等待。
11. 其他排队建库任务不会在当前任务暂停时意外启动。
12. 日常刷新和完整校验扫描原有行为不变。

可以通过事件注入和隔离 SQLite 验证锁释放、租约续期及恢复。

不要求：
- 30 万照片压力测试。
- 真实 GPU 长时间运行。
- 真实图库测试。
- 全量 pytest。

## 七、验证与交付

运行：

- 新增暂停/恢复定向测试。
- 受影响的现有扫描、刷新、Face/OCR 测试。
- Ruff。
- Python compileall。
- Node.js `app.js` 语法检查。
- `git diff --check`。

保留 JUnit 结果。

不得删除或弱化既有测试。

如果发现需要修改数据库租约协议、统一 Runner 或重构 GPU 资源系统才能实现，先停止并报告，不得扩大本任务范围。

## 八、明确不做

- 不增加数据库表和迁移。
- 不重写 LibraryRefresher。
- 不重写 ScanRunner。
- 不统一 FULL/FAST 扫描入口。
- 不新增后台心跳线程。
- 不重写 GPU 资源管理。
- 不修改原图。
- 不改变任务身份、租约、幂等和确认协议。
- 不处理其他独立死锁或性能优化任务。
- 不自动提交、推送或发布。

## 九、完成标准

**用户可以暂停正在执行的单图库建库；后台在安全检查点停止处理，释放不必要的计算资源，同时维持扫描租约有效。恢复后沿用原 Worker 和持久化任务继续执行，不丢失已完成成果，也不重复处理。**

最终报告说明：

1. 实际修改的文件和设计。
2. 各阶段暂停检查点。
3. 扫描租约续期方式。
4. Semantic / Face / OCR 的 GPU 资源释放情况。
5. 并发与关闭测试结果。
6. 尚未解决的限制。

完成后等待用户审核，不自动提交或推送。
## 十、执行记录与性能设计（2026-12-01）

状态：**IMPLEMENTED / SOL HIGH REVIEW PASS / VALIDATION PENDING**。基线 `3b39d53`（master，启动时工作区干净）。执行前阅读 V3.0 §5–6、V3.1 §2.2–2.4、§3.2/3.4、`docs/performance.md`、`docs/testing.md` 及对应实现。任务涉及 lease、身份、状态和恢复；用户本轮明确指定独立 GPT-6.2 Sol / high 完整受影响面复核，替代原 DS-H 路由。报告：[执行报告](../reports/P4-SOURCE-BUILD-PAUSE-A.md)。

- 链路与风险：单来源建库扫描、语义及增强的长任务可能占用 GPU；暂停心跳与前台写入争用，恢复重复计算或失去 lease 后写入会损害数据正确性。
- 做法与边界：沿用单 worker、现有扫描 lease 和持久 backlog；仅在事务及模型资源作用域之外等待，心跳周期随 lease 调整；沿用原性能预算，不声明新容量或延迟保证。
- 验证与停止：按本卡第六、七节进行合成故障、定向 B/D、浏览器与资源检查；若必须变更租约协议、统一 Runner 或重构 GPU 资源系统则停止；不增加 30 万规模性能承诺。

受影响验证至少涵盖 `test_api_refresher_queue.py`、`test_refresh_progress_state.py`、`test_catalog_scan.py`、`test_p4_02y_fast_scan.py`、`test_p4_02y_library_refresh.py`、`test_p4_02y_i_source_build.py`、相关来源 API、Face/OCR 生命周期与后台资源测试及新增故障测试，按实际 diff 补齐消费者。无 schema、依赖、运行时或发行变动且影响可界定时不触发全量；实际变动触发 V3.1 §3.2 条件则另记录。JUnit 与实际退出码保留在 `test-results/`；浏览器使用本地隔离合成数据和一次性会话。所有必需检查及独立审查完成前不标 PASS。

## 十一、实施进度（2026-12-01）

已新增内存协作控制器和 scanner 可选暂停检查点；尚未将其接入 LibraryRefresher 或产品 API。scanner 仅在已有事务外检查点调用，暂停时同线程按租约的四分之一间隔短事务续租并验证提交资格，稳定等待拆分为最多 100ms；不传控制器时维持原来的等待行为。后续仍需完成流水线各阶段及模型资源释放、生命周期、API、UI、全部指定验收和独立 DS-H 审查；不可标 PASS。详情见同一报告。

## 十二、实施与验收进度（2026-12-01）

已接入单来源 build 的协作暂停、同线程扫描续租和资格核验、语义批次及 Face/OCR 任务边界资源退出、其他处理检查点、API 和来源卡。真实内置浏览器以 25 张隔离合成照片观察暂停、继续及 390px 窄屏；扫描恢复后进度继续。定向 B/D、并发与故障测试及静态检查结果见[报告](../reports/P4-SOURCE-BUILD-PAUSE-A.md)。

**未 PASS**：原定 DS-H 审查已由用户明确指定的独立 GPT-6.2 Sol / high 完整受影响面复核替代；具体结果见下方续录。真实模型/GPU 未测，缺失权重导致的 Face/OCR 测试跳过，不能将合成测试当成实机 GPU 释放证明；不作容量或发行结论。未提交、推送或发布。

## 十三、独立复核与修复（2026-12-01）

用户明确指定 **GPT-6.2 Sol / high 独立完整受影响面复核**，替代原定 DS-H 路由。独立审查覆盖全部改动、调用链、事务/锁序、扫描 lease、身份与恢复、Face/OCR、API/UI 及证据；首轮指出快速暂停恢复漏做/误报、关闭后继续领取、终态显示、Face 发布/关联持槽、轮询重入与旧响应等问题，均已修复、定向回归并独立复审无剩余 blocker。复审的 Face 真实 SQLite 故障验证已整理为 `tests/integration/test_p4_source_build_pause_face.py`。

修复后受影响组合及增量测试与浏览器回看见报告。受影响真实 Face/OCR 模型测试因权重缺失跳过，真实 GPU 未验；完整必需验证尚未收口，状态保持 **VALIDATION PENDING**，不将独审 PASS 等同整卡 PASS。未提交或推送。
