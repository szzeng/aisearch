# P4-SEARCH-BROWSE-RETURN-C · 搜索返回相册

2026-12-29，基线 ab1f852，已实施，浏览器待验。[任务卡](../tasks/P4-SEARCH-BROWSE-RETURN-C.md)

## 改动与边界

普通相册时间轴进入空查询、文字全库搜索或来源搜索前，把已生效筛选、可见照片和屏幕偏移、临时选择写入原历史条目。保留其他历史字段，不占用详情返回存储。仅同一地址（含工作区代次）的历史返回读取一次，刷新和新入口不重放。浏览器恢复缓存页时重新验证。

通过现有 target_asset_id 直接定位，保留双向分页。选择仅在选中时、离开时与返回时目录版本一致，读取范围一致且目标仍有效时恢复。最多 500 项，不逐张查询，不触发收藏或导出。首次定位失败允许原参数重试，新范围或新的选择操作取消待恢复选择。随机、文件夹、收藏、上下文、回忆和无法浏览列表不接入本次历史恢复。

## 证据

- 合成 DOM 与真实前端控制器验证跨页选择 50 张、定位目标、相对偏移、版本失效、重试、草稿隔离、上限和新操作优先。示例深页返回请求一页照片，另有常规日期摘要等请求。未测真实浏览器布局或延迟。
- 初次组合 102 项中 1 项失败。另查出相同旧首页版本前缀断言，两项均在基线复现。首次基线副本漏带视觉规范，补齐后复核。更新真实版本前缀及五个脚本的缓存标识检查后，组合 109 项通过。
- 扩大回归 167 项中 7 项失败，均在 ab1f852 的独立副本复现。补齐四项分页测试的模拟上下文，使用实际读取版本和导航函数，原断言保留。最终 **164 通过、3 失败、0 错误、0 跳过**，退出 1。test_photo_window.py 中智能合集排除窗口断言和地图的 requestClusterWindow、requestClusterPage 两项仍失败，均在此次返回路径之外，未改这些测试或产品行为。
- 独立 gpt-6.2-sol / low 复核发现首次请求失败重试与空查询导航时序问题，修正后复看无阻断。增量复核确认分页断言未削弱。前端定向验证，未跑完整回归、30 万、真实库或打包。
- 浏览器由用户验收。建议选择当前 50 张后跳到其他月份，分别空查询、带文字和限定图库进入搜索再后退，检查选中数、筛选、原位置与上下翻页。图库变动后确认旧选择未恢复。

## 复跑

Python 3.12.10，Node 24。原始 JUnit 与日志保留在 test-results/search-browse-return-c。

~~~powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:PYTHONPATH="$PWD\src;$PWD"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$env:HF_HUB_OFFLINE="1"
$env:HF_HOME="$PWD\.tmp\audit1229\hf"
$files = @(
  'tests/unit/test_p4_ui_search_entry.py'
  'tests/unit/test_p4_ui_photos.py'
  'tests/unit/test_p4_ui_shell.py'
  'tests/unit/test_p4_favorites_ux_b_ui.py'
  'tests/unit/test_photo_view_info_ui.py'
  'tests/unit/test_photo_timeline_context.py'
  'tests/unit/test_photo_folder_ui.py'
  'tests/unit/test_photo_export_ui.py'
  'tests/unit/test_photo_date_navigation.py'
  'tests/unit/test_p4_memories_timeline_ui.py'
  'tests/unit/test_p4_ui_timeline_core.py'
  'tests/unit/test_workspace_isolation.py'
  'tests/unit/test_search_session_resume.py'
  'tests/unit/test_search_history_unify_ui.py'
  'tests/unit/test_search_text_mode_ui.py'
  'tests/unit/test_p4_ui2_copy_daily_ux.py'
  'tests/unit/test_search_browse_return.py'
  'tests/unit/test_photo_resource_lifecycle.py'
  'tests/unit/test_photo_window.py'
  'tests/unit/test_photo_events_ui.py::test_viewer_return_recheck_rejects_old_pending_session'
  'tests/unit/test_p4_ui2_scroll_load_a.py'
  'tests/integration/test_p4_ui_timeline_integration.py'
  'tests/unit/test_api_frontend.py::test_frontend_reaches_data_only_through_the_protected_api'
  'tests/unit/test_api_frontend.py::test_frontend_never_puts_a_credential_in_a_url_or_in_storage'
  'tests/unit/test_api_frontend.py::test_home_loads_rootless_summaries_and_source_scoped_browse'
)
uv run --no-sync python -m pytest -q @files --junitxml=test-results/search-browse-return-c/rerun.xml --basetemp=.pytest-tmp/search-browse-return-c-rerun --tb=short
~~~
