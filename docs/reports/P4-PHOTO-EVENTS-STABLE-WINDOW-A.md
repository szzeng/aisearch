# P4-PHOTO-EVENTS-STABLE-WINDOW-A 实施报告

状态：IMPLEMENTED / VALIDATION PENDING。基线 `70fda32`；按用户授权提交推送，未发布。真实图库和浏览器由用户验收，不访问用户照片库。

## 实现

- 每图库在派生 SQLite 元数据事务中持久化统计锚点；旧 SQLite 快照优先继承其对齐，没有快照时继承有效旧基线；新库使用初始化日期上界。旧基线仍按其自身窗口解释。
- 每轮截止日期继续由重放任务固定，独立于 90 天对齐。按统一 civil 日期窗口函数处理摘要、状态校验及展示；未结束窗口可基于当前完整数据进行原有质量及日常判断，跨窗口活动保守处理。
- 旧格式进行中的重放保留每日摘要、更新任务与已发布结果，重新进行摘要重放；正常日期推进且没有新数据不会触发重放或日扫描。人工重整保留锚点；无效或错位锚点普通读取会提示需要重整，不覆盖已发布快照。用户确认重整时可从验证通过的快照恢复锚点并继续已有重整；没有可验证状态的损坏缓存走既有保全副本恢复路径。
- 不新增 Catalog 迁移、逐图查询、后台任务、人工配置或算法阈值。每批 400 资产、75ms SQL、90 天窗口及 5000 路线比较沿用既有约束；仍进行全历史摘要重放，不宣称缩短耗时。

## 验证与复核

- 最终受影响组合：`$files = @(Get-ChildItem tests/unit/test_photo_events*.py | ForEach-Object { $_.FullName }) + @('tests/integration/test_photo_events_api.py','tests/integration/test_photo_events_enrichment.py','tests/integration/test_photo_event_locations.py'); .\.venv\Scripts\python.exe -m pytest -q $files --basetemp=.pytest-tmp/stable-window-final --junitxml=test-results/stable-window-final.xml`。退出码 0，277 通过、0 跳过；测试使用合成数据。
- 覆盖固定窗口日期边界与跨年闰年、1/7/90 天重放历史稳定、无变化刷新不扫描/重放、当前窗口首日及未来日期、当前窗口质量判断和常去地点证据从 7 次到 8 次、跨窗口旅行、旧 JSON 基线与不同对齐新快照、旧 SQLite 快照升级、旧重放恢复、跨午夜固定截止日期、损坏/错位锚点拒绝及确认恢复、进行中的完整重整恢复，以及事件接口和已有过滤、人工状态与恢复回归。
- 中间 `stable-window-affected.xml` 因 PowerShell 未展开通配符退出 4，未执行测试；改用文件列表后通过。`focused.xml` 的升级测试需要第二次读取确认缓存身份变更，`focused2.xml` 的直接重放测试需按新契约初始化锚点；均已修复并纳入最终组合。`review-fixes2.xml` 的旅行样本包含既有相邻照片，隔离夹具后 `review-fixes3.xml` 通过。原始 JUnit 保留在 `test-results/`。
- 改动的生产模块 Ruff 通过；两份既有测试文件 Ruff 有 10 条问题，在 `70fda32` 原文件逐项复现，未因本任务引入；`git diff --check` 通过。未改变依赖、Catalog 迁移或无法限定的公共基础，本任务不触发完整回归。
- 独立 **GPT-6.2-Sol / low** 完整受影响面复核指出异常锚点恢复、截止日期越界和发布前错位覆盖风险，均已修复并经独立复看。日常证据门槛和旧基线不同对齐补充真实服务链路测试后通过。

## 待验范围

- 用户浏览器及真实图库：事件列表、详情和分页、过滤候选与恢复、忽略/封面、保存合集、共享时间轴、查看器返回，以及重整暂停恢复与实际日期推进体验。
- 卡内 GPS 后补、路线证据达标及删除后失效、修改日期、超过 14 天拍摄链等各组合未逐一在新固定锚点端到端复现；既有相关单元、事件和增量回归通过不等于逐项验收。多图库真实切换、实际进程重启以及故障环境未独立实测。
- 无 30 万资产或真实环境性能结论，无正式发布结论。必需场景及用户验收未闭合前不得标 PASS。

## 重新整理按钮状态修复

整理启动请求及扫描进行中禁用按钮并显示“正在整理”；完成、停止或请求失败后恢复。保留暂停/继续入口和原有事件状态。`pytest -q tests/unit/test_photo_events_ui.py --basetemp=.pytest-tmp/event-rebuild-button-final6 --junitxml=test-results/event-rebuild-button-final6.xml` 退出 0，31 项通过，覆盖开始、完成、停止、启动失败和重试；用户浏览器验收待完成。独立 GPT-6.2-Sol / low 复核指出候选恢复、切页及异步竞态，修复后复看；浏览器实际验收待用户完成。此项为局部 UI 修复，复用此前后端验证，不触发全套回归。
