# P4-PHOTO-VIEWER-NAV-A 实施报告

2026-12-03，基线 `d4e59213`。状态：IMPLEMENTED / VALIDATION PENDING。未访问真实照片库，未更改数据库 schema、建库或地图引擎。

公共查看器增加舞台滚轮切图、节流、缩略图选择、高亮及显示开关；Ctrl 滚轮保持缩放，缩略图列表最多渲染 31 个节点。复用现有缩略图与预览接口。普通无列表上下文的深链仍保持单张预览。

接入首页时间轴、普通列表、收藏、随机批次、搜索、人物照片/合集、地点时间轴、地图列表、回忆精选、普通及智能合集列表。列表通过现有游标或当前已加载范围读取，智能合集的显式查看器续页复用 scope/版本和原分页保护；人物写入中阻止切换。时间轴查看器绑定打开时的 scope、generation 和 revision，单次只有一个续页请求，轻量记录保留有界窗口（裁剪后最多 151 项），关闭时终止请求和释放引用。首页/地点/人物/普通合集时间轴在有效范围内尝试恢复最后浏览位置；普通首页列表和搜索尝试恢复最后照片焦点。

后端新增 `before_cursor`，与 `cursor`、`anchor`、seek 互斥，反向 keyset 查询恢复原显示顺序并使用现有 fingerprint 和严格 revision。175 条隔离合成资产按 capture/library 两种基准与完整正向参考逐页比较；相同时间、未知和待就绪、无重复及游标冲突、revision 失效已有定向覆盖。

验证：

- `tests/unit/test_photo_view_info_ui.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_p4_ui_timeline_core.py tests/unit/test_p4_perf_timeline.py tests/unit/test_p4_ui_photos.py tests/integration/test_p4_ui_timeline_integration.py tests/unit/test_p4_ui_people_d.py tests/unit/test_p4_ui2_copy_daily_ux.py tests/unit/test_p4_ui2_place_album_nav_a.py tests/unit/test_p4_place_map_review_ui.py tests/unit/test_search_person_album_link_ui.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_smart_collection_frontend.py tests/unit/test_photo_collections.py tests/unit/test_p4_photo_memories.py`：`pytest -q`，144 passed / 0 skipped，退出 0，JUnit `test-results/viewer-nav-ui-final.xml`。Node 行为探针覆盖轴节点上限、选择、滚轮节流、Ctrl 缩放、释放、时间轴范围变化及智能合集查看器显式续页；这些不能代替所有并发和真实界面验收。
- 早期 `viewer-nav-ui-1.xml` 的两项静态断言失败来自资源版本及函数签名变化，已同步版本并保留原函数签名；`viewer-nav-ui-2.xml` 的两项旧资源版本断言已同步当前版本。`viewer-nav-timeline-js-1.xml` 中新模拟 DOM 缺少 `removeEventListener`，补齐后 `viewer-nav-timeline-js-2.xml` 通过。原失败未删除。
- 查询计划（隔离合成库，原文 `test-results/viewer-nav-query-plans.json`）显示拍摄时间反向使用 `idx_asset_metadata_capture`，入库时间使用 `idx_assets_created_id`；跨状态桶时会顺序扫描入库索引中的候选，稀疏 scope 和规模时延未量化。未新增索引。
- 隔离内置浏览器：正常单次会话认证后，首页时间轴 2355→2354 跨首屏并返回、滚轮向下、缩略图选择及关闭定位；普通列表选择后返回最后照片焦点；搜索与地图离线底图列表的缩略图切换和返回；390×844 窄屏观察，信息栏可滚动。修正了缩略图轴多余纵向滚动条并复看。地图底图不可用，因此未证实真实引擎中心、缩放与 bbox；未验证反向请求跨已回收页的真实浏览器路径、人物写入流程或所有入口。截图没有导出。
- 相关 JS `node --check`、Ruff、`git diff --check` 通过。未执行全仓回归、真实图库、30 万规模、Heap/解码资源或正式发行验证。

