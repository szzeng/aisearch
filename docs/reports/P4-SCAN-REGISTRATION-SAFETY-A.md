# P4-SCAN-REGISTRATION-SAFETY-A 执行报告

基线 `4b259ae`；**STOPPED / VALIDATION PENDING**。未留下产品代码修改，已保留来源登记修复。独立扫描 API 仍在事件循环内登记，写锁下可能阻塞；完整建库 `/library/refresh` 保持原状。

## 复现与候选

在项目内隔离工作树 `c9803f7` 上应用前序候选并运行 `test_blocked_snapshot_before_active_claim_does_not_repeat_execution`，合成闸门复现相同 scan_id 执行两次。`test-results/scan-safety-reproduction.xml`：1 failed、退出 1；既有 `source-scan-stale.xml` 也保留。

候选复用写 Worker 和三元身份，用 API 受理时的 Runner active/pending 快照、有限 256 项受理代次历史合并旧请求，并由 scanner 在写事务核验身份与 lease。旧 BLOCKED 交错及交接延迟到活动结束后的测试通过；这些结果只针对候选，未证明整个方案安全。

## 新发现：刷新竞争

`test_refresh_blocked_again_before_handoff_does_not_duplicate_retry` 在独立合成目录设置一个 BLOCKED scan：独立扫描请求事务完成后暂停交接，`LibraryRefresher` 的实际扫描路径领取同一任务并再次 BLOCKED，随后放开独立扫描请求。记录显示同一 scan_id 被执行两次。`test-results/scan-safety-aba.xml` 为 1 passed / 1 failed；`test-results/scan-safety-target2.xml` 为 15 passed / 1 failed，实际退出 1。该测试的 refresher 使用真实 `LibraryRefresher` 与生产 `_scan_one` 扫描路径、受控失败，不加载模型。

已有 SQLite claim 可以防止同时领取或抢占有效 lease；但 BLOCKED 重试完成后回到同一状态，失败次数、已清空的 lease、时间戳未必能区分前后两轮。Runner 本地受理代次不记录刷新执行。单纯把状态快照当作是否 replay 的依据会重复执行；简单的非事务回调也有提交、回滚和通知间隙，尚未证明能安全覆盖全部时序。为满足跨刷新活动的严格合并，需要进一步设计协调或持久身份及故障验证；在本任务禁止扩展通用调度和事务协议的约束下，未找到已验证的简单方案。此结论不是对所有局部方案不可能的证明。

候选已撤回，未削弱失败断言或将失败标成通过。为保留完整实验，候选产品 diff、含旧失败与刷新竞争回归的测试分别放在忽略目录 `test-results/scan-safety-candidate.patch` 和 `test-results/scan-safety-candidate-tests.py`；`test-results/scan-safety-experiment.py` 为相同测试副本。正式产品测试中尚未落地该回归，是未完成验收。曾跑候选的 `scan-safety-target.xml` 14 passed 和 `scan-safety-target2.xml` 15 passed / 1 failed；不能将局部通过称为最终代码验收。

## 使用价值与较小替代

`src/photo_search/web/app.js` 的来源详情“更多操作”仍提供“完整校验扫描”，调用 `/sources/{id}/scan`；“开始建库”“继续建库”“检查并补齐建库”使用 `/library/refresh` 的 build 模式。`docs/tasks/P4-02Y.md` 保留独立扫描的 full 模式、刷新 fast/delta 模式，因此这不是无用接口，也不能把刷新当完整校验替代。简单的临时选择是保持既有接口及已知阻塞风险，日常建库继续使用刷新；不擅自删除入口或改变行为。后续若需要消除独立扫描阻塞，应先确定跨 Runner 与刷新执行如何精确识别同一活动周期，再对失败、事务回滚、有效 lease 与关闭做合成故障测试。

## 审查和边界

本次独立设计走查发现并核实上述交错；尚无最终产品实现，也未完成仓库规定的独立 DS-H 全受影响面审查。未运行正式全仓压力、真实图库、真实模型或发布包。未修改 SQLite 设置、schema、通用关闭或数据根 lease；未提交推送。任务保持 VALIDATION PENDING。

## 2026-11-29 扫描执行所有权设计研究（只读，未实施）

