# P4-OCR-FALLBACK-STATUS-A — 实施调查

状态：设计阻塞 / 未实现（2026-12-07）。用户澄清图库页面没有手动 CPU 选项；一般建库调用自动模式。代码仍提供 CLI/接口级显式 CPU 请求，本次用于验证任务卡规定的排除条件，不代表用户曾使用该功能。

## 证据与限制

`ocr/service.py::_coordinate_gpu_fallbacks()` 通过 GPU 失败任务创建或复用 CPU 任务，但 CPU 行的 `requested_device` 写成 `cpu`；原 GPU 和 CPU 行使用固定逻辑身份，可在后续请求中复用。`jobs.enqueue()` 在 CPU 行已 SUCCEEDED 时不会产生新的 CPU 处理。当前没有可持久区分“这次 GPU 失败触发 CPU 处理”和“CPU 已在之前处理”的交接事实；现有 `run_queue()` 的行关联列表也不能单独证明交接。

隔离合成生产调度复现两种历史：A 先显式 CPU 成功，再强制 auto GPU 失败，CPU 没有执行；B 先登记 CPU 作业但未运行，再转 auto GPU 失败并实际执行 CPU。两者在固定毫秒时钟下所有 GPU 和 CPU 任务列完全一致，但第二次运行的执行数分别为 1 和 2。`test-results/ocr-fallback-probe/test_old_cpu.py`、`test-results/ocr-fallback-probe4.xml`：2 passed，退出 0；为合成极端边界，不表示图库界面提供 CPU 选项。首次运行因缺少测试路径而收集失败，修正 `PYTHONPATH` 后通过，原 XML 保留。

这说明单凭任务行和错误码无法严格满足“确认确实发生、排除主动 CPU 且数量正确”；把匹配行直接显示为已兜底会在指定边界误报。当前结果不足以区分所有可能历史，即使一般界面只走 auto。当前图库状态为历史快照，建库期间无新完整统计请求，若要实时计数还须明确无重复全库查询的进度传播方式。

按用户明确限制未增加数据库表或字段、未修改任务身份/调度、未更改产品代码或宣称界面完成；无 Node/Ruff/界面或全仓测试。已有图库进度未提交变更保留。本任务须选择允许记录可审计兜底来源的方案，或接受仅对可证明子集显示、并承认无法精确还原旧记录；在条件明确前不将近似值显示为确切计数。

## 用户接受保守提示后的实现（2026-12-07）

用户确认采用不完整但不把不确定数据当精确结果的方案。`refresh/progress.py::ocr_fallback_evidence` 对当前来源 PRESENT 照片及当前 SHA 关联现有 GPU/CPU 作业：GPU 必须 auto、失败/取消且错误码在指定集合；CPU 必须为对应当前任务且非取消。新 CPU 作业的 ID 和创建时间严格晚于 GPU 失败行更新时间时，作为**基于任务时间的可能关联**；时间相同、CPU 作业复用等归不确定。任务时间不是因果证明，钟表变化或历史复用也可能影响结果；不把这类数字称为已确认或精确的兜底数。显式 CPU 选择、GPU 正常和未授权错误不计入；旧版本/其他图库排除。无新的表、字段或任务调度修改。

`app.js::ocrProgressText` 在原成功/失败/排队文字中附加“可能 GPU 故障转 CPU N 张（按任务时间推测）”，存在不确定配对时再提示无法确认且可能不完整。此函数供图库统计和历史快照复用；早先任务已经移除单独的“任务与统计明细”折叠层，当前不另建第二个重复入口。历史快照仍由原缓存机制在手动刷新或建库终态更新；运行期间不主动定时查询完整统计，因此不是实时兜底计数。此前成功快照可能暂不含新字段，须手动刷新或等待任务结束。

验证：`test-results/ocr-fallback-final3.xml` 16/16（生产任务故障三类、正常 GPU、未授权 provider、当前版本/图库、来源统计及历史快照展示），`test-results/ocr-fallback-combined.xml` 25/25（相关前端/缓存/建库兼容）；SQL 计划 `test-results/ocr-fallback-plan2.xml` 1/1，GPU/CPU 作业按现有五字段唯一索引 SEARCH，单来源图片范围按现有来源位置索引读取，不作容量保证。`node --check`、受影响 Python Ruff、`git diff --check` 通过。首轮 `ocr-fallback-initial.xml` 两项失败：旧合成夹具缺生产照片路径索引和视频表（已按真实消费补齐）及新增前端用例漏填 retry_wait（已修正输入）；相同节点在 final3 通过。初次证明试验曾因 PYTHONPATH 收集失败，原 XML 保留。

用户之前选择 CLI；实际浏览器、两种真实 UI 视觉、真实 GPU/图库、实时更新、独立 DS-H 完整受影响面复核均 PENDING。本实现是透明推测提示，不满足最初要求的精确确认计数和实时期间更新，不能标整卡 PASS；不提交或推送。之前图库进度未提交修改保留。

2026-12-07 用户随后授权提交并推送当前修改；已记录的推测限制和未验证项保持不变。

## 2026-12-08 续验结果

在已有实现上完成本轮定向验收，没有改动产品代码。JUnit `test-results/P4-OCR-FALLBACK-STATUS-A-focused-20261208-160941-405.xml` 为 8/8：兜底来源/时间边界、其他图库隔离、索引访问 3 项，以及前端状态和文案 5 项。`node --test tests/unit/source_statistics_overview_test.js` 为 1/1。`node --check src/photo_search/web/app.js`、针对变更源文件和测试的 Ruff、`git diff --check` 均退出 0。

内置浏览器连接真实本地应用，数据来自本次在 `.tmp/P4-OCR-FALLBACK-STATUS-A/browser-20261208b/` 创建的隔离合成图库。`/?view=sources` 的 GPU 正常卡显示“已处理（已识别 4 张）”；含一组按任务时间排序的 GPU 失败/CPU 成功配对时显示“已处理（已识别 4 张，可能 GPU 故障转 CPU 1 张（按任务时间推测））”。在 390×844 窄视口再次观察兜底卡，提示自然换行，按钮仍可见；截图由浏览器工具直接展示，未导出截图文件。未执行建库期间实时刷新、真实 OCR/GPU 或真实图库测试。

独立 Luna H 完整受影响面审核通过，无 P0–P3 blocker；审核者复跑 `node --test tests/unit/source_statistics_overview_test.js` 为 1/1。按用户选择由此完成独立复核。结合用户接受的保守、非实时提示范围，任务状态为 `PASS（用户接受的保守提示范围）`。计数只表示任务时间顺序支持的可能配对，复用/同时间旧 CPU 行继续标为无法确认；不声称精确因果、建库期间实时数量或真实 GPU 验收。本次未改产品代码、未提交、未推送。
