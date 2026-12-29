# 个人相册优化第一批 · 术语、提示与下一步

2026-12-29 · 4839448 · [任务卡](../tasks/P4-UI-EXPERIENCE-B.md) · [逐页设计](P4-UI-EXPERIENCE-A.md) · IMPLEMENTED / VALIDATION PENDING

## 已实施

- 启动页区分新建数据目录、登记已有数据目录与进入后添加照片文件夹。图库管理、来源卡、进度、相册来源与搜索范围区分一套图库和多个来源。首次建库说明与快速上手文档同步。读取失败引导点“检查建库状态”，未读到来源时不误报为零，文件夹页随失败结束加载提示。
- 搜索帮助、模型不可用提示与“文字搜索”按钮同名。同一错误只显示一次模型指引，保留服务端诊断和请求编号。查询词保留，手动改检索方式才重试。无结果、上传图检索失败分开提示。地图页头用“全库搜索”，地图地区搜索单独说明。
- 精彩事件移除无条件升级重整提醒。区分扫完没有事件、需重整、常住地待生效和整理中。有已保存结果才提示上次结果。保留确认、进度、停止、恢复和重整门禁。
- 使用已有状态和响应。无来源时重绘文件夹提示在请求前返回，测试确认不会额外请求文件夹。未调整接口、查询执行、建库调度、数据库、入口布局或默认展开。独立 gpt-6.2-sol / low 审查并复看，来源重试、建库按钮与旧结果提示问题已修正。

## CLI 复现

在仓库根运行，Python 3.12.10，使用已安装的项目依赖。

~~~powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$env:HF_HUB_OFFLINE="1"
$env:HF_HOME="$PWD\.tmp\ux1229\hf"
uv run --no-sync python -m pytest -q --tb=short --disable-warnings tests/unit/test_p4_ui2_copy_daily_ux.py tests/unit/test_search_text_mode_ui.py tests/unit/test_photo_events_ui.py tests/unit/test_personal_album_c_management.py tests/unit/test_api_refresher_queue.py tests/unit/test_build_status_accuracy.py tests/unit/test_p4_ui_photos.py tests/unit/test_p4_search_similar_asset_ui.py tests/unit/test_personal_album_b_map_controls.py tests/unit/test_workspace_startup.py tests/unit/test_folder_browse.py tests/unit/test_api_frontend.py tests/integration/test_p4_02y_i_source_build.py::test_the_sources_page_carries_the_unified_build_and_sync_entries tests/integration/test_p4_02y_library_refresh.py::test_the_sources_page_wires_the_refresh_entry tests/unit/test_api_source_rename_ui.py tests/unit/test_source_statistics_cache.py tests/unit/test_person_source_detail_ui.py tests/unit/test_search_browse_return.py tests/unit/test_p4_ui_shell.py tests/unit/test_p4_search_nl_ui.py tests/unit/test_p4_place_map_review_ui.py tests/unit/test_search_place_nl_ui.py tests/unit/test_workspace_isolation.py --basetemp=.pytest-tmp/ui-copy-verified --junitxml=test-results/ui-copy/verified.xml
foreach ($file in 'app.js','search.js','photo-events.js') { node --check "src/photo_search/web/$file" }
foreach ($file in 'photo_events_progress_probe.js','photo_events_ui_probe.js') { node --check "tests/unit/$file" }
uv run --no-sync ruff check (git diff --name-only -- tests | Where-Object { $_ -like '*.py' })
git diff --check
~~~

## 验证结果

最终 verified.xml 单次 329 项全部通过，退出 0，失败、错误、跳过均为 0。Node 五个文件语法、变动 Python 测试 Ruff、git diff --check 通过。证据在 test-results/ui-copy/。

初始组合 217 项无失败。改动后首轮两项仍匹配旧的来源名和事件计量单位，更新准确断言后 10 项复测通过。扩大至 329 项后来源改名探针缺少 window，原版 app.js 同样复现，确认与 4839448 文件一致。仅补齐该测试的浏览器环境并增加改名反馈断言，复测两项通过。另一次命令误传参数，退出 4、执行 0 项（final.xml），不计入结果，已按上述正确参数重跑 verified.xml。

## 用户桌面验收（1920×1080 起）

1. 选库时区分数据目录和照片文件夹。进入图库管理，对照新旧来源的建库按钮、统计和改名。若来源读取失败，检查重试入口与文件夹提示。
2. 未启用模型时搜文件名，确认指引只出现一次。点文字搜索，查询词保留。再搜一个无匹配词，确认没有误报模型错误。核对地图页头和地图地区搜索的用途。
3. 回忆 → 精彩事件，对照全部扫完、需要重整和有无旧结果的状态。只观察可用状态，无需为验证触发全量重整。

用户负责浏览器验收。本批未使用浏览器、真实图库、真实模型或打包环境。未跑全量回归，不作容量、延迟或发布结论。