仍需：对完整受影响面做 DS-H 独立工程复核及必要修复复看；补齐浏览器反向跨已回收页、人物安全写入与地图真实视野等必要验收，核实其他入口的范围/恢复和失效竞态；对未覆盖范围补测试。按任务卡，这些未完成前不得标 PASS。

## 独立受影响面复核（2026-12-03）

用户明确接受 Sol High 替代 DS-H。已由独立审查者检查当前受影响面；审查者继承当前会话模型，无法独立确认模型身份，不冒称已验证 Sol High。结论：**FAIL / 修复与复看待完成**。

- P1：人物普通列表错误传入时间轴记录，而时间轴卡片未传 anchor；两处传参已修正，新增真实卡片点击模拟 `test_person_preview_navigation[shared_write_context]` 1/1、退出 0（`test-results/viewer-review-person-1.xml`），独立复看尚未进行。
- P1：共享照片信息的人脸写入状态未阻止查看器切图，写入中可能销毁原面板；待修复并测延迟、失败及待确认。
- P1/P2：浏览器 Back/Forward 重开时间轴查看器后复用已释放的导航适配器；详情往返也需验证。
- P1/P2：收藏或普通合集续页版本失效时，错误仅显示在背景，旧查看器仍可选择旧成员；需将失效传播到查看器并保留可重试的暂时错误。
- P2：普通/智能合集导航更新多次枚举和复制全部已加载卡片；列表持续追加，工作量随列表增长，需有界实现及多页证据。
- P2：时间轴关闭时即使最后卡片仍在也 reset 重建列表，影响滚动上下文；应先定位现存卡片。

以上问题除第一项候选修正外均未修复。应在同一卡完成修复及定向测试，并由独立审查者复看；反向跨回收页、人物写入期间、真实地图视野等浏览器验收仍待完成。

**人物入口修复复看：PASS（接线范围）**。独立审查者确认两条实际点击路径分别传入正确上下文，新定向 JUnit 1/1；该项关闭。测试使用模拟的 `viewerNavigation`，人物真实反向跨页及写入保护仍未验，不影响其余五项未解决 finding。

## 2026-12-03 修复与复看续记

按个人项目范围进行定向验证。修复共享人脸写入及结果不明时的切图/关闭屏障、旧人脸读取与迟到续页隔离、确认写入后等待人物相册刷新并在失败时提供重试；修复时间轴查看器历史重开及锚点恢复、收藏/合集 stale 提示和旧导航停用；合集缩略图窗口改为相邻 DOM 有界读取。人物时间轴 scope 版本变化后等待 `setScope`，普通人物列表重开时校验原列表身份。

最终受影响组合 `test_photo_view_info_ui.py test_person_preview_navigation_ui.py test_p4_ui_photos.py test_p4_perf_timeline.py test_p4_ui_timeline_core.py test_p4_ui_timeline_integration.py test_p4_favorites_ux_b_ui.py test_smart_collection_frontend.py test_photo_collections.py test_p4_place_map_review_ui.py`：102 passed、0 failed、0 skipped，退出 0，JUnit `test-results/viewer-review-continue-final.xml`；命令按各文件所在 `tests/unit` 或 `tests/integration` 运行，使用独立 `--basetemp=.pytest-tmp/viewer-review-continue-final`。人物 scope 延迟/失败/重试及普通列表重开使用模拟对象，不能当作真实浏览器验证。JS 语法、Ruff 与 diff-check 通过。

原独立审查者复看最新两处人物接线，代码未发现新的确定性缺陷，独立定向 36/36（`test-results/viewer-independent-person-recheck.xml`）；先前修复复看有继续发现并修复的问题，不将它写成最终全受影响面审查 PASS。最后新增的两条模拟测试在最终 102 项组合中通过；这些最后增量尚未由审查者复看。此前隔离浏览器确认首页现存卡片焦点、时间轴/搜索/地图离线列表和窄屏；人物真实 Forward 和焦点、反向跨已回收页面、真实地图视野仍 PENDING。未做全仓或大图库压力测试；未访问真实图库。任务状态保持 **VALIDATION PENDING**。

