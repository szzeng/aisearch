# P4-MAP-PERF-MEMORY-GUARD-B 执行报告

状态：IMPLEMENTED / VALIDATION PENDING。基线 aab24f1。未访问真实图库，未做 30 万测试或迁移。

## 实现

地图网格委托 Tab/Shift+Tab：当相邻已加载照片不在渲染窗口时，滚动到相邻行、同步渲染并将焦点交给相邻照片的首/末可用按钮；其他按键、仍在窗口内的正常 Tab 及列表两端沿用浏览器行为。节点仍按可视窗回收。681–850px 地图页面采用页面滚动，修复原页面固定高度且列表 overflow visible 导致的截断；更新地图资源版本。

## 浏览器证据

本地 127.0.0.1、正常一次性会话、无 AK；在此前 20 张隔离合成夹具副本上补 2384 个微型合成 JPEG 和对应 GPS/拍摄时间，共 2400 个有效地图成员；所有数据在 `.tmp/P4-MAP-PERF-MEMORY-GUARD-B/`。生成脚本 `.tmp/map-memory-b-fixture.py` 依赖本机原隔离夹具，非干净克隆入口。初次生成遇时间来源约束和 JPEG SHA 重复，事务回滚后修正；日期 sort key 初始误用 Unix 毫秒，后用项目 civil_key 更新隔离数据并重新验证。

| 连续加载 | 页面总 DOM 元素 | 已渲染照片卡片 |
| --- | ---: | ---: |
| 初始 1 页 | 208 | 15 |
| 10 页 | 328 | 30 |
| 25 页 | 328 | 30 |
| 50 页 | 328 | 30 |

通过“加载更多”真实点击，50 页后滚动到末尾看到最后一张 ID 1；切换 681、750、850px，检查两端无横向溢出，750px 查看页面和列表，681px 查看日期，两行显示 `2024-05-17 13:42:01.000`。750px 实测虚拟窗口末张照片 2369 的收藏按钮 Tab 到 2368 的查看按钮，窗口首张 2386 的查看按钮 Shift+Tab 到 2387 的查看按钮（目标收藏状态尚在加载，因此浏览器跳过禁用星标）；焦点和相邻顺序正确。收藏和取消收藏在隔离图库实际调用成功。

清空应用访问日志的读取缓冲后，对桌面列表 4 次向上/向下各 3 页往返，日志有 8 次收藏状态批量读取、96 次 thumbnail 请求（含 HTTP 缓存重验证）；最后一个往返前后首末 ID 为 94–65、70–41，DOM 328、卡片 30。离屏时 DOM 和图片元素被移除；这些结果不证明解码缓存、GPU 或网络缓存已经释放。

浏览器只读执行接口未暴露 `performance`（尝试读 `performance.memory` 报 undefined），没有可用的 JS Heap、堆快照/强制 GC、图片解码资源测量；因此 heap、失效图片资源实际释放及长期泄漏趋势均 PENDING，不用 DOM 数量替代。无 AK 的实际页面无法验证百度 Marker；现有合成悬停测试通过，但 Marker 的真实 SDK/底图交互仍 PENDING。未测 50 页全部图的逐张顺序和长时间使用，仅检验上述端点及导航；不把少量浏览器观察称容量保证。

## 自动化与审查

`python -m pytest -q tests/unit/test_p4_map_virtual_grid.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_p4_perf_map_paging.py tests/unit/test_p4_perf_map_grid.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_baidu_map_engine.py tests/unit/test_baidu_conversion_scheduler.py tests/unit/test_baidu_map_tile_timeout.py tests/integration/test_p4_place_map_api.py tests/integration/test_baidu_map_grid_sizes.py tests/integration/test_p4_favorites_core.py tests/integration/test_p4_favorites_search.py --junitxml=test-results/P4-MAP-PERF-MEMORY-GUARD-B/affected.xml --basetemp=.pytest-tmp/map-memory-b-r2`：65 passed，退出 0。新增 Node 探针验证跨窗口双向焦点、回收与相邻顺序；Node 语法、Ruff、diff-check 通过。未跑全量：局部地图 UI 变化，依赖、schema 和协议未改变。

独立复核未完成；根据卡面和仓库策略不能标 PASS。旧 A 卡的其他未验项不因本卡部分验证而关闭。未提交或推送。
