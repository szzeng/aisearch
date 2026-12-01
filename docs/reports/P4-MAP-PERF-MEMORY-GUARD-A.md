# P4-MAP-PERF-MEMORY-GUARD-A 执行报告

状态：IMPLEMENTATION CANDIDATE / VALIDATION PENDING。基线 ffa7988；未访问真实图库，未提交或推送。

## 实现

- 地图 48 项分页不变，网格保存精简资产元数据，按可见行上下各三行创建卡片，以跨列占位元素维持高度；滚离后移除节点及 Map 引用；窗口变化重算，图片 lazy + async。桌面容器与页面滚动各绑定一次；日期保留固定两行空间以保持行高。照片查看与收藏由原实现处理。
- 收藏 mount 以有效 ID Set 清理修订与状态，地图只在启动时 mount，后续由 MutationObserver 合并更新；其余共享调用者保留原协议。悬停只清除前一节点、更新当前节点。
- 更新各共享收藏入口及地图资源版本。百度转换调度文件未改动。

## 验证

- 自动化：`python -m pytest -q tests/unit/test_p4_map_virtual_grid.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_p4_perf_map_paging.py tests/unit/test_p4_perf_map_grid.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_baidu_map_engine.py tests/unit/test_baidu_conversion_scheduler.py tests/unit/test_baidu_map_tile_timeout.py tests/integration/test_p4_place_map_api.py tests/integration/test_baidu_map_grid_sizes.py tests/integration/test_p4_favorites_core.py tests/integration/test_p4_favorites_search.py --junitxml=test-results/P4-MAP-PERF-MEMORY-GUARD-A/affected-r5.xml --basetemp=.pytest-tmp/map-memory-r5`：65 passed，退出 0。Ruff、Node 语法和 diff-check 通过。
- 初次组合 3 errors：旧悬停 DOM 桩未实现布局接口，扩充桩后关闭；r2 的新增 50 页模拟在底部坐标设错，修正后关闭。r4 的静态资源版本断言按实际版本更新；另 7 例（5 errors、2 failures）旧地图 review/focus 夹具引用不存在的 `labels`，基线 ffa7988 同样报 ReferenceError；未删、未弱化这些测试，实际旧夹具并非当前百度地图验收，需另行更新。原始 JUnit 均保留。
- Node 模拟：累计 10/25/50 页（480/1200/2400 资产）顶部各 18 个卡片；底部后返回顶部，检查顺序和原节点脱离及引用释放。旧方案源码逐页追加对应 480/1200/2400 个卡片，这是代码推算，不是前后浏览器 DOM 总节点实测；模拟不证明真实布局、heap 或图片资源。
- 隔离 16 张 GPS 合成库、127.0.0.1 新的一次性会话：无 AK 降级页面显示，收藏/取消、预览与关闭返回可操作；窄屏滚动可见两列。此次 CSS 日期高度调整发生在观察后，须重验。未实测底图、Marker/聚合、普通照片和搜索页收藏、50 页浏览、真实 heap/图片资源/脱离节点引用及长期趋势；均 PENDING。

## 服务端诊断

复用 16 条 GPS 合成库，world grid zoom 8/12/16/19 SQL 分组及最终组分别 6/6、14/14、15/15、15/15，总数均 16；EXPLAIN 显示状态索引、资产主键、PRESENT 覆盖索引及 `USE TEMP B-TREE FOR GROUP BY`，无额外 ORDER BY 临时树。Python 流式折叠上限 1001 中间 cell，SQL 分组仍可随分散点数增长；此样本未触发上限或证明大规模无风险，不改 SQL。摘要三次调用 0.267/0.053/0.042ms，仅本机小样本观察；不足以证明缓存收益，因此未新增缓存、失效逻辑或迁移。

## 未完成与风险

必须补真实浏览器 10/25/50 页前后 DOM、JS Heap、图片资源与长期往返、不同列数和连续分页；桌面内部滚动、窄屏及日期换行需复验，收藏三消费者、视野 Marker、聚合和详情返回需验证。逐键盘 Tab 跨虚拟窗口与视口跳转尚未验证。用户禁止访问真实图库，真实库有限浏览需单独授权或由用户执行。独立受影响面工程审查未执行；不能标 PASS 或声称没有内存泄漏。未做 30 万测试。

## 2026-12-01 Luna High 独立只读复核

结论：CHANGES REQUIRED，未发现 P0/P1。P2：`map.js` 回收离屏 tile 时若焦点仍位于其按钮内，移除节点会丢失键盘焦点，未保存或迁移；需修复并验证键盘及滚动交互。已核对 65/65 JUnit，50 页仅 Node 模拟，浏览器长列表、heap、图片资源及共享消费者等仍待验证；百度调度文件无改动。此为用户指定 Luna High 复核，不等同 DS-H。复核未修改产品代码。

## 2026-12-01 焦点修复与 Luna High 跟进复核

滚动回收包含当前焦点的卡片之前，将焦点迁至带可访问名称和 `tabindex=-1` 的网格容器，使用 `preventScroll`；随后仍移除卡片及引用。`python -m pytest -q tests/unit/test_p4_map_virtual_grid.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_p4_favorites_ux_b_ui.py --junitxml=test-results/P4-MAP-PERF-MEMORY-GUARD-A/focus-r1.xml --basetemp=.pytest-tmp/map-focus-r1` 9 passed，退出 0；Node 语法、Ruff 与 diff-check 通过。隔离 16 项无 AK 库窄屏：焦点在照片 20 时滚动直至卡片回收，焦点落在网格，随后 Tab 进入照片 10 按钮。未以此证明桌面、完整键盘遍历或长列表表现。

原 Luna High 发现的 P2 在上述滚动回收场景已关闭；跟进复核无新增 P0–P2 代码 finding，指出的文档状态 P3 已按本节及状态条目更新。该复核不是 DS-H。整卡仍 VALIDATION PENDING：浏览器 10/25/50 页 DOM/heap、图片资源及长期回收、桌面滚动、跨消费者收藏、地图 Marker/聚合等必需证据未完成。
