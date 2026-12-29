# P4-BROWSE-CARDS-B · 浏览卡片 P2

**IMPLEMENTED / VALIDATION PENDING** · 2026-12-30 · [任务卡](../tasks/P4-BROWSE-CARDS-B.md)。起点 d4b20f3 加已有 UI 和卡片 A 工作区，恢复后在 62a0ad9 加当前工作区复跑。用户指定仅 CLI，浏览器自行验收。

## 实现与边界

- 搜索按既有 `hit_reason` 和 `matched_text` 展示文件名、地点、图片文字等命中字段。以图搜图标“画面相似”，悬停或聚焦显示相关度或相似度名次。按时间查看时标出原排名及时间含推定，纯筛选说明在结果区只出现一次。未改变搜索解析、排序或候选。
- 文件夹仅在同一来源按目录段忽略大小写去掉当前前缀，递归时保留下级目录。公共位置行优先收缩目录和文件名中段，保留文件尾部、不可用和多位置提示。悬停可看完整来源与相对路径，拒绝绝对路径和上级路径。
- 人物时间轴只有同一检测产物中还有其他人脸时才补目标头像。沿用已确认成员、排除、手动取消和替代规则。合集区分成员与单独收录，失联提示待重新关联。时间轴每卡最多懒加载 3 张头像，两个来源都存在时各留位置。封面等专用模式保留原信息。
- 地点和旅行按照片补本地地名，地图保留原精确行政区和悬停数据。区分手动、GPS 行政区、附近城市候选。缺失时不借用其他照片的地名。地图保留等高地名行，不新增逆地理编码。旅行卡片复用已验证索引，若冷启动跳过事件摘要且缓存未就绪，附近城市候选可暂缺，手动与 GPS 行政区仍可显示。
- 地图只在当页缺精确地名且有活动包候选记录时请求冷校验。复用地点读取锁和文件读取槽，在 Catalog 工作线程及快照外核验，再重读一次当前页以校验游标及包身份。失败按包身份和指针修订退避 60 秒。无新增端点、数据库迁移或业务写入。已核对 packaged_api_smoke.py 及 release_050 系列脚本，新增投影兼容既有检查。

## CLI 验证

- 主组合 `cards-b-final.xml` 685 项通过。后续修复地图冷启动及并发，补强纯筛选和合集查询计划断言，调整人物路径样式。增量 `cards-b-verified.xml` 338 项通过，该会话中断后退出码不可取，两组覆盖重叠。
- 恢复后合并上述两组涉及的 71 个测试文件，在当前工作区一次执行 **808 项全部通过**，退出 0，错误、失败、跳过均为 0。结果见 `test-results/cards-b-resume.xml` 及同名 .exit、.log。地图视频迁移查询计划用例有一条既有 record_property 与 JUnit xunit2 格式兼容警告。
- 首轮 `cards-b-unit.xml` 558 项中有 3 项失败。两处 Node 测试桩误用了外层不存在的 document，改用各自 Element，另一处同步缓存版本断言。35 项聚焦复跑和主组合关闭失败。清理事件测试原有未用导入并整理地图导入后，ruff、8 个生产脚本及卡片探针的 Node 语法、git diff --check 通过。
- SQL 跟踪及执行计划覆盖人物一次批读、合集两次批读、按素材和人脸索引检索。合成场景覆盖同一照片不同目标人物、旧封面、单独收录、分页、地点手动取消和排除、同距及超限候选、包切换、并发冷读共用一次文件校验、模拟无效清单退避。旅行接口透传使用替身注入，地名选择另用合成数据库验证。SQL 次数不代表真实延迟。
- 独立 GPT-6.2 Sol / low 复核发现地图候选、冷校验、历史封面、路径大小写和地名来源截断问题。增量复核提出并发首读可能漏候选，改为在原页快照携带冷包身份后复看无阻断。

## 复跑

在仓库根目录使用 Python 3.12.10 执行。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TMP="$PWD\.pytest-tmp"
$env:TEMP=$env:TMP
New-Item -ItemType Directory -Force .pytest-tmp,test-results | Out-Null
$integration = 'core_api_responsiveness p2_place_page p3_person_place_interleave p4_map_stall_diagnostics p4_merge_collections p4_person_album_perf p4_person_albums p4_place_auto_flow p4_place_cn p4_place_map_api p4_place_region_album p4_place_search_flow p4_place_unified p4_ui_timeline_integration photo_event_locations photo_events_api photo_events_enrichment'.Split(' ') | ForEach-Object { "tests/integration/test_$($_).py" }
$unit = 'api_frontend browse_cards folder_browse p4_browse_consistency_ui p4_favorites_ux_b_ui p4_location_summaries p4_location_ui p4_map_cluster_preview p4_map_context_restore p4_map_first_page_reuse p4_map_focus_retry p4_map_open_race p4_map_selected p4_map_stall p4_map_thumbnail_markers p4_map_virtual_grid p4_perf_map_grid p4_perf_map_paging p4_place_cn_ui p4_place_map_review_ui p4_place_unified_ui p4_random_browse p4_search_nl_ui p4_search_similar_asset_ui p4_ui_people_d p4_ui_photos p4_ui_shell p4_ui_timeline_core p4_ui2_batch_select_unify p4_ui2_closeout_flow p4_ui2_copy_daily_ux p4_ui2_map_photo_hover p4_ui2_place_album_nav_a p4_ui2_scroll_load_a person_album_photo_caption_ui person_preview_navigation_ui personal_album_b_map_controls personal_album_b_memory_actions personal_album_b_place_picker personal_album_b_review_summary photo_events_cache photo_events_enrichment photo_events_filter photo_events_home_base photo_events_manual photo_events_service photo_events_ui photo_folder_ui photo_timeline_context photo_window search_browse_return search_place_nl_ui search_text_mode_ui smart_collection_frontend'.Split(' ') | ForEach-Object { "tests/unit/test_$($_).py" }
uv run --frozen python -m pytest -q $integration $unit --basetemp=.pytest-tmp/cards-b-repeat --junitxml=test-results/cards-b-repeat.xml
```

## 浏览器待验

请在搜索页对照文字、图搜、纯筛选和切换时间后的名次，在文件夹核对本级和递归长路径，在人物页核对同一合照和混合合集，在地点、地图和旅行页核对地名与来源。关注窄卡溢出、提示、头像布局、滚动、打开和返回。未调用浏览器，未访问真实图库，未执行全仓回归、容量或 Windows 打包验收。
