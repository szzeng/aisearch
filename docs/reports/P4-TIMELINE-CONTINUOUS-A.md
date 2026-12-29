# P4-TIMELINE-CONTINUOUS-A · 公共时间轴跨页连排

IMPLEMENTED / VALIDATION PENDING。用户反馈浏览器简单测试可以，未逐项说明覆盖。

照片、回忆、合集、人物、地点和精彩事件等使用 PhotoTimeline.mount 的入口共用一个响应式网格。批次容器保留 DOM 归属，卡片可填满上一批末行，日期标题和回收占位独占整行。保留独立检查页、人物间距和窄屏两列。更新所有对应页面的资源版本。接口、排序、每页 50、活动 8 页、详情 10 页、锚点 64 页不变。

翻页时按相邻活动页决定是否合并标题。回收用首尾卡片定位、网格实际高度差计算占位，保留后继卡片列位置，容器改宽后清掉旧列约束。恢复时接合相邻页。独立 gpt-6.2-sol / low 复核发现最末页回收后追加可能缺首标题，已修复并经复看确认。

## CLI 验证

修复前向前翻页同日双标题已复现。首轮 3 项失败来自两处旧模拟环境，原先以独立页盒高代替布局，另有片段测试缺少网格测量及恢复函数。补齐模拟并保留原断言，新增列位置、占位总高、回收后续页、跨日及连排规则检查。最终 330 项通过，退出 0，无跳过。原始和最终 JUnit 在 test-results/continuous-a.xml 和 continuous-complete.xml。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
node --check src/photo_search/web/photo-timeline.js
git diff --check
uv run --no-sync python -m pytest -q tests/unit/test_api_frontend.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_p4_location_ui.py tests/unit/test_p4_memories_timeline_ui.py tests/unit/test_p4_place_cn_ui.py tests/unit/test_p4_place_unified_ui.py tests/unit/test_p4_ui2_copy_daily_ux.py tests/unit/test_p4_ui2_place_album_nav_a.py tests/unit/test_p4_ui2_scroll_load_a.py tests/unit/test_p4_ui_people_d.py tests/unit/test_p4_ui_photos.py tests/unit/test_p4_ui_shell.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_photo_date_navigation.py tests/integration/test_p4_ui_timeline_integration.py tests/unit/test_photo_events_ui.py tests/unit/test_photo_resource_lifecycle.py tests/unit/test_photo_timeline_context.py tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_window.py tests/unit/test_p4_ui_timeline_core.py tests/unit/test_photo_display_issues_ui.py tests/unit/test_photo_folder_ui.py --basetemp=.pytest-tmp/continuous-complete --junitxml=test-results/continuous-complete.xml
```

浏览器未逐项确认的场景包括第 50/51 张同组接排、跨日标题、长滚动后上翻、窗口变窄后旧占位恢复及查看器返回。CLI 模拟不证明实际布局。未使用真实图库，未做全仓、打包或容量验收。

提交前将本次改动与工作区已有界面调整分开。上面的 330 项为原工作区结果。另用 git checkout-index 导出待提交代码，在隔离副本重跑时间轴上下文、照片页、资源生命周期、人物页、深区间恢复、日期导航和时间轴集成，38 项通过，退出 0，见 test-results/continuous-index-a.xml。两次结果有重叠。
