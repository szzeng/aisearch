# P4-PHOTO-CONTEXT-FOLDER-BROWSE-A-F1 实施报告

状态：IMPLEMENTED / VALIDATION PENDING。基线 `341a6f1`；用户自行浏览器验收，不提交、不推送。

关联时间锁定可信拍摄范围并隐藏冲突控件，退出恢复普通控件与偏好；关联范围变化先决定定位请求，避免先请求普通窗口；定位重试重建目标并执行滚动与高亮，文件夹暂停重开优先使用当前可见资产；图库选项依据当前状态恢复，缺失来源保留明确提示及用户选择，清除图库时清理目录路径。目标窗口和分页沿用既有实现，未改后端、Schema 或个人图库。

自动验证（Python 3.12 环境、Node，JUnit 在忽略目录）：

- `pytest -q tests/unit/test_photo_timeline_context.py tests/unit/test_photo_folder_ui.py tests/unit/test_photo_view_info_ui.py tests/unit/test_p4_memories_timeline_ui.py tests/unit/test_p4_ui2_scroll_load_a.py tests/unit/test_person_preview_navigation_ui.py --junitxml=test-results/context-f1-targeted-rerun.xml --basetemp=.pytest-tmp/context-f1-targeted-rerun`：44 passed，退出码 0。
- 复核修复后同一 44 项组合复跑：`test-results/context-f1-reviewfix-final.xml`，44 passed，退出码 0；随后只调整图库不可用提示及普通筛选按钮恢复，受影响增量 `test-results/context-f1-status-fix-2.xml`：6 passed，退出码 0。上述为组合证据。
- 扩展组合 `test-results/context-f1-affected.xml`：93 passed、7 failed，退出码 1；7 个失败在隔离的 `341a6f1` 原始代码上逐项复现（`test-results/context-f1-baseline-failures.xml`，退出码 1）：三个人物测试桩缺少 window.addEventListener、两项历史地图测试截取已不存在函数、一项照片页静态旧断言、一项图库重命名测试桩缺少 window。基线归档解包时中文文档文件名报错，所需测试与前端文件已解出，失败证据按上述范围使用。
- 新增选择器测试首次因测试文件缺少 `Path` 导入失败（`context-f1-targeted.xml`），补全导入后上述 44 项通过。
- 浏览器真实定位、视觉、同步恢复、完整请求计数及用户图库体验待用户验收；未作性能时延或容量承诺。

独立复核：Sol / low（gpt-6.2-sol）发现关联日期清除、图库历史恢复、失效来源与旧请求重放等问题，已修复并复看；后续提示和普通筛选按钮恢复问题已修复并复看，未发现剩余代码阻断。滚动条拖动或辅助滚动时的迟到定位取消仍待真实浏览器验证。

2026-12-20：用户后续要求提交并推送，覆盖原先不提交、不推送的限制；浏览器验收仍待完成。
