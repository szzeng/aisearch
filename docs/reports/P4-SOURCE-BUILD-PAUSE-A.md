# P4-SOURCE-BUILD-PAUSE-A 执行报告

状态：**IMPLEMENTED / SOL HIGH REVIEW PASS / VALIDATION PENDING**（2026-12-01）。基线 `3b39d53`；任务与性能、验证计划见[任务卡](../tasks/P4-SOURCE-BUILD-PAUSE-A.md)。

已阅读相关架构和实现。扫描枚举、哈希块及稳定等待已有取消检查点；租约通过 `_Execution.maybe_extend()` 在短写事务中续期。语义建库跨多个批次持有后台模型槽和 encoder，必须先退出资源作用域才能等待；Face 的 `detect()` 在外层槽中连续处理，OCR 的 GPU 循环在槽中处理多项任务，均需独立的非阻塞暂停信号与槽外等待。当时完整方案和用户可用的暂停尚未完成；后续进度见下方。

未访问真实图库，未提交或推送。

## 2026-12-01 扫描基础实现

新增 `refresh/pause.py` Condition 控制器和 scanner 可选 `pause_control`。暂停回调不持有 Condition 锁，扫描 worker 在短写事务中调用既有 `maybe_extend` 并校验提交资格，等待间隔为租约四分之一；枚举、文件、hash 块及稳定等待复用已有检查点。当时此接口尚未接入 LibraryRefresher；后续接入见下方。

定向合成测试：`tests/unit/test_refresh_pause.py` 与 `tests/integration/test_p4_02y_fast_scan.py` 24 passed，退出 0；随后加入线程/短租约测试，扫描 worker 暂停 2.5 秒（2 秒租约）后同 job/token 恢复成功；合成时钟覆盖续租及过期拒绝。首轮测试因测试中误写任务类型失败（`test-results/source-build-pause-scan-first.xml`），更正为实际 `catalog_scan` 后通过（`test-results/source-build-pause-scan-fix.xml`）；没有改弱断言。最终受影响扫描组合：`python -m pytest -q tests/unit/test_refresh_pause.py tests/integration/test_p4_02y_fast_scan.py tests/integration/test_catalog_scan.py --junitxml=test-results/source-build-pause-scanner-final2.xml --basetemp=.pytest-tmp/source-build-pause-scanner-final2`，55 passed、0 skipped，退出 0。全仓 Ruff、`compileall -q src` 和 Node app.js 语法检查通过。

待完成：语义分类与编码资源退出/续接、Face/OCR 任务边界和缓存释放、其他增强阶段、状态与关闭竞态、API/UI、前台并发和排队、浏览器、全任务测试和独立 DS-H 审查。未做真实 GPU 验证，也不声明物理显存释放。未访问真实图库，未提交或推送。

## 2026-12-01 流水线、接口与验证

### 实现

- `refresh/pause.py` 的 Condition 维护 RUNNING / PAUSING / PAUSED；`api/refresher.py` 每个 run 独立控制器，按来源精确匹配活动单来源 build，关闭或自然结束唤醒并清理，不启动第二线程。暂停与终态保持独立。
- `ingestion/scanner.py` 在文件枚举、处理、hash 块、稳定等待边界检查；暂停期间原 worker 按四分之一租约间隔在短写事务中复用 `maybe_extend` 和提交资格验证，失败向上退出；事务和 Condition 均不跨等待。
- `refresh/pipeline.py` 在投影、语义分类、编码和增强任务边界检查；语义暂停前退出后台槽并调用 encoder_release，恢复重新获取；Face 通过 claim_check 结束当前图片后退出槽、释放缓存并继续同一页；OCR stop_check 在任务后退出槽并释放缓存，再恢复持久任务。等待模型槽的时间预算不计暂停时间。普通缩略图、拍摄时间、GPS、地点处理使用现有任务/批次边界。
- `ocr/engine.py` 增加缓存会话释放；`face/service.py` 为 detect 透传 claim_check；`taken_time/service.py` 支持可选任务检查点。`api/models.py`、`routes.py` 增加状态字段及 source_id 暂停/继续端点，冲突 409。`web/app.js` 在单来源活动卡显示按钮、暂停状态和原进度，沿用状态轮询。无 schema、依赖或租约协议变化。

### 验证（组合证据，不称单次全套通过）

