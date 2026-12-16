# P4-UNDO-SIMPLIFY-A 执行报告

状态：IMPLEMENTED / VALIDATION PENDING。尚未满足整卡完整验收。

已移除人物快捷撤销、人物操作历史及快照清理、地点历史面板及其请求，旧人物历史锚点回到人物视图；地点旧锚点回到正常浏览或管理默认面板。移除人物和地点撤销与历史 API、人物快照预览及清理 API，以及人物、脸、拆分、映射和地点补偿执行函数。正常事务回滚和业务纠错仍保留。

数据库未迁移或清理历史数据。地点新操作的操作前快照仅保存重放比较所需 revision、mode、place_id、origin；完整操作后响应和排除变化保留。人物操作项及地点操作项/人工地点历史仍用于原响应重放和失效资产保护；旧 `person_operation_retention` 回执保留读取兼容。其余操作族快照为兼容原始响应与历史引用而保守保留，未宣称可以安全进一步精简。

验证原始 JUnit 存于 `test-results/P4-UNDO-SIMPLIFY-A-*.xml`。合成测试验证地点后续更改后原请求重放、历史接口 404 和人物无写入，以及旧人物精简回执重放；页面定向节点在更新过时断言和夹具后通过。先前失败及其复跑原件均保留；跨运行证据不称单次全量通过。`ruff`、Node 语法和 `git diff --check` 曾通过，最终版本仍需复核。

待完成：用户自行浏览器验收及旧撤销数据兼容缺口；独立审核已按用户指定由 Terra High 完成。真实模型场景未验证。未访问真实图库、未提交或推送，不作规模性能结论。

## 本轮 CLI 验证明细

- 最新定向 JUnit `P4-UNDO-SIMPLIFY-A-latest.xml`：37 passed，exit 0，覆盖已移除接口 404、地点原始响应重放、旧人物精简回执、新建人物故障回滚/回执、人物游标及定向 UI 脚本。命令：`.venv\Scripts\python.exe -m pytest -q tests/integration/test_p2_place_api.py::test_assignment_batch_replay_and_removed_undo_over_the_api tests/integration/test_p3_person_split_api.py::test_removed_operation_routes_refuse_writes tests/integration/test_p3_person_operations.py::test_old_compacted_receipt_replays_original_result_after_new_edit tests/integration/test_p4_person_inbox_create.py::test_manual_unassigned_low_quality_and_atomic_failure tests/unit/test_p3_persons_read.py tests/unit/test_person_ux_simplify_ui.py tests/unit/test_person_detail_batch_ui.py tests/unit/test_person_inbox_create_ui.py --junitxml=test-results/P4-UNDO-SIMPLIFY-A-latest.xml --basetemp=.pytest-tmp/undo-simplify-latest`。
- 较大组合 `P4-UNDO-SIMPLIFY-A-final-selected.xml`：228 项中 227 passed、1 failed，exit 1；失败为旧测试调用已移除的快照清理内部函数，已改为构造旧回执，单项复跑通过。该组合执行期间存在源码清理，不能称最终版本一次全量通过。
- 跨模块 `P4-UNDO-SIMPLIFY-A-cross-surface.xml`：72 项，52 passed、19 failed、1 skipped，exit 1。19 项仍请求已移除撤销或调用已删除的 service.undo；其中包含正常功能和安全覆盖，尚未拆分或复跑，不能视为通过。完整结果保存在相应 XML 和日志中。
- 全量 collect-only 在修复历史游标导入后 exit 0，只证明收集成功，不代表测试通过。Ruff、Node 语法和 diff-check 定向检查通过；无浏览器验收。

## 续做后的验证（2026-12-16）

- `safety-r4.xml`：197 passed，覆盖人物/地点、旧迁移、搜索、回执及失效资产保护，exit 0。
- `cross-r3.xml`：71 passed、1 skipped；`other-r2.xml`：78 passed、1 skipped，exit 0。原跨模块 19 项失败已重写保留相应正常业务与安全断言并复跑；两个组合的 skip 是同一真实人脸模型场景，模型未安装，未下载。
- 共享夹具消费者 `fixture-consumers.xml`：210 passed、1 failed，exit 1；失败是旧测试未计入视频，修正为图库现有媒体语义后 `video-count-fix.xml` 单项通过。两次为组合证据，并非最终一次全量通过。
- `ui-core-r3.xml`：59 passed，exit 0；追加 `ui-confirm-r3.xml` 复验确认期间折叠、重复提交及刷新。此前测试发现快捷确认成功后误调用已删除函数；已修并复测。
- `static-r2.xml`：100 passed、13 failed，exit 1。以 HEAD 原始网页内容和当前测试做对照，12 项同名同断言失败；地点页面测试在原始页面也缺少其所要求的冻结文案，但对照运行先命中本次改动后的反向断言。原始输出 `static-baseline.xml`、`static-r2.xml` 保留；不能称本次全量静态通过。
- 全部本次修改 Python 文件 Ruff、4 个相关 JS 文件 `node --check` 及 `git diff --check` 通过；Python 3.12.10。未运行真实浏览器；用户自验后记录实际范围。无真实图库操作、无提交推送。

上述各组存在测试重叠，不叠加为总数。完成定义仍要求用户浏览器验证及旧撤销数据兼容缺口；独立审核已按用户指定由 Terra High 完成；真实模型项因权重未安装跳过、未验证；不得标 PASS。容量及正式发布不在本任务范围。

## Terra High 独立受影响面审核（2026-12-16）

审核完整生产变更的 API/前端与旧导航、后台删除路径、各人物操作族和地点幂等重放、旧回执读取与资产清理引用，并核对受影响测试差异及 JUnit。发现 P1：删除历史分页时误删照片识别更新读取函数 `asset_mapping_page`，致该照片的待确认接口异常。已从原实现恢复，审核者复看确认与原函数 AST 一致；`review-read-r2.xml` 40/40 通过（照片识别更新 API、分页和人脸映射/保持等）。

审核未发现第二处可证实的新增生产缺陷。全部修改测试文件的组合 `review-all-changed.xml`：473 passed、13 failed、1 skipped，exit 1；13 项与上文静态基线对照一致，不能称组合全通过，跳过项为缺失真实人脸权重。后续新增 `review-legacy-mixed-r2.xml` 1/1：手工构造旧 UNDO/UNDONE、地点 REVERSED 操作头及旧回执，同库重开后验证重放、请求冲突零写、当前人工事实和 SQLite 完整性/外键检查。审核确认此合成测试并未执行旧版补偿、缺少真实旧 UNDO 明细，且其中两个清理阻断也可能由当前人工事实造成；**不能证明真实旧撤销后的完整数据状态兼容或单独由历史引用阻断清理**，这两项继续待验证。此前重命名测试节点在新组合中已对账。

用户自验浏览器仍 PENDING，真实模型未验证；原卡推荐 DS-H，本次按用户指定使用 Terra High 完成独立受影响面审核，不冒称 DS-H 审核或整卡 PASS。未访问真实图库，未提交或推送。

## 提交授权

用户于 2026-12-16 授权先提交并推送本任务；已知浏览器、真实旧撤销数据及历史引用独立保护验证仍 PENDING，不因此标记 PASS。

提交前以 Git 暂存树导出至项目内隔离目录，复跑上述 latest 定向组合：`P4-UNDO-SIMPLIFY-A-staged.xml` 37/37，exit 0；这不改变上述待验限制。
