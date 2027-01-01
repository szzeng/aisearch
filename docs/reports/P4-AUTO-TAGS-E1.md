# P4-AUTO-TAGS-E1 · 显式标签搜索

2027-01-01，基线 `5c8b9737`，实现和 CLI 验证完成，浏览器验收待做。[任务卡](../tasks/P4-AUTO-TAGS-E1.md)

搜索栏可按名称和别名选择主题、个人标签，支持任一、全部、排除与独立的固定主题。一般关键词意图不变。普通筛选和排名都先按权威成员约束，相关性沿用 5000 上限。纯筛选合成 6200 个成员按 62 页完整遍历，无漏重。所选标签指纹覆盖可用性和成员，翻页、恢复、日期与排名窗口拒绝过期范围。未带条件的请求不加载标签。未发布的自动主题不供搜索，自动识别仍关闭。图片上传、相似图与冻结版搜索未开放标签。E1 阶段只允许选中照片保存，整体保存与规则由 E2 接续。

Terra / high 参与成员约束和前端实现。独立 Sol / low 两轮复核覆盖请求、旧快照、会话失效、保存边界与 UI 路径。修复不可用入口、窗口失效清理、多余上传文件、结果区常驻覆盖提示等问题。首轮出现意图计划缺失、旧 JS 测试环境未模拟新增依赖和额外上传文件被接受等 6 个失败节点，修正后均复测通过。保留旧条件指纹，无标签时不写新字段。

## 定向复现

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8=1
$i = 'api_access api_frontend_routes auto_tags_browse auto_tags_edit auto_tags_evidence auto_tags_incremental auto_tags_lifecycle auto_tags_runs core_api_responsiveness core_search_reliability effective_time_api p2_search_api p2_search_authority p2_search_channels p2_search_endpoint p2_search_image p2_search_rerank_endpoint p2_search_topup p3_person_search_filter p4_favorites_search p4_ocr_prefix_search p4_perf_search_stream p4_person_search_display_names p4_photo_collections p4_photo_smart_collections p4_place_search_flow p4_place_unified p4_place_cn p4_place_auto_flow p4_search_collection p4_search_nl_ux p4_search_similar_asset p4_search_time_browse p4_video_media search_candidate_recheck search_text_mode search_ux_place_picker search_ux_video_time tag_search_api tag_search_scope'.Split(' ') | ForEach-Object { "tests/integration/test_$_.py" }
$u = 'api_frontend auto_tags auto_tags_data p2_search_contracts p2_search_fusion p2_search_rerank p2_search_sessions p2_search_tokens p2_search_upload p3_person_search_contracts p3_person_search_scope p4_place_unified_ui p4_search_intent_unified p4_search_nl_parse p4_search_nl_ui p4_search_similar_asset_ui p4_ui_search_entry p4_ui_shell p4_ui2_batch_select_unify p4_favorites_ux_b_ui packaged_startup_diagnostics photo_collections photo_smart_collections release_windows search_browse_return search_history_unify_ui search_perf_diagnostics search_person_album_link_ui search_place_nl_ui search_session_resume search_tag_filter_ui search_text_mode_ui search_ux_simplify tag_albums_ui tag_editor_ui workspace_isolation photo_window photo_view_info_ui photo_export_ui'.Split(' ') | ForEach-Object { "tests/unit/test_$_.py" }
uv run --no-sync python -m pytest -q $i $u --basetemp=.pytest-tmp/tags-e1-repro --junitxml=test-results/tags-e1-repro.xml
```

本地 JUnit `tags-e1-backend.xml` 445 项与 `tags-e1-final.xml` 843 项均退出 0，按节点去重组合 1205 项通过。补提示后 `tags-e1-notice.xml` 再验 31 项通过，独立复看确认覆盖提示已补齐。Node 语法、Ruff 和差异检查通过。未改 Schema、依赖和底层排序，按受影响面验证，未作全仓回归或正式打包。CLI 不能证明真实布局、键盘交互、真实图库识别效果或大库性能，均未验。
