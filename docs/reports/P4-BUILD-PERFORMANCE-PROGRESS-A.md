# P4-BUILD-PERFORMANCE-PROGRESS-A 执行报告

状态：IMPLEMENTED / VALIDATION PENDING。任务开始时工作区已有其他未提交改动，均予保留；用户后来授权提交并推送，未发布。

## 实施与边界

- 分类每次最多检查 `min(BUILD_PAGE_SIZE, SELECTION_PAGE_SIZE)` 个候选，以实际检查游标推进；空目标页继续，未完成或取消不标记来源已分类。页间发布真实检查、识别目标和排除数，不增加进度数据库。多来源共享资产可能重复计入本轮检查。暂停和取消在页边界检查，暂停前释放预检资源；修复了预检编码器局部引用会妨碍资源释放的问题。
- 进度区区分分类检查数与权威索引覆盖；增加阶段耗时和可靠增量的限时速度，暂停/继续重置速度，等待期间不显示速度。耗时为阶段墙钟时间，包含暂停时间。临时建库状态读取失败时保留上次结果，禁止据此将状态当作已确认。
- 实况位置、视频、搜索文档同步分别显示真实操作；缩略图、拍摄时间、GPS 和地点解析在已完成页后报告遍历资产数，非声称均生成产物。人脸/OCR 沿用各自处理回调；文件扫描沿用现有枚举及哈希回调；最终检查显示当前操作。预检展示模型等待及加载。短阶段或缺乏低成本可信计数的路径不虚构总数。
- 拍摄时间登记复用事务内返回的 `queued`，去掉每页两次全局 job 状态聚合；队列内部状态查询保留。计数现在反映本次实际登记数，不受并发添加其他任务的总数差影响。
- 编码仍重新选择和校验：缺少足够证据证明直接使用持久任务能保留文件变化、多副本、视频封面、失败恢复及候选模型的全部条件。模型预检保持；释放本地引用不改变身份验证、SQLite/LanceDB 确认、Outbox、原始文件只读及恢复协议。

## 可复现对照

- `tests/unit/test_p4_perf_build_selection.py::test_classification_baseline_and_paged_work_have_same_results_and_bounded_queries`：12 项合成夹具、前 8 项不可用，旧单次选择与新页式选择的结果相同；首次反馈前检查 12→4，格式检查 12→12，选择 SQL 3→3；单次热夹具观察 0.473→0.330 ms，样本不足以宣称耗时改善。默认实际页大小 256，旧流程需等到 5000 个目标或遍历完毕。此对照未测机械硬盘及 GPU。
- `tests/integration/test_p4_02y_i_source_build.py::test_taken_time_stage_uses_enqueue_count_without_extra_global_aggregates`：同一隔离库，处理一页的 job 计数聚合由原 4 次变为 2 次（保留队列自身 2 次）；首次新增 3、重复新增 0。没有额外全库遍历或持久缓存。
- 分类与编码之间的格式检查及原图打开未减少；模型工厂、真实硬盘耗时、RAM/VRAM 峰值和整个建库的配对测量未完成，不作整体加速或硬件验收结论。

## 验证

所有 pytest 均使用项目本地隔离数据、独立 basetemp 与 JUnit；结果是不同代码节点的组合证据，不相加冒称一次全量：

- 受影响进度、分类、语义、刷新、实况、视频与候选模型组合：213 passed（`test-results/build-perf-final2.xml`）；之后仅进一步修改语义预检局部引用及拍摄时间计数，这些受影响路径分别在下列组合重测。
- 语义分类/暂停、索引构建及候选资源：79 passed（`test-results/build-perf-final3.xml`）；随后拍摄时间变更由下一组合覆盖。刷新/来源建库/进度：107 passed（`test-results/build-perf-taken-fixed.xml`）；拍摄时间单元、接口、提取与故障：89 passed（`test-results/build-perf-taken-surface.xml`）。
- 异常退出、LanceDB 写后确认重放、租约/身份和幂等恢复包含于 229 passed 的较早组合（`test-results/build-perf-extended-final.xml`）；后续变化为进度页回调、释放引用及拍摄时间计数，不改变索引协议，但独立审核仍需核对该证据的适用性。
- 中间失败保留：状态对象新增时间字段使旧的全字段相等断言失败，补充字段断言后组合重测通过（`build-perf-continue.xml`）；预检局部引用测试先失败、修复后 3 passed（`build-perf-release-before.xml`、`build-perf-release-after.xml`）；拍摄时间测试初始误以为队列内部只统计一次，核实实际为两次，修正预期并在上述组合重测（`build-perf-taken.xml`）。
- `ruff check src tests tools`、`node --check src/photo_search/web/app.js`、`git diff --check` 通过。没有依赖或迁移变化，不触发全量回归。

