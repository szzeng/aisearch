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
