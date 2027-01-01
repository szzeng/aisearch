# P4-AUTO-TAGS-F1 · 人物与地点相册内筛选主题

2027-01-01 · 基线 `f02f5798` · [任务卡](../tasks/P4-AUTO-TAGS-F1.md) · [主方案 §9.4](../plans/P4-AUTO-TAGS.md#94-后续消费方式)

## 使用

在单个人物或地点相册的时间轴展开「筛选主题」，选择一项即可查看交集。例如进入某座城市后选「日落」，只看这座城市中带有该主题的照片。再次展开可换主题或清除筛选。原相册归属和总数保持不变。

- 候选按**整个当前相册**中的有效照片去重计数，最多 12 项，同数按标签 ID 排序。日期条件进一步缩小结果，当前页和某一月份的照片数都可能少于选项旁的计数。
- 个人标签有有效成员即可出现。系统主题须有兼容的已发布结果，人工选择优先。自动识别仍默认关闭，未发布时可能只有个人标签或没有选项。关闭主题功能时隐藏入口。
- 本次未扩展到人物合集、地图、搜索建议、事件或回忆。沿用 Schema 57 和原有依赖，未触发识别、重扫或图库迁移。

## 查询与状态

1. 展开才请求 `GET /api/v1/timeline/album-tags`，复用时间轴的规范人物或地点成员条件。前端一次只选一个 `album_tag_key`，列表、时间桶、前后翻页、日期与位置定位、返回均沿用同一范围。切换相册时清除旧选择，晚到的响应不能覆盖新相册。
2. 键校验图库、相册、标签定义与成员版本以及相册内的有效成员摘要。错库、错相册、成员变更或不再进入前 12 项时拒绝旧筛选。失效后停止翻页和定位，提示重选或清除。已筛选卡片只用缓存缩略图地址。
3. 普通首屏不查主题。展开时一条成员查询从相册出发，按资产索引核对人工和机器结果，去重后流式计算摘要，再批量查名称。缓存最多 64 个相册摘要，受读快照前后的数据库版本约束。翻页在原查询中按资产与标签验证，避免先列出全库的热门标签成员。相册很大或数据库写入使缓存失效时仍需重新统计。
4. 合成库中，普通列表和时间桶未触发统计，首次展开及随后不变快照的翻页与定位合计统计一次。额外插入 6000 张同标签的相册外照片后，核对了实际聚合与筛选 SQL 的查询计划及返回结果。这些证据只说明查询方式和结果，不代表真实图库延迟。

## 验证与独立复核

- Terra / high 分工实现相册标签查询和共用时间轴控件。主线程接入 API、补齐测试并修复问题。独立 Sol / low 首轮发现卡片未使用缓存限定地址、热门标签可能扩大扫描、主题失效后仍能向上翻页。修复后复看无剩余阻断。Node 探针直接运行两种卡片渲染器，并覆盖选择、清除、失效、迟到响应、开关与恢复。
- 最初 API 5 项中 2 项失败，合成库缺有效日期初始化与回填，补齐后 5 项通过。首轮受影响组合 684 项中 7 项失败。基线重跑同 7 项，只有人物页静态资源版本断言在基线也失败。同步版本断言、补齐 5 个脚本切片所需依赖、恢复普通时间轴请求时序后，定向 84 项通过。
- 边界用例复现旧时间轴路由接收过大人物编号后 SQLite 溢出。列表和时间桶现与新接口统一限制正 64 位有符号整数，超界返回 422。修复前的 `tags-f1-overflow.xml` 保留作失败证据。
- 修复前一轮 695 项已通过。补齐编号边界和其他时间轴调用方后，最终受影响组合 **752 项通过**，无失败、错误或跳过，退出码 0，见 `tags-f1-verified.xml`。两轮不累加。Ruff、四个 JS 文件的 Node 语法与差异检查通过。
- 未触发全仓或正式发布回归。已更新打包冒烟契约，未运行实际 Windows 包。按用户要求仅用 CLI 和隔离合成库，未访问真实图库、用户原图或模型。真实页面的桌面、窄窗、键盘焦点、展开选择与返回操作仍待验。

## 复现

在仓库根目录用 PowerShell 运行。JUnit 和中间失败记录保留在本地 `test-results/tags-f1-*.xml`。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$i='album_tag_api album_tag_scope api_access api_frontend_routes auto_tags_browse auto_tags_edit auto_tags_lifecycle auto_tags_protection core_api_responsiveness effective_time_api folder_browse_integration p2_place_page p3_persons_page p4_perf_catalog_reads p4_person_albums p4_person_collections p4_person_semantic_repair p4_photo_memories_api p4_place_cn p4_place_region_album p4_place_unified p4_ui_timeline_integration p4_video_media tag_search_api tag_search_scope tag_smart_api tag_smart_core p4_merge_collections p4_place_auto_flow p4_place_map_api p4_search_collection person_browse_snapshots'.Split(' ') | ForEach-Object { "tests/integration/test_$_.py" }
$u='album_tag_filter_ui api_frontend browse_cards p4_collection_faces_ui p4_favorites_ux_b_ui p4_memories_timeline_ui p4_perf_source_photo_policy p4_perf_timeline p4_person_collection_count_ui p4_person_collection_ui p4_place_cn_ui p4_place_unified_ui p4_ui2_batch_select_unify p4_ui2_copy_daily_ux p4_ui2_place_album_nav_a p4_ui2_scroll_load_a p4_ui_flat_icon_theme p4_ui_people_d p4_ui_photos p4_ui_shell p4_ui_timeline_core packaged_startup_diagnostics person_album_photo_caption_ui person_cleanup_ui person_context_window_ui person_count_ui person_cover_ui person_detail_batch_ui person_face_write_avatar_ui person_hide_selection_ui person_inbox_confirm_ui person_inbox_create_ui person_inbox_hide_ui person_loaded_pages_ui person_preview_navigation_ui person_quality_ui person_rematch_ui person_small_fixes_ui person_sort_ui person_source_detail_ui photo_date_navigation photo_timeline_context photo_view_info_ui photo_window release_windows search_history_unify_ui search_person_album_link_ui search_tag_filter_ui tag_albums_ui tag_editor_ui workspace_isolation'.Split(' ') | ForEach-Object { "tests/unit/test_$_.py" }
uv run --no-sync python -m pytest -q $i $u --tb=short --basetemp=.pytest-tmp/tags-f1-verified --junitxml=test-results/tags-f1-verified.xml --durations=8
node tests/unit/album_tag_filter_ui_probe.js
git diff --check
```