## 尚待完成与真实验收

- 用户负责浏览器：在隔离或自行授权的图库中观察早期分类检查、速度、暂停/继续、刷新及等待提示；检查统计暂时失败后的提示。助手未访问真实图库。真实磁盘、GTX 1660、显存释放和长时间 Ctrl+C 退出未验。
- 分类、编码、扫描及多个主要阶段已有实际进度；部分增强阶段仍按最多 5000 资产的页更新或仅显示当前操作，真实图库中的反馈频率和响应体验尚待用户验收。
- 用户指定独立 Sol low 复核替代 DS-H；复核及修复复审结果见下文。用户浏览器验收尚未闭合，不能标记 PASS。

## 编码进度续作

- 首次建库和日常同步均显示权威覆盖、当前批次任务、本轮已处理任务、本轮目标已确认、待处理及失败；后两者标明最近一次权威统计。索引写入显示确认阶段，资源让出时显示等待。处理速度以完成的任务数计，含失败，不等于有效向量速率；等待、暂停或确认写入期间隐藏速度。
- 本轮确认数只在已有 Outbox 确认后，针对本批目标核验 PRESENT 位置、当前 revision、space/generation、CONFIRMED 状态和视频封面版本；显示的是本轮目标在批次结束时已确认的次数，不将事件数、模型调用或 SUCCEEDED 任务当作确认。多来源/外部并发可能由其他线程完成该目标，数字不表示由本 worker 独占生成；权威覆盖可因后续资产变化下降。每个非空编码批次最多额外一次目标有界查询，JSON 参数随既有批次上限增长；查询失败保留先前累计值并明确标注不完整，不阻断建库。
- 日常同步的预选按内部 256 条页发布真实检查进度，并在页边界检查取消；不增加数据库查询或改动候选模型默认路径。状态回调异常只记录日志，不改变任务执行。
- 配对合成测试 `tests/unit/test_p4_02o_semantic_build.py::test_build_progress_comparison_preserves_work_and_adds_one_bounded_count_query`：相同 3 张素材，格式检查 3→3、编码 3→3、确认读取 0→1，最终确认均为 3；单次顺序样本 808.276→58.892 ms 存在首次初始化及顺序影响，不能据此声称加速。EXPLAIN 显示目标 JSON 虚表逐项关联资产主键、PRESENT 来源索引及 `(space_id, asset_id, generation_id)` 索引；不是规模延迟保证。
- 共享语义索引、刷新、暂停、来源建库及 Outbox/租约恢复组合 **197 passed**（`test-results/build-perf-encoding-daily-final.xml`）；后续新增的日常取消、Outbox 重复事件、未确认重放及配对比较各 1 passed（`build-perf-daily-cancel.xml`、`build-perf-encoding-duplicate.xml`、`build-perf-encoding-recovered.xml`、`build-perf-encoding-comparison.xml`）。编码失败、确认统计故障及回调异常的定向测试通过（`build-perf-encoding-faults.xml`、`build-perf-encoding-targeted.xml`）。这是按改动与新增节点复跑的组合证据，不宣称一次全量。
- 候选模型/共享调用组合初次 88 passed、1 failed、1 skipped（`build-perf-candidate-surface.xml`）；失败为未修改的 Windows 离线请求锁首次写入 `PermissionError`，单项复跑通过、整组复跑 **89 passed、1 skipped**（`build-perf-candidate-retry.xml`、`build-perf-candidate-rechecked.xml`），保留首次失败，不能证明该锁竞争已彻底消除。跳过项因系统缺少创建符号链接的权限；未修改 ACL。
- 本轮 `ruff check src tests tools`、`node --check src/photo_search/web/app.js`、`git diff --check` 通过。仍需用户浏览器验收及独立 DS-H 主审；真实机械盘/GPU、显存峰值和长期退出未验证。

