# P4-AUTO-TAGS-D1 · 主题相册浏览

2027-01-01，基线 `c047f4a5`。[任务卡](../tasks/P4-AUTO-TAGS-D1.md) · [方案 §4](../plans/P4-AUTO-TAGS.md)。**内部预览已实现，CLI 定向组合 447 项通过，实际页面待验。** 不开放正式识别。没有操作真实图库、原图或模型权重，A 多库评测仍暂停。

## 浏览方式与边界

- 仅应用进程显式设置 `PHOTO_SEARCH_TAGS_PREVIEW=1` 时，在五个导航页面的「地点」后开放「主题」。启动时不改变识别开关。默认壳不加载主题页面、脚本或样式，关闭时目录与主题时间轴均返回 404，访问个人数据仍需有效会话。
- 目录展示当前图库、最近任务、增量状态、常用、我的标签和 10 类 65 个系统主题。常用取有内容的前 6 项，按数量降序，同数沿用词库顺序。分类默认最多显示 6 个非空项，可展开全部。个人标签每页 50，接口上限 100。局部查找对名称和已配置的别名做匹配，例如“沙滩”定位“海边”。没有改全局搜索。
- 展开进度才统计当前可见照片、确认向量、至少完成一个有效规则的照片、未索引、等待和失败。未命中也可以完成识别。等待含退避重试，三次失败进入待处理。没有成功时间的历史任务不虚构时间。本期进度入口只读，不能在此启用或重跑识别。
- 详情接公共时间轴、日期条、选择与收藏、查看器及其加入合集操作。系统主题可切换“仅看人工加入”。目录封面、时间轴、查看器缩略图带只使用受管缓存，资料类用图标。显式打开查看器仍按现有媒体策略读取。返回时重新查询刚浏览的主题，其他卡片保留目录快照。D2 再处理添加、排除、恢复、个人标签维护、置顶与正式开放。

## 一致性和负载

`GET /api/v1/tags` 与 `/api/v1/timeline/{assets,periods}` 的 `kind=tag` 共用有效成员条件。人工决定优先，自动项检查发布批次、向量回执、证据和照片可见性。范围绑定库、标签、定义与成员版本、人工模式、有效资产摘要。OCR 撤回或离线变更即使未改标签版本，也拒绝旧范围。日期与翻页共用同一绑定。失效后可“刷新范围”。

目录按页合并查询，流式计算数量、封面与摘要。每个打开过预览的库使用一条只读连接观察 SQLite 数据版本，在工作线程固定快照前后核验。最多保留 256 份摘要，不存整库成员列表。库关闭时释放。没有写入时跨页复用，任意持久写入或缓存淘汰后按需重算。时间轴仍会执行成员 SQL 和排序。合成 96 张跨六个月数据，首屏 60、续页 36，无重复，日期定位和月份统计复用同一摘要。该测试不证明稠密大库延迟或 SQL 工作量恒定。

## 验证与复核

- 两位 Terra / high 子代理完成部分前后端编码后遇额度限制，由主代理接手完成。独立 Sol / low 初审发现重复汇总、缺图回源和断连后写入 499 响应三个问题。已修正并复看无 CLI 范围阻断。补充离页取消、页面恢复、返回重查、进度不重复统计。
- 首次新增用例暴露默认页面仍有预览标记、测试沿用发布前成员版本，已修正。扩展首轮 355 通过、1 失败，人物页断言固定旧资源版本。同步精确版本并复跑。另修正合成源表名与模拟滚动时机。未删断言或增加跳过。
- `test-results/tags-d1-final.xml` 446 项通过，补充进度、导航、资源与控制器后 `tags-d1-focus.xml` 21 项通过。两次退出 0，按类和用例去重 447，均无跳过。覆盖身份、人工优先、OCR 撤回、跨库拒绝、离线、摘要复用、断连、前后翻页、日期、缓存、公共导航、媒体、工作空间及打包契约。Node 模拟控制器检查查找、仅人工、查看器返回、焦点和取消。Ruff、Node 语法与差异检查通过。修改了打包冒烟对新资源的要求，未生成 Windows 包。
- 内置浏览器在本会话不可用。按用户后续要求只用 CLI，隔离启动器已关闭。桌面及窄窗布局、真实点击、选择、收藏和加入合集、查看器前后项及焦点实测仍待验。没有全仓重跑、迁移、依赖变化或正式发布。C2 已记录的三项历史失败仍见[原报告](P4-AUTO-TAGS-C2.md)。

## CLI 复现

在项目根目录使用 Python 3.12.10 和现有 uv 环境。以下命令一次覆盖上述两组用例，使用独立输出名。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8='1'
$tests = Get-ChildItem tests/unit/test_auto_tags*.py,tests/integration/test_auto_tags*.py,tests/unit/test_p4_ui_*.py
$tests = $tests.FullName + @(
  'tests/unit/test_tag_albums_ui.py','tests/unit/test_p4_perf_timeline.py','tests/unit/test_photo_timeline_context.py',
  'tests/unit/test_p4_memories_timeline_ui.py','tests/unit/test_p4_favorites_ux_b_ui.py','tests/unit/test_packaged_startup_diagnostics.py',
  'tests/unit/test_workspace_startup.py','tests/unit/test_release_windows.py','tests/unit/test_media_cache.py',
  'tests/integration/test_workspace_launcher.py','tests/integration/test_p4_ui_timeline_integration.py',
  'tests/integration/test_p4_photo_collections.py','tests/integration/test_p4_favorites_ux_b.py',
  'tests/integration/test_catalog_media.py','tests/integration/test_p4_video_media.py','tests/integration/test_api_files.py',
  'tests/integration/test_core_api_responsiveness.py','tests/integration/test_effective_time_api.py',
  'tests/integration/test_p4_perf_catalog_reads.py'
)
uv run --no-sync python -m pytest -q @tests --basetemp=.pytest-tmp/tags-d1-recheck --junitxml=test-results/tags-d1-recheck.xml
```
