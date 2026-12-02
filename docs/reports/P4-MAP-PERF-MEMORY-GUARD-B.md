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

## 2026-12-02 简短收尾验证

在提交 `56bfd2b`、原隔离环境下复用 2026-12-01 浏览器证据，未重新测量 Heap、图片解码资源或真实 SDK Marker。`python -m pytest -q tests/unit/test_p4_map_virtual_grid.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_baidu_conversion_scheduler.py --junitxml=test-results/P4-MAP-PERF-MEMORY-GUARD-B/closeout-20261202.xml --basetemp=.pytest-tmp/map-memory-b-closeout`：14 passed，退出 0；地图与收藏 JS 语法和 diff-check 通过。未访问真实图库，未新增大规模测试或迁移。

本轮为用户要求的简单测试，未进行独立复核；必需的 Heap、图片资源、真实 Marker 和独立复核仍 PENDING，整卡不标 PASS。先前 65/65 和本轮 14/14 分别为不同运行，不称为单次全量通过。

## 2026-12-02 百度地图简短实测

用户提供 AK，仅配置在隔离合成数据根；使用正常一次性会话在内置浏览器观察到百度底图、三个视野内合成照片、地图位置标记。键盘聚焦其中一张时观察到相应的地图悬停标记；该图收藏、取消收藏、预览与关闭返回可操作，预览中的 GPS 小地图可见。测试后通过隔离设置页清除 AK，未更改真实应用配置。此为单个视野、少量照片的 smoke；未覆盖聚合点击、快速鼠标移动与多视野对应准确性。JS Heap 与图片解码资源接口仍不可用，继续 PENDING。

## 2026-12-02 Terra High 独立复核与修复

Terra High 完整复核 A/B 指出 P2：反向跨窗口时新星标异步加载导致跳过收藏。首次尝试观察器延迟转移焦点，复审指出快速按键仍可跳过及迟到抢焦点，已撤销该方案。最终仅地图照片星标允许状态读取期间获得焦点；原 null 点击读取、in-flight 去重及失败重试沿用共享组件，其他页面默认禁用不变。隔离浏览器加载 4 页后，窗口首图 2230 Shift+Tab 到 2231 星标，再 Shift+Tab 到同图查看按钮；未注入慢网络。真实收藏组件 Node 探针覆盖加载态、普通默认和读取失败；定向地图、收藏与调度 JUnit `test-results/P4-MAP-PERF-MEMORY-GUARD-B/terra-fix-r3.xml` 26/26，退出 0；JS 语法、Ruff、diff-check 通过。

Terra High 跟进复核确认原 P2 在代码层关闭、未发现新增 P0–P3；点击重试/去重及慢网络快速按键未直接补测。此审查不是 DS-H。聚合、Heap、解码资源及长期使用仍 PENDING，整卡不标 PASS。

2026-12-02 用户明确接受本次 Terra High 独立完整受影响面复核代替原定 DS-H；复核模型仍如实标为 Terra High。Heap、离屏解码资源及聚合交互仍为未完成证据，不因审查替代而 PASS。

## 2026-12-03 审查要求确认

用户 2026-12-03 再次确认 Terra High 已通过的复核可以代替原 DS-H 模型要求；不改变 Heap、离屏解码资源及聚合的待验状态。
