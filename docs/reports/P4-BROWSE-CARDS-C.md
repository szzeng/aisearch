# P4-BROWSE-CARDS-C · 浏览卡片 P3

**IMPLEMENTED / VALIDATION PENDING** · 2026-12-30 · 基线 62a0ad9 加已有卡片 A/B 工作区。[任务卡](../tasks/P4-BROWSE-CARDS-C.md)

## 目标与实现

- 普通照片卡以时间为首行，按页面追加命中原因、收藏时间、收录编号、人物或地点，文件位置收在底部。时间用 0.8125rem、600 字重及等宽数字，辅助信息用 0.75rem。共用 1.125rem 行高、0.1875rem 行间距和 0.5rem 留白。暗色与亮色沿用现有语义颜色。
- 采用同行拉齐，内容多的卡允许自然增高，其他行无需为缺少的信息留白。人物时间来源并入首行，头像排在其后。回忆封面、事件封面、地点目录和人物入口保留特殊设计。地图虚拟网格依赖首卡测量，统一保留日期、地名和路径空间，失败占位也保持方形。
- 搜索与智能合集的名次仅在悬停或聚焦时叠在缩略图右下角，避让选择框和离线提示，不占常驻文字行，不拦截点击。保留原始排名、时间、路径提示和独立按钮。更新七个页面的资源版本。
- 仅前端展示和测试变更。未改检索、排序、分页、接口、数据库、打包入口或资源加载逻辑。未新增计时器、请求、逐卡布局读取或滚动监听。

## CLI 证据

- 最终 62 个文件共 **580 项通过**，退出 0，失败、错误及跳过均为 0。有两条测试客户端依赖弃用警告。测试结果和退出码保留在 `test-results/cards-c-final.xml`、同名 .log 与 .exit。四个生产 JS 和两个探针通过 Node 语法检查，修改的 Python 测试通过 ruff，git diff --check 通过。
- 首轮 578 项中 2 项失败，原始 JUnit 为 `cards-c-ui.xml`。随机时间断言同步新增主时间类，保留推定、未知和收藏排序检查。人物 Escape 用例的模拟窗口原来仅留下最后注册的键盘监听，改为同类监听按注册顺序派发，保留全部退出、输入框与写入保护断言。聚焦 104 项通过。补充卡片顺序、排名位置、地图行高约束与缓存版本一致性检查。
- 独立 GPT-6.2 Sol / low 审查指出桌面搜索缩略图下限变化、回忆文件行未对齐。恢复原 10rem 下限并补齐回忆规则，增量复核无阻断。测试范围按 A 级展示改动选取，未跑全仓、真实图库或 Windows 打包。

## 复跑

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TMP="$PWD\.pytest-tmp"
$env:TEMP=$env:TMP
New-Item -ItemType Directory -Force .pytest-tmp,test-results | Out-Null
$names = @'
    api_frontend browse_cards folder_browse p4_browse_consistency_ui p4_favorites_ux_b_ui p4_location_summaries
    p4_location_ui p4_map_cluster_preview p4_map_context_restore p4_map_first_page_reuse p4_map_focus_retry p4_map_open_race
    p4_map_selected p4_map_stall p4_map_thumbnail_markers p4_map_virtual_grid p4_perf_map_grid p4_perf_map_paging
    p4_place_cn_ui p4_place_map_review_ui p4_place_unified_ui p4_random_browse p4_search_nl_ui p4_search_similar_asset_ui
    p4_ui_people_d p4_ui_photos p4_ui_shell p4_ui_timeline_core p4_ui2_batch_select_unify p4_ui2_closeout_flow
    p4_ui2_copy_daily_ux p4_ui2_map_photo_hover p4_ui2_place_album_nav_a p4_ui2_scroll_load_a person_album_photo_caption_ui person_preview_navigation_ui
    personal_album_b_map_controls personal_album_b_memory_actions personal_album_b_place_picker personal_album_b_review_summary photo_events_ui photo_folder_ui
    photo_timeline_context photo_window search_browse_return search_place_nl_ui search_text_mode_ui smart_collection_frontend
    search_ux_simplify photo_view_info_ui photo_export_ui photo_display_issues_ui photo_date_navigation person_ux_simplify_ui
    person_small_fixes_ui person_loaded_pages_ui person_cover_ui person_context_window_ui p4_person_collection_ui p4_ui_search_entry
    p4_ui_flat_icon_theme workspace_startup
'@
$files = $names.Trim() -split '\s+' | ForEach-Object { "tests/unit/test_$($_).py" }
uv run --frozen python -m pytest -q $files --basetemp=.pytest-tmp/cards-c-repeat --junitxml=test-results/cards-c-repeat.xml
```

## 地图时间下方空行修正

用户截图显示单行时间与地名之间空了一行。初版按两行固定时间高度，单行内容也保留第二行。现将时间、可选地名、文件位置放在同一说明区，按内容自然排列，无地名时省去空节点。常规窗口按实高回收，仅旧虚拟网格保留说明区总高度来稳定滚动步长。同步更新地图样式和脚本版本。

在 879dab3 基础上定向 107 项通过，退出 0，无跳过。新增合成卡片用例覆盖截图中的深圳市福田区、推定时间及无地名，样式检查覆盖自然行高、旧网格总预算和徽标隔离。Node 语法、ruff、git diff --check 及独立 GPT-6.2 Sol / low 增量复核完成。仅 CLI，修正后实际显示待用户验收。沿用上方环境变量。

```powershell
$files = Get-ChildItem tests/unit/test_*.py | Where-Object BaseName -Match '^test_(p4_(perf_)?map_.*|p4_ui2_map_photo_hover|p4_location_ui|p4_place_map_review_ui|browse_cards|personal_album_b_map_controls|baidu_map_region_search|map_init_race|photo_window)$' | ForEach-Object FullName
uv run --frozen python -m pytest -q $files --basetemp=.pytest-tmp/cards-map-gap --junitxml=test-results/cards-map-gap.xml
```

## 用户浏览器自验

按用户要求未调用浏览器。建议核对搜索和智能合集悬停、键盘聚焦与离线状态，人物单人和合照混排，收藏时间与长路径，旅行和地图有无地名时的对齐。检查窄屏、暗色及放大后的换行、选择、打开与返回、滚动回收。实际像素、输入交互和滚动性能待验。
