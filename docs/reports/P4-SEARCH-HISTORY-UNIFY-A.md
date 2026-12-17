# P4-SEARCH-HISTORY-UNIFY-A 执行报告

状态：IMPLEMENTED / VALIDATION PENDING。用户反馈“测试可以了”，未逐项说明浏览器覆盖；用户指定的独立 Sol low 受影响面轻量复核已完成；用户反馈本轮浏览器测试可以，未逐项说明覆盖。未由执行者访问真实图库。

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

用户自行浏览器测试并反馈可以，未逐项说明全库与范围搜索、人物/地点筛选和弹窗、动态人脸搜索、地图旧历史和联想定位、长词/滚动、删除清空、Esc/外点、窄窗口及页面滚动的覆盖情况。浏览器缩放、重启、真实百度地图与真实图库未逐项确认；模拟测试不等同实际交互或性能验收。原五项失败已按下方跟进关闭；用户指定 Sol low 轻量复核替代此前 DS-H 要求。额外基线失败及本轮改动浏览器验收仍按下方记录，不将整卡标 PASS。


## 2026-12-17 基线修复及独立轻量复核

用户要求修复上列五项并指定独立 Sol 轻量受影响面复核。地图返回测试改为核验当前等价的引擎匹配、拒绝和偏好回退；公共资源测试检查带版本的资源；首页详情返回夹具按当前时间轴和日期范围协议核对来源、日期、时间轴锚点及滚动偏移，不再依赖已移除的普通排序控件。修复实际日期缺陷：来源列表晚于详情返回时以日期控件格式回显左闭右开区间，并保留用户正在编辑的草稿；非法日期不会使来源请求误报失败。

独立 GPT-6.2 Sol low 检查前一搜索历史提交、修复 diff 和调用链，指出并跟进关闭：地点自动筛选满 20 条时连续输入或失焦挤掉旧词；其他标签页修改后旧面板选择复活删除词；切换范围后旧面板操作错误类别；地图同名记录缺少地址区分；收藏范围交接历史类别错误；非法日期引发来源读取假失败。新增针对性探针；收藏历史标记随现有表单快照恢复，普通收藏筛选不改变全库类别。最终独立复看无确定阻塞；旧面板单删/选择及快照恢复为代码复核，真实键盘导航、浏览器前进后退及本轮视觉未复验。

- 原 17 文件定向组合：`test-results/search-history-repair-last.xml`，101 passed，0 failed，退出码 0（原组合 100 项加 1 项收藏分类测试）。原始失败 `search-history-repair-before.xml`、修复中 `search-history-repair-r1.xml` 和 `search-history-review-fix-r5.xml` 均保留，失败已针对修复后重跑关闭。
- 扩大检查 `test-results/search-history-repair-extra.xml`：113 passed / 11 failed；全部 11 项在隔离原 HEAD 的 `search-history-repair-extra-baseline.xml` 重现，涉及既有无关静态文案/布局断言。隔离基线另有 2 项因未复制 fixture 而失败，不计入上述 11 项对照。`search-history-repair-snapshot.xml`：77 passed / 1 failed；该缩略图时间旧测试在隔离 HEAD 的 `search-history-repair-photo-baseline.xml` 重现。均不冒称通过，也未扩展修复无关问题。
- Ruff（受影响测试）、Node 语法及 `git diff --check` 通过；未运行全仓回归，未测真实图库或新性能结论。没有 schema、依赖或后端变更。

用户反馈本轮浏览器测试可以，未逐项说明日期回显、地图地址和历史边界的具体覆盖。独立轻量复核不能代表 DS-H 全面审查或补足浏览器证据。