## 审查问题修复

- 重复位置读取改为按 `location_id` 最多 64 条分页；分类在页间调用暂停与取消检查，检查点不持有写事务。若取消发生在一个资产尚未检查完全部副本时，游标退回该资产之前，继续时重新核对，避免漏掉后面的有效副本。编码器读取来源位置也使用分页，并保持编码前后、当前 revision 和 PRESENT 检查。
- 分类结果按来源暂存，默认最多积累 1024 个目标后一次登记；暂停前先提交已缓存目标，再释放预检资源和等待。取消可丢弃尚未提交的有界缓冲，下一次重新分类。默认 5000 个全有效目标的登记调用按批次从约 20 次变为 5 次；12 个合成目标、分类页 2 的真实阶段用例验证了 6 个选择页只调用 1 次登记，并全部确认。该对照证明调用次数，不宣称真实磁盘耗时提升。
- 注意：64 是单个位置读取页及分类检查点的上限；单个资产如果有很多副本，一次完整分类仍可连续读取多个页，并没有引入跨调用的位置续游标。编码器在单个任务内也不会在每个位置页强制中断；单次系统 I/O 或编码不可安全中断。因而严格意义的“整个选择调用最多检查固定数量文件”仍未实现，不能称该细节完全闭合。
- 修复后合并定向回归 **257 passed、0 skipped**（`test-results/build-perf-review-fixes-final.xml`），覆盖分类、编码、来源、暂停、恢复、Outbox 和候选模型；新增的缺失/不稳定副本取消与恢复、合并登记及编码器后续副本检查均通过。`ruff check src tests tools`、`node --check src/photo_search/web/app.js`、`git diff --check` 通过。用户浏览器与独立 DS-H 受影响面主审仍待完成；机械硬盘及真实 GPU 未验。

## 独立 Sol low 复核（2026-12-19）

结论：发现问题，待修复；只读审查，核对现有 257 项 JUnit。

- P2：`semantic.build_index()` 内部再次执行的目标选择未接收刷新暂停/取消检查或进度回调；首次建库和日常同步都先显示编码再进行复选，即使每资产只有一个位置也可能因大量拒绝候选而长时间无进度、无法响应。需要保留当前校验，接入有界检查和复选进度，验证中断不会越过未完成资产。
- P3：搜索投影 `processed` 是处理的队列项数，不一定是写入文档数；前端“已同步”口径应调整为“已处理索引队列”或使用实际写入数。
- 用户已明确无需为极端多副本情况实现单次调用硬上限。浏览器与真实硬件仍待验；独审未报告其他新增身份、事务或 Outbox 违规。

## 独立复核问题修复与复审

- 修复 P2：首次建库及日常同步进入 `build_index` 前显示复核阶段；复选按原有候选页检查取消并报告实际检查数，单图库建库还在页边界响应暂停、释放并重新获取模型资源。取消在登记和执行前退出，不将部分复选当完成，也不跳过未完成资产。候选模型和 CLI 调用未传新参数，保持原行为。
- 修复 P3：搜索投影计数改称“已处理索引队列”，避免将队列项误称写入文档。
- 独立 Sol low 对两项修复及后续零计数阶段提示复审通过。初始组合 271 passed / 2 failed：两项旧副本测试按检查点次数取消，新增页首检查使其过早取消；将触发条件改为实际读过位置页后，受影响组合 **94 passed**（`test-results/build-perf-reselection-fixed.xml`）。阶段提示最后增量 **61 passed**（`test-results/build-perf-reselection-final.xml`）；最初定向 **16 passed**（`test-results/build-perf-reselection-initial.xml`）。上述是组合证据，不声称一次全量。
- `ruff check src tests tools`、`node --check src/photo_search/web/app.js`、`git diff --check` 通过。用户浏览器验收及真实硬件体验仍待确认，用户已接受不处理极端多副本严格单调用上限。
