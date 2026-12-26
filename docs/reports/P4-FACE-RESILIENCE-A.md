# P4-FACE-RESILIENCE-A 实施报告

状态：IMPLEMENTED / VALIDATION PENDING。基线为实施前 master；未提交、推送或发布。

照片人脸队列复用通用心跳（OCR 保留兼容入口），以单次预算限制续租，提交使用租约时钟；视频沿用原来的无自动续租和推理预算范围；单图处理报告关键阶段，在哈希、解码、模型及推理后增加取消/预算检查。建库状态区区分本轮执行次数、候选数、当前任务及数据库任务类型的最近状态统计。状态统计为该任务类型全局值，并非当前图库或本轮的成功数；每次队列开始及结束时刷新（运行中显示上次快照），阶段变化不刷新真实进度时间。提交事务在产物持久化前再次检查预算，超时则丢弃暂存文件并提交可重试状态；事务开始后的持久化和提交耗时不受此检查强制中断。GPU 槽、已有租约验证与人工关联机制保留。

## CLI 验证

隔离合成环境，pytest 指定本地 basetemp 和 JUnit：

- 任务卡六组加人脸几何/新增测试，复核修复后：`test-results/face-resilience-post-review-card.xml`，197 通过、1 失败、16 跳过。三项首次测试桩接口缺失已修并重跑；首轮原始记录 `test-results/face-resilience-card.xml`。原失败 `test_the_sources_page_wires_the_refresh_entry` 将单图库动态按钮文案误认作全局首页文案；现同时断言首页“同步全部图库”及脚本中的“同步变化”，并重跑通过。
- 新增超时、心跳到期、进度时间测试和暂停、GPU 槽、OCR 租约相关故障组合：`test-results/face-resilience-after-review.xml`，83 通过；后续修复增量 `test-results/face-resilience-review-fixes.xml`，11 通过。包含模拟哈希、解码、模型加载、检测及最后一次识别延迟；未证明真实 RAW/ONNX 行为。最终人脸、暂停、资源槽及视频/人物组合 `test-results/face-resilience-last.xml` 101 通过；SQLite 租约测试与增量 `test-results/face-resilience-sqlite-final.xml` 12 通过。
- 额外状态静态测试 `test-results/face-resilience-targeted.xml`：12 通过、1 失败，失败为旧 Node VM 未定义 `window`；测试环境已补 `window`，原断言保留并重跑通过，不作为浏览器验收。
- Ruff（受影响 Python 与测试）、Python compileall、`node --check src/photo_search/web/app.js`、`git diff --check` 通过。

命令示例：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_face_resilience.py tests/unit/test_p3_face_geometry.py tests/integration/test_p3_face_lifecycle.py tests/integration/test_p4_person_source_detail.py tests/integration/test_p4_video_person_face.py tests/unit/test_refresh_pause.py tests/unit/test_ocr_background_slot.py tests/integration/test_p4_02y_library_refresh.py --junitxml=test-results/face-resilience-rerun.xml --basetemp=.pytest-tmp/face-resilience-rerun`。测试临时目录与数据根均指向项目内隔离目录。

## 未完成与边界

- 用户浏览器验收、真实图库 30 分钟/数千照片、真实 GPU/RAW 和完整应用启动/退出恢复均未进行；不能据合成测试宣称大规模性能或完整验收通过。
- 人脸生命周期的 16 个真实权重测试跳过；未下载模型。独立 GPT-6.2-Sol / low 复核发现的租约竞争、计数截断、探针、统计与视频兼容问题已修复并复看；最终 SQLite 测试增量也已复看。
- 隔离真实 SQLite 与 Scheduler 故障测试验证了续租、超时重试、最终产物提交时的接管及旧令牌拒绝，人工关联保持；独立测试进程在领取后使用 `os._exit` 异常退出，再由调度器接管。该测试不等于完整应用重启或真实原生推理进程退出。
- 原生调用无法被检查点强制终止。预算到期停止续租，调用返回时才检查；过期不等于旧线程已退出，未引入进程隔离。

## 本次继续验证

- 任务卡六组、故障恢复及状态测试合并：`test-results/face-resilience-continuation.xml`，209 通过、16 跳过、0 失败。16 项为未安装真实模型权重的人脸生命周期测试；未下载模型。原先两个 CLI 失败均已修复测试环境或断言位置并在组合中通过，原始失败 JUnit 保留。
- 新增 `tests/integration/test_face_resilience_recovery.py`：隔离真实 SQLite 和人脸 Scheduler、合成人脸输出，覆盖活动任务续租及超时提交、持久重试后恢复、产物暂存后发生接管、旧产物拒绝、真实独立测试进程领取后异常退出和恢复、已成功任务不重跑、无重复脸、人工关联保留。最后增量 `test-results/face-recovery-end-to-end.xml` 5 通过；最初 `face-recovery-first.xml` 的 bbox 断言形状错误已按存储格式修正并重跑。
- 独立复核发现提交暂存跨预算、同资产人工关联和动态按钮断言覆盖缺口，已修复并补测试：`test-results/face-recovery-guard-final.xml` 7 通过；任务卡及受影响调度器组合 `test-results/face-resilience-guard-full.xml` 255 通过、16 跳过、0 失败，最终故障测试额外增量为上述 7 项；OCR 心跳相关 `test-results/face-resilience-ocr-guard.xml` 6 通过。
- 任务状态聚合按任务类型做无专用索引的全 jobs 扫描，每次队列最多开始和结束各一次，而不是每 50 次任务扫描；队列调用次数随建库分页变化，尚无大图库实测。此处不承诺延迟。
- Ruff（受影响模块与测试）、Python compileall、Node 语法及 `git diff --check` 通过；CLI 与浏览器/真实模型验收分开。独立 Sol / low 最终复核发现同内容接管后旧任务清理可能删除新任务已提交文件；已修正并补充同内容、不同内容两种接管和文件校验，最终独立 Sol / low 复看未发现新增产品阻断；其指出的过时清理注释已修正。

## 同内容接管与共享产物清理

旧执行者暂存后，新执行者可能接管并提交相同内容的同一路径。旧执行者随后被租约校验拒绝时，不能根据暂存时的路径存在状态推定文件归属。本次清理只删除当前暂存文件，不再在事务失败后删除最终路径；回滚后留下的完整、未引用文件可由现有按时效孤儿清理处理。仓库当前没有生产调用该清理方法，孤儿可能保留；其与并发发布的完整协调本次未验证。

隔离 SQLite、真实 Scheduler 和合成产物验证同/不同内容接管、获胜文件 checksum、旧产物拒绝、回滚与人工关联。共享清理改动限定于 Scheduler 和产物修复的异常清理，不改变成功发布及 Schema；选择调度器、产物、OCR 及指定人脸/刷新受影响回归，不触发全仓回归。

- `test-results/face-resilience-safe-full.xml`：268 通过、16 项真实权重跳过；后续守卫身份限制及恢复增量 `test-results/face-recovery-guard-identity.xml`：45 通过。最终清理调用与注释收尾后 `test-results/face-recovery-cleanup-final.xml`：16 通过。此为组合证据，不声称最终代码的一次全量运行。
- OCR 及共享 worker 扩展 `test-results/face-resilience-safe-ocr-rerun.xml`：121 通过、15 跳过。首次 `face-resilience-safe-ocr.xml` 有一项测试桩缺少租约字段，修复后节点及整组重跑通过，原始记录保留。
- 真实 GPU、RAW、完整应用重启、浏览器及真实图库继续待验。

用户后续明确授权提交并推送，取代此前不提交、不推送的限制；浏览器及真实图库验收仍由用户完成。