- 最终受影响组合 `test-results/source-build-pause-affected-final.xml`：254 节点、243 passed、11 skipped，退出 0；随后模型槽超时和测试改动分别以 `source-build-pause-followup-final.xml` 48/48、`source-build-pause-concurrency-final.xml` 9/9 和 `source-build-pause-resource-final.xml` 8/8 增量复测。最后 Face 阶段进度修正后 `source-build-pause-pipeline-final.xml` 91/91，退出 0；这些运行有重叠，不相加。
- 共享消费者 `source-build-pause-shared-consumers.xml`：111 节点、89 passed、22 skipped，退出 0；11 个 OCR 和 22 个人脸测试分别因本机缺 PP-OCRv4/buffalo_l 权重跳过。未下载模型，真实 GPU 和显存释放未测。
- 合成事件覆盖 PAUSING/PAUSED、前台来源/浏览/搜索/人物重命名、待排队不启动、重复请求及 25 次快速暂停/恢复、正常完成竞态、关闭唤醒；2 秒租约实际暂停 2.5 秒，同 scan_id/job_id/token 恢复；合成时钟超租约多倍续期及过期拒绝；编码批次恢复无重复，Face/OCR 槽外等待以替身验证；`source-build-pause-model-queues-final.xml` 11/11，包含实际 Face 队列和 OCR CPU/GPU 队列的替身执行，验证当前任务完成后停止领取与释放槽。
- 初次组合 `source-build-pause-affected-first.xml` 的 OCR source_progress 一项失败（原有精确字典漏掉三个已存在队列字段），在干净 HEAD `3b39d53` 独立工作树复现相同失败（`source-build-pause-ocr-baseline.xml`）；补齐 `queued/running/retry_wait` 的精确期望，不删除或弱化其余断言，后续回归通过。先前 `_drain_scope` 替身不接收可选参数失败，修正为未启用时维持原调用，后续回归通过。原始 JUnit 保留。
- 全仓 Ruff、`python -m compileall -q src`、`node --check src/photo_search/web/app.js`、`git diff --check` 均退出 0。未触发全量回归；无发布、迁移或依赖变化。
- 隔离内置浏览器以生产入口、临时来源及 25 张合成照片运行；测试钩子人为放慢 hash 以观察状态。已认证后从来源卡启动，观察正在暂停、已暂停和继续，继续后进度 3/25 → 8/25；390px 窄屏按钮及状态布局可见。未导出截图，未测试原生 200% 缩放；此环境缺语义模型，所以浏览器仅验证扫描暂停链。

### 未完成

当时独立工程审查尚未执行；用户随后指定独立 GPT-6.2 Sol / high 完整受影响面复核，结果见下方。真实 GPU/模型、真实图库、30 万容量和正式发行未验证；不宣称显存驱动已回收。未提交、推送或发布。

## 2026-12-01 用户指定独立 GPT-6.2 Sol / high 复核

用户明确要求该独立全受影响面复核替代原 DS-H 路由。审查覆盖全部改动、直接调用链、状态、事务/锁顺序、lease、持久身份与恢复、模型资源、前台 API/UI 及验证材料；复审结论 **REVIEW PASS，无剩余 blocker**。未扩大为 DeepSeek max 或另启额外模型审查。

首轮问题及修复：Face/OCR 消费暂停后立即恢复会漏处理或误报取消，现保留每轮已观察信号并重入；关闭时拍摄时间/GPS/地点及 Face 不再领取新任务；终态清理窗口隐藏暂停状态与按钮。Face 的恢复、排队、索引 outbox 发布和人物关联按目标/事件边界检查非阻塞信号，暂停时退出模型槽并将未完成的持久队列留给恢复，重复处理不重复累计 queued。前端限制一个状态请求在途，以代次拒绝旧响应；临时轮询失败保持错误提示并定时重试。扫描关闭唤醒后不再额外发起一次 lease 检查，普通恢复仍校验资格。语义编码沿现有批次边界暂停，一批最多 5,000 个目标，未量化实机暂停响应。

复核独立 JUnit：`source-build-pause-independent-sol.xml` 74 passed / 11 skipped；`source-build-pause-independent-face.xml` 61/61；`source-build-pause-independent-ui.xml` 1/1，均退出 0，运行有重叠。Face 对隔离 SQLite 分别在真实首条 outbox 确认及首个关联提交后暂停，恢复后 outbox、关联队列清空，3 张只对应 3 个任务；持久回归已纳入 `tests/integration/test_p4_source_build_pause_face.py`，2/2。

修复后受影响组合 `source-build-pause-review-affected.xml` 327 passed / 23 skipped、`source-build-pause-review-incremental-final.xml` 209 passed / 17 skipped，均退出 0；组合期间有后续 Face 修复，以后者、`source-build-pause-review-unit-final.xml` 和独立实库结果覆盖相关增量，不相加。修复后内置浏览器使用一次性会话和 25 张新合成照片，确认只有活动来源显示暂停，PAUSING → PAUSED → 继续后进度 4/25 → 10/25；390px 窄屏布局可见。测试 hash 有人为延迟，未测暂停响应预算。

真实 Face/OCR 权重缺失导致受影响既有测试跳过，真实模型和 GPU 显存回收未验证，故整卡仍为 **VALIDATION PENDING**；不声称本机实机或容量验收。未访问真实图库，未提交、推送或发布。