研究基线 `e70a220`；本节是个人项目范围建议，不冻结新协议。`ScanRunner` 的 `submit(source_id)` 仅按来源去重并返回 bool，单线程自身 service 调 `run_scan`，没有可供调用者等待的 ScanOutcome、模式、每调用者进度或取消；关闭会清空 pending。`LibraryRefresher` 在线程内调用 `refresh.pipeline._scan_one`，直接执行 `execute_scan(... mode=FAST)`，同步取得 `ScanOutcome.deltas()`、计数/overflow 及进度，才继续 FTS、语义与 enrichment。`CatalogService.run_scan` 返回 `as_dict()`，不能把它的结果直接替换为刷新所需的 delta 对象。独立接口使用 FULL；`docs/tasks/P4-02Y.md` 保留其完整校验语义。

### 三种选择

| 方案 | 能解决什么 | 代价与当前判断 |
| --- | --- | --- |
| 应用内统一执行者（FAST/FULL 都交给 Runner） | 若所有应用内扫描都从唯一执行者受理并正确共享结果，可消除 Runner 与 Refresher 直接各自执行造成的应用内交接 ABA；不是仅靠本地代次证明。 | 需改 Runner、refresh pipeline、身份与等待/模式等直接调用链，设计并故障验证下述契约。CLI 和其他进程仍可直接扫描，SQLite 事务和有效 lease 仍为权威。改动非局部，当前暂缓。 |
| 小协调或仅移动登记 | 现有 Worker 可以隔离 SQLite 等待，活动刷新时返回可重试错误看似简单。 | source-ID 去重仍会吞新 scan；旧 BLOCKED 快照和双执行者 ABA 未消失。仅检查 `is_running()` 有检查到提交的竞态；若加入跨入口全时段协调会改变错误契约并形成新调度协议，尚无小而可靠的已验证方案。 |
| 保留现状 | 最少新复杂度，不损失 FULL 检查功能，日常建库继续用原 refresh。 | 独立 `/sources/{id}/scan` 登记可能阻塞事件循环，现有双入口竞争和受限恢复风险仍在；这是暂缓，不是通过或性能修复。 |

### 统一方案的必要契约（未来研究，不是已批准实施）

1. **身份/模式与去重**：登记事务仍原子创建或复用 scan/job；执行必须核对 `source_id/scan_id/job_id`。同一模式同一逻辑任务的重复等待者可共享执行及真实结果，旧请求延迟到某活动结束不得触发再次执行；新明确重试必须能够开始新的合法执行周期。不得把 BLOCKED 的 attempts、updated_at 或已清空的 lease 当成唯一周期标识；持久状态与事务内有效 lease 检查始终权威。
2. **FULL/FAST 冲突**：FAST 不能证明 FULL 内容校验；不能把 FAST 的 `scan_id` 成功返回给 FULL 请求冒称已完整校验。现有每来源一个非终态 scan 与 202 身份复用契约，使“排后续 FULL”需要另行定义登记身份与重启恢复；保守候选是明确可重试冲突，须事先审定该 HTTP 契约变化。FULL 结果是否能用于 FAST 等待者也不能预设，须验证 delta、overflow、计数与每调用者的进度/取消语义。
3. **交付/取消/关闭**：Runner 需把真实 outcome（包括受控上限的 delta）及 CatalogError/ScanInterrupted 交给刷新等待者，绑定进度及线程安全状态；仅取消一个等待者不能无条件取消共享执行。停止接收后 queued waiter 必须收到明确终结，仍活动的 service、线程与数据根 lease 必须保留至安全退出。当前 `ApiContext.close` 先关 refresher 后关 runner，Runner 当前清 pending；简单把刷新线程挂在 Runner Future 上可能等待不结束，必须先设计无循环等待和超时清理。
4. **重试/其他入口**：Runner 目前对 SQLite BEGIN BUSY 有 3 次/累计 30 秒恢复；刷新直接消费扫描错误。统一后必须明确各入口观察到的重试、退避、错误和进度，不能悄悄改变原语义。CLI/外进程不由 Runner 约束，仍须原子 claim、拒绝有效 lease、过期恢复及迟到提交保护；保持 ADR-0002 同源唯一非终态、完整成功缺失对账、原图只读与事务外 I/O。

### 建议与最小后续范围

按个人项目标准，此次建议**暂缓实施**：仅在实际使用中确认该低频入口的事件循环卡顿值得付出改造成本后，再立一个设计/契约闭环，冻结 FULL/FAST 冲突、身份与共享结果、等待取消/关闭、CLI/跨进程 lease 和恢复；选定具体方案后用合成闸门覆盖旧 BLOCKED、刷新 BLOCKED 回环、模式先后、超时、关闭和 lease，再按 V3.1 §2.4 进行独立 DS-H 全受影响面审查。该后续范围是建议，尚未启动或创建新实现卡。没有运行或修改产品，不宣称统一方案可直接落地，不改变本卡 STOPPED。
