# 个人相册优化第三批 · 桌面布局

2026-12-29 · IMPLEMENTED / VALIDATION PENDING · [任务卡](../tasks/P4-UI-EXPERIENCE-D.md) · [原方案](P4-UI-EXPERIENCE-A.md)

## 使用变化

- 浏览模式、来源、媒体与高级筛选保持原顺序。长来源名限制在 15–28rem，指向或聚焦时更新完整名称提示。高级筛选展开后独占一行，按标签与控件成组换行。选择模式下全选、反选、收藏和导出另起一行，未增加操作层级。
- 年月控件按选择显示“查看全部年份”“只看该年”“只看所选年月”。旁边的“跳到该年”或“跳到所选年月”沿用原定位操作。时间依据和分组补充无障碍名称，分类及摘要保留。控件变化和恢复时只同步两处按钮文字，不增加查询。
- 桌面日期条沿用既有页头高度变量，挂载期间预留 6.5rem，容纳滑轨、年份刻度与间隔。暂停、加载和查看器返回时临时隐藏仍占位，卸载释放。无可选日期但组件仍挂载时同样保留这段空白。无新增滚动测量、逐卡计算、监听滚动或轮询。未改日期映射、拖动、分页、选择及保存逻辑。
- 桌面规则从 90rem 生效，兼顾系统缩放。验收自 1920×1080 起。沿用自动填列、10rem 最小卡宽、0.85rem 间隔、现有字号和主题。以 16px 根字号、13rem 侧栏、1rem 列间隔、2rem 页边、6.5rem 日期区推算，1920 / 2560 / 3840 可用宽度约 1560 / 2200 / 3480px，再扣滚动条和实际容器间距。列数随宽度变化，未锁定示意稿列数。

## CLI 证据

- 4839448 加前两批工作区。baseD 274 项，273 通过、1 失败，退出 1。人物页旧测试锁定了过期的时间轴脚本及样式地址，改为精确核对当前版本。quickD 36 项通过。补充工具分组、焦点顺序的标记检查和日期条占位检查。年月探针先验证单选年份、再选择月份，确认未额外请求照片页，并核对实际过滤、跳转和恢复参数。
- finalD **276 通过，0 失败、0 错误、0 跳过，退出 0**。JUnit 与日志在 test-results/ui-desktop/。只对本批受影响入口及恢复路径定向验证，未跑全量，第二批两项已知旧地图测试不在本批范围。
- CLI 核对首页 div 配对、ID 唯一、15 处资源引用。14 个工作区 JS 的 Node 语法检查与变更测试 Ruff 通过。独立 gpt-6.2-sol / low 复核并复看，已保留桌面断点以下的原字段排列，修正测试文件混合换行，git diff --check 通过。
- 无接口、依赖、发布入口或数据库变化。定向执行不证明真实图库延迟或视觉效果。

## 复现

在仓库根目录使用 Python 3.12.10 和项目现有环境。

~~~powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$env:HF_HUB_OFFLINE="1"
$env:HF_HOME="$PWD\.tmp\ux1229\hf"
New-Item -ItemType Directory -Force test-results/ui-desktop | Out-Null
$cases = @(
    "tests/unit/test_p4_ui_shell.py"
    "tests/unit/test_p4_ui_photos.py"
    "tests/unit/test_photo_folder_ui.py"
    "tests/unit/test_photo_timeline_context.py"
    "tests/unit/test_photo_date_navigation.py"
    "tests/unit/test_p4_ui_timeline_core.py"
    "tests/unit/test_p4_ui_people_d.py"
    "tests/unit/test_p4_ui2_place_album_nav_a.py"
    "tests/unit/test_p4_place_unified_ui.py"
    "tests/unit/test_p4_memories_timeline_ui.py"
    "tests/unit/test_photo_events_ui.py"
    "tests/unit/test_p4_favorites_ux_b_ui.py"
    "tests/unit/test_photo_export_ui.py"
    "tests/unit/test_search_browse_return.py"
    "tests/unit/test_search_text_mode_ui.py"
    "tests/unit/test_smart_collection_frontend.py"
    "tests/unit/test_p4_browse_consistency_ui.py"
    "tests/unit/test_p4_ui2_batch_select_unify.py"
    "tests/unit/test_p4_ui2_copy_daily_ux.py"
    "tests/unit/test_p4_ui2_scroll_load_a.py"
    "tests/unit/test_photo_resource_lifecycle.py"
    "tests/unit/test_api_frontend.py"
    "tests/integration/test_p4_ui_timeline_integration.py"
    "tests/unit/test_photo_window.py::test_window_position_seek_preserves_pages_and_restores_metadata"
    "tests/unit/test_photo_window.py::test_person_search_time_window_uses_frozen_session"
    "tests/unit/test_photo_window.py::test_smart_exclusions_use_bounded_window_and_bound_revision"
    "tests/unit/test_photo_window.py::test_search_time_window_preserves_scope_and_releases_on_exit"
    "tests/unit/test_photo_window.py::test_timeline_deep_placeholder_uses_nearer_boundary"
    "tests/unit/test_photo_window.py::test_timeline_continues_deep_recovery_only_while_making_progress"
    "tests/unit/test_photo_window.py::test_timeline_progressive_batches_restore_deep_interval"
    "tests/unit/test_photo_window.py::test_timeline_user_input_cancels_inflight_recovery_without_stale_failure"
    "tests/unit/test_photo_window.py::test_timeline_automatic_paging_waits_for_recovery_and_rechecks_scope"
    "tests/unit/test_photo_window.py::test_timeline_input_without_scroll_keeps_auto_paging_enabled"
    "tests/unit/test_photo_window.py::test_timeline_scroll_retries_previously_visible_sentinel"
)
uv run --no-sync python -m pytest -q --tb=short --disable-warnings @cases --basetemp=.pytest-tmp/ui-desktop-recheck --junitxml=test-results/ui-desktop/recheck.xml
uv run --no-sync ruff check (git diff --name-only -- tests | Where-Object { $_ -like '*.py' })
git diff --name-only -- src tests | Where-Object { $_ -like '*.js' } | ForEach-Object { node --check $_; if ($LASTEXITCODE) { throw $_ } }
git diff --check
~~~

## 用户桌面验收

按用户要求未打开浏览器，未访问真实图库。以下均待实看。

1. 1920×1080 下选长来源、展开筛选、跨页反选，确认导出、恢复导出和计数可读，键盘焦点按阅读顺序移动。
2. 分别只选年份、再选月份，比较筛选与跳转，拖动日期条到首尾，打开查看器再返回。核对位置、勾选、日期计数、焦点和页头遮挡。
3. 对照 2560×1440、3840×2160 下实际可用宽度、列数和明暗主题。抽查回忆、事件、收藏、人物、地点、时间搜索与智能合集已有的日期条，确认末列按钮可点击。
