# P4-AUTO-TAGS-F2 · 事件主题与跨年回忆

2027-01-01 · 基线 `f02f5798` 加本地 F1 · [任务卡](../tasks/P4-AUTO-TAGS-F2.md) · [主方案](../plans/P4-AUTO-TAGS.md#94-后续消费方式)

## 实际行为

- 在「回忆 → 精彩事件」打开一条正常事件，展开「事件主题」。读取该事件最多 24 张代表照片，核实当前事件、日期、可见位置与标签资格。每个主题从最早的命中开始，至少间隔 10 分钟才再计一次。按独立时段数取前 3 项，至少两个时段才展示。首个主题中间时段的照片可作封面建议。已有手选封面不再建议，应用仍由用户通过原「设置封面」操作完成。
- 在「往年今日」或「那年这个月」的「按年分组」页，展开「这些年的主题」。按截至今天的最近 12 个自然年抽样，每月分为四段，每段按日期索引取一张可见照片，上限 576 张。按覆盖年份、样本命中数和标签 ID 排序。每组至少两年，每年一张，组内相邻照片至少间隔 14 天以减少跨年旅行重复，组间同一资产只出现一次。最多 3 组、36 张，可打开公共查看器。
- 抽样可能漏掉稀疏主题。14 天是沿用多日事件长度的保守间隔，不读取完整事件历史，短期内两次不同出行也可能合并取样。无合格主题时显示空态。沿用个人标签与已有兼容的系统发布，人工排除优先。未开启自动识别、运行模型、重建索引或读取用户原图。
- 新增只读 `GET /api/v1/memories/themes` 和 `GET /api/v1/memories/events/{event_id}/themes`。两处默认收起，开关关闭则隐藏。展开才查询，缩略图只请求当前资产的缓存地址。收起、离开、标签变更及事件写操作时清除临时结果并中止请求。保留原来的回忆分类和缓存，事件标题、分组、忽略、手动封面与保存范围不变。

## 验证与复核

Terra / high 分工实现查询、API 及前端。前端子代理在补充宿主探针时因工作区额度中断，主代理接手完成。按用户指定，由主代理本人代替 Sol L 独立审查交付代码，复现问题后修复并以 CLI 复验。没有调用 Sol L。

- 人工复查了实际 SimpleEventDiscovery、事件隐藏后失效、人工封面、机器发布资格、个人标签变更、预算故障、路由开关、取消、回忆缓存隔离、查看器和打包验收。复核发现初版仅把时间间隔用作门槛，排序仍受连拍数量影响。先用 6 张集中拍摄与 3 个分散时段复现，再按独立时段计分。同步补齐打包检查的失败判定与空库接口验证。
- 双库测试各 6,576 条合成资产，前 576 条分布在 12 年各月，另 6,000 条同标签资产位于时间样本外。相同本地 ID 和不同名称无串库，失效只影响本库。查询计划显示两路标签匹配都按资产索引查找，标签批量查询一次，目录连接无新增写入。该证据不代表真实图库延迟。
- 改动前 CLI 61 项有 1 项已知失败，回忆卡片测试桩缺少日期分组控件。补齐控件与已渲染版本，保留范围、过期拒绝、保存内容原断言。开发期间还修正了合成事件缺 GPS、预览时间间隔、机器发布后版本和测试导入问题。失败证据见本地 `tags-f2-before.xml`、`tags-f2-rank.xml` 与 `terra-f2-*.xml`，最初收集失败的 XML 已被重跑覆盖。
- 受影响组合 `tags-f2-final.xml` 736 项和补充复验 `tags-f2-reviewed.xml` 18 项均退出 0，无失败、错误或跳过。按节点去重后 **737 项通过**，新增一项空库冒烟契约，复验同时加强了查看器导航与错误缩略图地址断言。这是组合证据。Ruff、Node 语法和差异检查通过。
- CLI 仅用隔离合成数据。未做浏览器桌面、窄窗、焦点与真实查看器验收，未访问真实图库、模型或运行 Windows 包。未变更 Schema、依赖或全局搜索语义，无全仓与正式发布验收结论。

## 复现

在仓库根目录用 PowerShell 运行。下方首条 pytest 命令按当前测试树已包含新增的空库用例。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$i='tag_memory_api tag_memory_scope photo_events_api photo_events_enrichment photo_event_locations p4_photo_memories_api effective_time_api api_access api_frontend_routes core_api_responsiveness p4_perf_catalog_reads auto_tags_browse auto_tags_edit auto_tags_protection album_tag_api album_tag_scope p4_ui_timeline_integration p4_video_media'.Split(' ') | ForEach-Object { "tests/integration/test_$_.py" }
$u='memory_themes_ui personal_album_b_memory_actions p4_memories_timeline_ui p4_photo_memories photo_events_ui photo_events_accumulator photo_events_cache photo_events_day_revision photo_events_day_store photo_events_dedup photo_events_enrichment photo_events_filter photo_events_home_base photo_events_manual photo_events_replay photo_events_routine photo_events_rules photo_events_scan photo_events_service photo_events_simple_display photo_events_simple_store api_frontend browse_cards p4_browse_consistency_ui p4_location_ui p4_ui_flat_icon_theme photo_folder_ui p4_ui2_copy_daily_ux photo_view_info_ui p4_favorites_ux_b_ui p4_ui_photos p4_ui_shell photo_timeline_context tag_editor_ui tag_albums_ui workspace_isolation packaged_startup_diagnostics release_windows'.Split(' ') | ForEach-Object { "tests/unit/test_$_.py" }
uv run --no-sync python -m pytest -q $i $u --tb=short --basetemp=.pytest-tmp/tags-f2-repeat --junitxml=test-results/tags-f2-repeat.xml
uv run --no-sync python -m pytest -q tests/integration/test_tag_memory_api.py tests/integration/test_tag_memory_scope.py tests/unit/test_memory_themes_ui.py tests/unit/test_personal_album_b_memory_actions.py --tb=short --basetemp=.pytest-tmp/tags-f2-reviewed --junitxml=test-results/tags-f2-reviewed.xml
git diff --check
```
