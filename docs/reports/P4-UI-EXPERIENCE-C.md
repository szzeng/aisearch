# 个人相册优化第二批 · 范围、保存与返回

2026-12-29 · IMPLEMENTED / VALIDATION PENDING · [任务卡](../tasks/P4-UI-EXPERIENCE-C.md) · [逐页方案](P4-UI-EXPERIENCE-A.md)

## 改动

- 批量工具栏区分全选或反选当前列表的数量、跨页已选总数与 500 项上限，提示完成选择与切换浏览模式的影响。导出预览分开列出所选、可导出、跳过、文件总数和实况配套视频。续传提示选择上次未完成的文件夹。
- 搜索区分已选项、整次排名候选、全部筛选命中和智能规则。保存与追加使用同一已确认搜索的数量及截断提示，筛选保存说明 5000 项上限。回忆显示保存的精选张数，精彩事件显示整个事件的项数。普通合集明确移出范围，智能合集保留排除和恢复。
- 人物页区分合并到已有的人物、移出合集人物和恢复所选人脸。地点跨页固定会替换选择，最多 2000 条，明确取消归属和恢复自动判断的后果。修复固定完成后数字变化、原有勾选和行高亮未刷新的问题。
- 关闭预览与离线缓存提示更明确。关联浏览仅在既有返回校验通过时标明来源，沿用历史后退和失效保护。原方案 K14 按[已确认决定](P4-UI-GLOBAL-CONSISTENCY.md)保留地图侧栏“地点”，不恢复顶部重复链接。
- 复用已有列表、服务端确认数量和历史状态。固定完成时同步一次已加载的勾选框，未增加请求、轮询、数据库扫描或改变选择算法、提交参数及确认步骤。未改 API、数据库、入口和打包契约。无全量回归触发项。

## 验证

- 以 4839448 加第一批工作区为起点。beforeC 431 通过、4 失败，退出 1。回忆测试补齐 AbortController，按方法区分预览读取和保存，验证过期不提交、有效仅提交一次。智能合集测试补齐真实导航范围，增加缺失和错配拒绝断言。fastC 66 项通过。
- 新增地图侧栏保护后，finalC 433 通过、3 失败，退出 1。保留“恢复所选照片的自动判断”原按钮，将后果放在旁边，并补充范围断言。rerunC 434 通过、2 失败，退出 1。
- 新增地点模拟测试 freezeBefore 2 通过、1 失败，退出 1，复现跨页固定后首行仍未勾选。复用 syncSuggestionSelection 后 freezeAfter 142 项通过，退出 0。10 页各 200 条即停止，旧选第 2001 项已清除，反选后固定标记消失。该轮覆盖最后改动的地点代码、页面和测试。
- 以 JUnit 类名和用例名核对 rerunC 与 freezeAfter，重叠 140 项，新增 2 项。**组合证据共 438 项，436 通过、2 失败，零错误、零跳过**。13 个变更 JS 的 Node 语法检查、变更测试 Ruff 与 git diff --check 退出 0。独立 gpt-6.2-sol / low 复核及地点修复复看无新增阻断。
- 两项失败均在 beforeC 存在。[test_photo_window.py](../../tests/unit/test_photo_window.py) 的 test_map_cluster_window_bidirectional_keeps_snapshot_order 和 test_map_cluster_page_different_requests_do_not_reuse_inflight_response 仍提取 45018eb 切换地图时移除的 requestClusterWindow 和 requestClusterPage。保留失败，未修改地图分页或跳过测试。现用地图上下文恢复与地点导航探针通过。

## CLI 复现

在项目根目录使用 Python 3.12.10 和已有依赖。原始日志与 JUnit 保留在 test-results/ui-scope/。以下命令在当前代码复跑同一组用例。

~~~powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$env:HF_HUB_OFFLINE="1"
$env:HF_HOME="$PWD\.tmp\ux1229\hf"
New-Item -ItemType Directory -Force test-results/ui-scope | Out-Null
$cases = @(
    "tests/unit/test_p4_favorites_ux_b_ui.py"
    "tests/unit/test_photo_export_ui.py"
    "tests/unit/test_photo_export.py"
    "tests/unit/test_p4_ui2_batch_select_unify.py"
    "tests/unit/test_photo_window.py"
    "tests/unit/test_photo_view_info_ui.py"
    "tests/unit/test_context_viewer_time.py"
    "tests/unit/test_photo_folder_ui.py"
    "tests/unit/test_photo_timeline_context.py"
    "tests/unit/test_search_browse_return.py"
    "tests/unit/test_search_text_mode_ui.py"
    "tests/unit/test_p4_search_similar_asset_ui.py"
    "tests/unit/test_smart_collection_frontend.py"
    "tests/unit/test_photo_collections.py"
    "tests/unit/test_photo_smart_collections.py"
    "tests/unit/test_p4_photo_memories.py"
    "tests/unit/test_p4_memories_timeline_ui.py"
    "tests/unit/test_personal_album_b_memory_actions.py"
    "tests/unit/test_photo_events_ui.py"
    "tests/unit/test_person_detail_batch_ui.py"
    "tests/unit/test_person_group_batch_confirm_ui.py"
    "tests/unit/test_p4_person_collection_ui.py"
    "tests/unit/test_p4_collection_faces_ui.py"
    "tests/unit/test_person_hide_selection_ui.py"
    "tests/unit/test_p4_ui2_place_album_nav_a.py"
    "tests/unit/test_p4_place_unified_ui.py"
    "tests/unit/test_p4_place_map_review_ui.py"
    "tests/unit/test_personal_album_b_map_controls.py"
    "tests/unit/test_p4_map_context_restore.py"
    "tests/unit/test_personal_album_b_place_picker.py"
    "tests/unit/test_p4_browse_consistency_ui.py"
    "tests/unit/test_api_frontend.py"
    "tests/unit/test_p4_ui_photos.py"
    "tests/unit/test_p4_ui2_copy_daily_ux.py"
    "tests/integration/test_p4_search_collection.py"
    "tests/integration/test_p4_photo_collections.py"
    "tests/unit/test_p4_place_cn_ui.py"
)
uv run --no-sync python -m pytest -q --tb=short --disable-warnings @cases --basetemp=.pytest-tmp/ui-scope-recheck --junitxml=test-results/ui-scope/recheck.xml
uv run --no-sync ruff check (git diff --name-only -- tests | Where-Object { $_ -like '*.py' })
git diff --name-only -- src tests | Where-Object { $_ -like '*.js' } | ForEach-Object { node --check $_; if ($LASTEXITCODE) { throw $_ } }
git diff --check
~~~

## 桌面验收待用户确认

按用户要求未打开浏览器，未访问真实图库。1920×1080 起重点检查工具栏、保存菜单及提示换行，跨页反选与导出，搜索后退恢复照片和勾选，快速切图与失效返回，回忆精选与整组数量，合集排除恢复，合照逐脸、同名地点与跨页固定，地图返回层级。真实视觉、交互与延迟待验。