最后增量独立复看：未发现新的确定性产品缺陷；人物定向 19/19（`test-results/viewer-review-person-final.xml`，与最终组合重叠）。`shared_write_scope` 的 retry 使用手动重置 key 的 stub，真实失败后走 `timeline.refresh` 的恢复链未证明；`shared_write_reopen` 直接调用回调并模拟 handle，不代表真实浏览器 Forward 或焦点通过。整体仍保持 VALIDATION PENDING。

## 2026-12-03 CLI 定向补验

用户同意个人项目以 CLI 定向测试及独立复核为主要证据，未实际观察的浏览器/地图行为作为限制。合成人物合集 scope 版本变化后，测试按真实控制流保留新 key：首次 setScope 延迟并失败、随后走 refresh 重试；时间轴模拟导航前后各 55 张，跨已保留页边界再返回，检查实际 before_cursor 请求和顺序；地图合成聚合探针覆盖成员版本、续页与迟到响应，悬停探针检查打开相片后模拟地图中心和缩放不变。

定向命令：`.venv/Scripts/python.exe -m pytest -q tests/unit/test_person_preview_navigation_ui.py tests/unit/test_p4_ui_photos.py tests/unit/test_p4_map_cluster_preview.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_photo_view_info_ui.py tests/unit/test_p4_perf_timeline.py --junitxml=test-results/viewer-cli-validation-r2.xml --basetemp=.pytest-tmp/viewer-cli-validation-r2`；60 passed、0 skipped、退出 0。首次同组合 `viewer-cli-validation-final.xml` 为 56 passed、1 failed、3 errors、退出 1：地图旧 probe 缺 `clearInterval`，资源版本静态断言为旧版；补充计时器 stub 并对齐现有版本后完整复跑，不删除覆盖。Ruff、diff-check 通过。

这些测试是 Node/隔离合成数据，不是原生浏览器、真实地图 SDK 或真实图库验证。人物真实 Forward/焦点、真实地图中心/缩放/bbox、已回收后真实滚动位置及长期内存仍未验证。当前为 CLI 范围内验证，独立复核待返回，不宣称完整浏览器验收。

本轮四个测试文件独立只读复核：未发现删除或削弱原断言，补充浏览器计时器 stub 及资源版本期望与当前代码一致；审查者核对最终 XML 为 60 项、0 failures/errors/skips。进程退出 0 由本次 pytest 命令记录；Node 模拟、固定数据与真实浏览器/SDK 的边界不变。

## 2026-12-04 时间轴查看器提前续页

查看器距已缓存列表任一边缘 10 张时预读相邻一页；请求中允许切换已缓存项目，边界未到达时不积压请求。同一查看器最多一个续页请求，沿用每页 50 项、轻量记录裁剪及缩略图窗口，不预读大图。关闭与范围失效沿用原保护。本次不改变后端或地图。

定向：`.venv/Scripts/python.exe -m pytest -q tests/unit/test_p4_ui_photos.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_photo_view_info_ui.py tests/unit/test_p4_ui_people_d.py tests/unit/test_p4_ui2_copy_daily_ux.py tests/integration/test_p4_ui_timeline_integration.py --junitxml=test-results/viewer-prefetch-r2.xml --basetemp=.pytest-tmp/viewer-prefetch-r2`：48 passed、0 skipped、退出 0；Node 检查提前请求、请求中切换和不重复发请求。首轮 `viewer-prefetch-final.xml` 46 passed / 2 failed、退出 1，两个断言引用其他已提交改动前的资源版本，已按现有 HTML 更新并重跑。Node syntax、Ruff、diff-check 通过。

隔离服务启动成功，但当前聊天内置浏览器不可用，无法观察实际页面体验；视觉/交互验收 PENDING。没有测真实图库、网速或大图库性能。
