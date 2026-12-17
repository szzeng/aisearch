# P4-SEARCH-HISTORY-UNIFY-A 执行报告

状态：IMPLEMENTED / VALIDATION PENDING。用户反馈“测试可以了”，未逐项说明浏览器覆盖；独立 DS-H 受影响面复核待完成。未由执行者访问真实图库。

## 实现

新增 `search-history.js`、`search-history-entries.js` 和公共样式。关键词历史存 localStorage，最多 20 条；不可用时为当前页面内存降级。删除、清空及渲染不发请求，未新增后端、数据库或后台任务。每次读写重新读取当前类别，输入采用纯文本。自动地点筛选等待输入法结束，并合并连续输入临时项；动态人物选择输入框移除时释放面板和监听器。

实际接入：各页面顶部全库搜索、搜索结果页（按当前范围选类别）、人物及其他当前范围照片搜索、人物相册筛选、人物选择（人物编辑弹窗及照片详情动态人脸选择器）、地点相册筛选、地点管理搜索、地点选择器、百度地图地区搜索。顶部范围按钮通过原有范围交接执行，来源页只写一次。地图沿用 `aisearch.map-region-search.v1` 及坐标格式，历史选择仍走原定位逻辑，增加单条删除。

普通键均以前缀 `aisearch.search-history.v1.` 开头，类别为 `global`、`scope`、`person-filter`、`person-picker`、`place-album`、`place-management`、`place-picker`；地图沿用旧键，不按相册或图库拆分。

## 验证

- 最终受影响组合 `pytest -q tests/unit/test_search_history_unify_ui.py tests/unit/test_baidu_map_region_search.py tests/unit/test_p4_ui_search_entry.py tests/unit/test_search_text_mode_ui.py tests/unit/test_p4_ui2_place_album_nav_a.py tests/unit/test_p4_place_unified_ui.py tests/unit/test_person_ux_simplify_ui.py tests/unit/test_search_person_album_link_ui.py tests/unit/test_p4_ui2_closeout_flow.py tests/unit/test_photo_view_info_ui.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_p4_search_similar_asset_ui.py tests/unit/test_p4_ui_shell.py tests/unit/test_p4_location_ui.py tests/unit/test_baidu_map_engine.py tests/unit/test_map_init_race.py tests/unit/test_p4_ui2_map_photo_hover.py --junitxml=test-results/search-history-final-r2.xml --basetemp=.pytest-tmp/search-history-final-r2 --tb=line`：95 passed / 5 failed，退出码 1；不是全通过。五项均在隔离原 HEAD 重现，JUnit `test-results/search-history-expanded-baseline.xml`：地图返回旧静态断言 1、首页详情返回旧 fixture/期望 3、资源版本旧静态断言 1。它们仍未解决，不能作为本任务 PASS 证据。
- 首轮 39 passed / 3 failed：地图两条测试在原 HEAD 复现，已修复缺失 AbortController 的夹具和过期源码位置/版本断言；搜索 IME 测试更新为组词期间禁止提交、组词后提交一次。复测该组 42/42；原 JUnit `search-history-initial.xml` 和 `search-history-map-baseline.xml` 保留。
- 新增四个行为测试覆盖存储上限、去重、损坏及不可用降级、类别隔离、面板选择/删除/清空/销毁、旧地图格式及定位、自动筛选与输入法；包含于最终组合。
- Node 语法检查（公共模块及受影响 JS）、Ruff（相关测试文件）和 `git diff --check` 通过。无 Python 依赖或 schema 变化，影响面可界定，未触发全仓回归；未做真实图库、规模/延迟测量。

## 待验与限制

用户自行浏览器测试并反馈可以，未逐项说明全库与范围搜索、人物/地点筛选和弹窗、动态人脸搜索、地图旧历史和联想定位、长词/滚动、删除清空、Esc/外点、窄窗口及页面滚动的覆盖情况。浏览器缩放、重启、真实百度地图与真实图库未逐项确认；模拟测试不等同实际交互或性能验收。独立 DS-H 审查待完成，必需验证和上述基线失败未关闭，任务不得标 PASS。
