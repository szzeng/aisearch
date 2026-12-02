# P4-FRONTEND-RESOURCE-LIFECYCLE-A 执行报告

状态：IMPLEMENTED / VALIDATION PENDING（2026-12-02），基线 `4666720`。用户计划要求四张卡按顺序分别完成；当前只开展第一张。

人物待整理快照改为选中时保存，单选、Shift 连选和跨页候选组选择均保留操作所需快照；取消选择及选择集清空时清理。候选组采集分页返回的人脸数据，确保未展开的成员也保留 revision。此次代码仍需完整验证及独立审查。

照片 URL 改由 DOM 所有者登记，MutationObserver 在移除子树后释放，重置失效进行中的请求；详情与列表分开管理，错误路径释放 URL。迟到图片数据在创建 URL 前检查所有者和重置版本。人物长列表 DOM 是否明显增长尚未在真实浏览器测量，未引入虚拟化。

验证：`node --check src/photo_search/web/persons-albums.js` 退出 0。定向 `pytest -q 'tests/unit/test_person_ux_simplify_ui.py::test_person_organization_workflows[collection_choices]' tests/unit/test_p4_ui2_batch_select_unify.py::test_inbox_faces_have_independent_management_and_cross_group_shift --junitxml=test-results/resource-lifecycle-person-r3.xml --basetemp=.pytest-tmp/resource-lifecycle-person-r3`：2 passed，退出 0。扩大组合 `test_p4_ui2_batch_select_unify.py test_person_ux_simplify_ui.py test_person_loaded_pages_ui.py`：17 passed、2 failed，退出 1，JUnit `test-results/resource-lifecycle-person-r1.xml`；地点文案断言与未修改的 `places.js` 不一致，`ignored_refresh` 在隔离目录使用 `HEAD` 人物代码同样失败。一次定向命令因测试节点名称错误退出 4，未执行测试（`resource-lifecycle-person-r2.xml`）。

补充验证：资源 store 创建、重复释放、节点移除、移动、列表重置与查看器隔离，以及 app/search 的迟到响应有 Node 行为测试；人物 Shift、取消、清空和未展开组成员快照有测试。最终组合 `python -m pytest -q tests/unit/test_resource_lifecycle_ui.py tests/unit/test_p4_ui2_scroll_load_a.py tests/unit/test_person_loaded_pages_ui.py tests/unit/test_photo_view_info_ui.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_person_ux_simplify_ui.py tests/unit/test_p4_ui2_batch_select_unify.py --junitxml=test-results/resource-lifecycle-affected-r10.xml --basetemp=.pytest-tmp/resource-lifecycle-affected-r10 --tb=no`：35 passed、2 failed、退出 1。`ignored_refresh` 在原 HEAD 人物代码下同样失败；地点选择断言期待旧文案，相关 `places.js` 未改。详情返回两例的基线失败定位为夹具缺少 `document.getElementById`，补齐后文件 8/8 通过（`resource-lifecycle-view-r9.xml`）。资源缓存版本断言同步更新。Ruff、四个 JS 语法检查及 diff-check 通过。

隔离内置浏览器：列表、查看器、详情及返回可见；合成 2520 张照片连续滚动至末尾时 498 张卡片、5915 个页面 DOM；约 1250 张时 500 张卡片、5914 个 DOM。自动预取使精确 10/25/50 页快照未取得；Heap 接口不可用，DOM 不能证明解码内存释放。人物空态可见；随后补建 90 条合成人脸，但本会话内置浏览器返回不可用，未实测多页选择。搜索、收藏交互、窄屏及准确页数仍待验。仅使用项目内隔离数据，未访问真实图库。

当时必需浏览器检查、完整独立审查和上述失败的影响核对仍待完成，不能 PASS。未做 30 万测试，未提交或推送。

2026-12-02 跟进：两项基线失败已定位并修正测试：地点选择文案同步当前“张照片”；忽略页断言只检查进入忽略页之后新增的请求，保留禁止该动作请求 capabilities 的断言，避免将启动阶段已有请求误归因。原受影响组合完整重跑 37/37、退出 0（`test-results/resource-lifecycle-affected-r11.xml`）；浏览器和独立审查仍 PENDING。用户已授权连续实施后集中验收，后续卡不再等待本卡先验收。

2026-12-02 浏览器补验：使用项目内 90 条合成人脸，待整理从 30 加载至 60 条后保留已选 5 条；Shift 跨页选至第 35 条显示已选 35，清空后加载至 90 条仍显示 0。60/90 条时页面 DOM 分别为 1057/1417，证明当前持续追加，尚无 10/25/50 页和长期内存证据，不足以断言实用规模影响或验证有界。搜索对 2519 个候选显示结果，首项预览打开、关闭及按条件重搜可见。精确页数、JS Heap、搜索收藏与键盘、窄屏和独立审查仍待完成；未访问真实图库。

2026-12-02 再次隔离浏览器检查：390×844 窄视口下列表及照片预览、搜索条件及搜索预览布局可见；合成搜索结果首张收藏再取消成功、预览翻至第二张成功，已恢复默认视口。列表每页 50 张且自动预取，约 550、1300 和 2520 张时页面 DOM 分别 6009、6034、6049；最后显示保留 500 张、移除较早 2020 张。快照受自动预取影响，并非精确 10/25/50 页；浏览器页面环境未提供 JS Heap，不能证明已释放解码资源或堆保持稳定。未访问真实图库。

2026-12-02 用户指定独立 GPT-6.2 Sol High 对四项优化及百度队列做受影响面复核，代替原路由；本次不是 DS-H。发现人物归组索引并发检查、详情迟到响应、地图真实等待量三项问题，修复后同一审查者复看无剩余已确认阻塞；RAW 释放顺序建议亦修复。 离开详情时无条件使请求序号失效，覆盖元数据返回前离开；详情与地图等 UI 组合 46/46（`test-results/sol-ui-final-r1.xml`）。隔离浏览器复验照片预览→完整详情→返回；迟到故障由 Node 模拟，未在浏览器中注入网络延迟。

复修首次组合 `sol-review-repairs-r1.xml` 44 passed / 1 failed：新 Node 夹具将初始 undefined 误断言为 null；纠正夹具后原组合 `sol-review-repairs-r2.xml` 45/45，退出 0。

## 2026-12-03 审查要求确认

独立 Sol High 原复核及复看按用户 2026-12-03 授权满足原 DS-H 模型要求；先前独审待验文字为历史状态，浏览器及内存未验项仍保留。
