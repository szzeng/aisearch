# P4-AUTO-TAGS-D2 · 人工修正与个人标签

2027-01-01，基线 `68de590b`。[任务卡](../tasks/P4-AUTO-TAGS-D2.md) · [设计 §4](../plans/P4-AUTO-TAGS.md#experience)

## 使用方式

- 「地点」旁的「主题」默认可用。打开照片信息可看自动识别、人工加入、已排除和个人标签，点击名称进入主题。行内可移出主题、恢复自动或移除个人标签。“编辑标签”可另选主题，也可先新建个人标签再明确加入。移出不会修改磁盘照片。
- 公共选择工具栏按明确勾选的资产操作，一次一个标签，1～100 项。保留跨页选择，超限不截断。图库、照片或版本发生冲突时整批拒绝，重试沿用原请求标识。
- 「主题 → 管理标签」支持搜索、置顶与取消置顶。个人标签可重命名、停用和恢复，停用保留原标识与关联并取消置顶。按库最多置顶 6 项，包括空标签。当前智能合集还没有标签条件，管理页显示说明，不提供硬删除。
- 设置 `PHOTO_SEARCH_TAGS_PREVIEW=0` 并重启，可关闭主题入口、主题时间轴及编辑读写，不删除已有人工数据。自动识别仍默认关闭。未校准生产阈值，未启动全库任务，E1 搜索、E2 智能合集条件未实施。

## 数据与性能

`GET /api/v1/tags/options` 按名称、别名与启停状态查询，不做照片汇总。`GET /api/v1/tags/assets/{asset_id}` 按需读取当前照片，以人工决定优先，机器结果沿用当前批次、证据与可见性检查。两者默认每页 50，最多 100，按标签 ID 续页。目录首页只额外合并至多 6 个置顶项，不为普通照片卡片发标签请求。测试覆盖 51 个个人标签的分页和页外置顶，不能据此承诺真实大库延迟。

`POST /api/v1/tags/{create,update,decide}` 通过鉴权、工作区校验、CSRF 和前台写入队列。复用 B 的库标识、成员版本、请求回执和事务，停用与取消置顶同事务。置顶顺序保存到当前库的 `metadata.tag_pinned_ids`，随库备份恢复。沿用 Schema 57，无迁移、依赖、模型或向量变更。

## 验证与复核

两位 Terra / high 子代理负责后端及编辑器初版，主代理整合公共选择、主题返回、详情交互及回归。Sol / low 独立复核了跨库写入、人工状态与恢复、共享查看器、导航和打包契约。

- 修复连续排除后返回首屏。保存查看器和已渲染时间轴中的邻项，重读新范围并保留日期分组，优先原项和剩余邻项，最多尝试两次定位。详情直达再返回时保留工作区参数。
- 修复延迟回执可能清空新选择。详情保存期间和嵌套编辑器打开时，沿用查看器关闭、跳转守卫。过期回执只令目录下次重读。用延迟 POST、重复点击、旧选择和连续排除的 Node 用例检查。
- 打包冒烟按进程开关独立检查导航、资源注入及候选接口的 200 / 404，避免壳层缺少脚本时漏检。未生成或启动 Windows 包。
- 最初环境临时目录和导入问题已改用项目内 uv 环境重跑。故障注入首次留下永久测试触发器，严格结构校验正确拒绝重开。改用连接级临时触发器，复验回执失败整批回滚、强制重算、重开、逐项恢复自动和人工排除仍生效。新增查看器探针的局部变量重名已隔离并重新运行。

最终 CLI 组合验证去重 **707 项通过**。`test-results/tags-d2-verified.xml` 为 58 个文件、707 项，导航守卫与交互探针定稿后 `test-results/tags-d2-ui.xml` 复跑其中 37 个文件、458 项。两次均退出 0，无失败、错误或跳过。Ruff、8 个 JS 文件语法及差异检查通过。独立 Sol / low 修复后复看并运行目录、编辑器、公共选择和查看器四个 Node 探针，未发现剩余阻断。

## 复现

在仓库根目录运行以下 PowerShell 命令。测试只用合成数据，原始结果留在忽略目录。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
New-Item -ItemType Directory -Force -Path .tmp,test-results | Out-Null
$integration = @(
  'api_access', 'api_files', 'api_frontend_routes', 'auto_tags_browse',
  'auto_tags_edit', 'auto_tags_evidence', 'auto_tags_incremental', 'auto_tags_incremental_guard',
  'auto_tags_lifecycle', 'auto_tags_notifications', 'auto_tags_protection', 'auto_tags_recovery',
  'auto_tags_runs', 'auto_tags_vectors', 'catalog_media', 'core_api_responsiveness',
  'effective_time_api', 'p4_favorites_core', 'p4_favorites_ux_b', 'p4_foreground_catalog_write_lane',
  'p4_perf_catalog_reads', 'p4_person_write_worker', 'p4_photo_collections', 'p4_ui_timeline_integration',
  'p4_video_media', 'workspace_launcher'
) | ForEach-Object { "tests/integration/test_$_.py" }
$unit = @(
  'api_frontend', 'auto_tags', 'auto_tags_data', 'auto_tags_scoring',
  'context_viewer_time', 'media_cache', 'p4_favorites_ux_b_ui', 'p4_memories_timeline_ui',
  'p4_perf_timeline', 'p4_search_similar_asset_ui', 'p4_ui2_batch_select_unify', 'p4_ui2_place_album_nav_a',
  'p4_ui_flat_icon_theme', 'p4_ui_people_d', 'p4_ui_photos', 'p4_ui_search_entry',
  'p4_ui_shell', 'p4_ui_timeline_core', 'packaged_startup_diagnostics', 'person_cover_ui',
  'person_preview_navigation_ui', 'person_source_detail_ui', 'photo_export_ui', 'photo_timeline_context',
  'photo_view_info_ui', 'photo_window', 'release_windows', 'search_text_mode_ui',
  'tag_albums_ui', 'tag_editor_ui', 'workspace_isolation', 'workspace_startup'
) | ForEach-Object { "tests/unit/test_$_.py" }
$tests = $integration + $unit
uv run --no-sync python -m pytest -q @tests --basetemp=.pytest-tmp/tags-d2-recheck --junitxml=test-results/tags-d2-recheck.xml
```

用户指定 CLI。真实应用桌面与窄窗、点击、焦点、键盘和浏览器后退仍待观察。未接触用户图库、原图或模型。未做大库性能、全仓或发布验收。C2 的三项历史失败仍见[基线对照](P4-AUTO-TAGS-C2.md)。
