# P4-AUTO-TAGS-E2 · 标签规则与合集

2027-01-01 · 基于 `5c8b9737` 和本地 [E1](P4-AUTO-TAGS-E1.md)。[任务卡](../tasks/P4-AUTO-TAGS-E2.md) · [主方案](../plans/P4-AUTO-TAGS.md#search)

## 使用与行为

以“海边日落”为例，固定海边，包含日落，排除废片，再保留时间或人物条件。可将服务端确认过的搜索保存成智能合集，或将当次结果保存到普通合集。纯筛选跟随有效成员，文字和综合使用现有排名快照，综合只取原有模型阈值内的高度匹配。普通合集固定当次照片，智能合集的局部排除不修改照片标签。

- 规则只存库标识、包含与排除 ID、匹配方式和固定 ID。不固化名称、成员版本或临时指纹。改名后详情显示新名，旧规则与无标签请求保持原有结构。未核验成员的目录不显示标签规则的缓存封面和数量。
- 标签排名过期或刷新中不展示、不另存旧照片。读取时只加入本规则引用的标签依赖。首次发布、替换与后台刷新在写事务里核对**实际产生候选的搜索指纹**，防止成员先改再恢复时把中间结果发布出去。沿用已有队列、请求去重、租约及中断恢复。普通合集创建、追加和另存在最终写入前再验指纹，幂等重放仍优先。
- 停用前按需读取 `GET /api/v1/tags/{tag_id}/references?library_id=…`。只统计本库引用，最多显示三个合集名。停用请求携带 `reference_version`，在同一写事务重新核实。引用有变则拒绝，已停用时保留规则和照片关联，可恢复标签或替换规则。开关关闭、换库、无兼容发布结果时不扩展为全库搜索。
- 沿用 Schema 57 和原有依赖。未启动真实图库自动识别，未接入 F1 或回忆。新接口和前端资源已同步检查打包冒烟契约。

## 搜索耗时对照

CLI 使用同一台机器的隔离合成库，1 万条照片记录，单个个人标签覆盖 6000 条。文字 `sunset` 匹配 1000 条，叠加标签匹配 600 条。每次取首页 50 条，先预热，再各测 11 次，记录本机进程内 API 请求中位耗时，单位为毫秒。对照组从 Git 提取 D2 的源码并在测试中核实实际导入路径。

| 查询 | D2 普通 | E1+E2 普通 | 标签版本变化后 | 重复同条件 |
|---|---:|---:|---:|---:|
| 纯筛选 | 11.02 | 10.76 | 27.83 | 19.88 |
| 文字 | 19.19 | 19.07 | 44.70 | 37.39 |

普通搜索未见明显变化。选择标签后需要计算交集，版本变化后还要重算成员摘要。这里的冷读指提交一次标签版本变更后重查，不含进程启动。结果只代表此样本，不包含真实千问推理、原盘读取、浏览器绘制或真实库并发。

读取路径复用摘要缓存，列表不逐项计算成员。保存与刷新申请、候选发布走已有前台写线程。写事务验证需流式遍历所引用的有效成员，发布事务一次遍历计算两类指纹。5000 上限只限制排名候选和普通合集一次整体保存，不限制标签成员数。热门标签、多条件叠加和后台持续写入时成本可能增加，未测真实库锁等待。

## 验证和复现

Terra / high 承担智能合集核心与前端编码。独立 Sol / low 复核真实路径，发现并推动修复刷新期间先改再恢复的错误发布风险，另补过期计数、旧合集行为与并发刷新已完成时的界面恢复。仅以隔离数据 CLI 验证。无迁移、依赖或发布变更，按受影响面定向验证。

- 早期 `tags-e2-baseline.xml` 90 项通过、1 项失败。静态另存的并发注入使用了其他线程的 SQLite 连接。改用执行写入的连接，保留原 409、错误码和无残留断言。早期 API 用例的辅助模块路径、缓存返回字段、个人标签移除动作，以及前端探针和引用确认用例均已纠正并复跑。原始失败留在本地。
- 本地 JUnit `tags-e2-final.xml` 963 项通过，收尾 `tags-e2-close.xml` 220 项通过，均退出 0。去重组合 966 项通过，无跳过。已核对早期失败节点、三种静态写入前并发纠错的无残留断言和刷新时成员恢复原状的拒绝发布。Node 语法、Ruff 与差异检查通过，独立复看无阻断。
- 合成向量的综合搜索采用测试空间专用阈值，验证强匹配筛选、刷新与另存。未下载或运行真实模型。未做全仓回归、正式 Windows 打包、实际多库评测或容量验收。浏览器待验范围包括桌面和窄窗的入口、筛选、焦点、规则摘要、停用确认与刷新后交互。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8=1
$i = 'tag_smart_api tag_smart_core tag_search_api tag_search_scope p4_photo_smart_collections p4_photo_collections p4_search_collection auto_tags_browse auto_tags_edit auto_tags_lifecycle auto_tags_protection auto_tags_notifications p4_person_write_worker p4_perf_catalog_reads core_api_responsiveness api_access api_frontend_routes p2_search_api p4_search_time_browse search_text_mode p4_favorites_search'.Split(' ') | ForEach-Object { "tests/integration/test_$_.py" }
$u = 'api_frontend auto_tags auto_tags_data p2_search_contracts p2_search_fusion p2_search_rerank p2_search_sessions p2_search_tokens p2_search_upload p3_person_search_contracts p3_person_search_scope p4_place_unified_ui p4_search_intent_unified p4_search_nl_parse p4_search_nl_ui p4_search_similar_asset_ui p4_ui_search_entry p4_ui_shell p4_ui2_batch_select_unify p4_favorites_ux_b_ui packaged_startup_diagnostics photo_collections photo_smart_collections release_windows search_browse_return search_history_unify_ui search_perf_diagnostics search_person_album_link_ui search_place_nl_ui search_session_resume search_tag_filter_ui search_text_mode_ui search_ux_simplify tag_albums_ui tag_editor_ui workspace_isolation photo_window photo_view_info_ui photo_export_ui smart_collection_frontend'.Split(' ') | ForEach-Object { "tests/unit/test_$_.py" }
uv run --no-sync python -m pytest -q $i $u --basetemp=.pytest-tmp/tags-e2-repro --junitxml=test-results/tags-e2-repro.xml
```

可单独复现计时，以下命令在新 PowerShell 会话中沿用上述缓存和临时目录变量。计时样本为本地 `test-results/tag-search-before.json` 和 `tag-search-after.json`，对应 `tags-e2-before1.xml`、`tags-e2-after1.xml`，两次均退出 0。

```powershell
git archive --format=zip --output=.tmp/tag-baseline.zip 5c8b9737 src/photo_search
Expand-Archive -LiteralPath .tmp/tag-baseline.zip -DestinationPath .tmp/e2-baseline-code -Force
$env:PYTHONPATH="$PWD\.tmp\e2-baseline-code\src;$PWD\tests"
$env:TAG_SEARCH_BASELINE="1"
uv run --no-sync python -m pytest -q tests/performance/benchmark_tag_search.py --basetemp=.pytest-tmp/tags-e2-before --junitxml=test-results/tags-e2-before.xml
$env:PYTHONPATH="$PWD\src;$PWD\tests"
$env:TAG_SEARCH_BASELINE="0"
uv run --no-sync python -m pytest -q tests/performance/benchmark_tag_search.py --basetemp=.pytest-tmp/tags-e2-after --junitxml=test-results/tags-e2-after.xml
```
