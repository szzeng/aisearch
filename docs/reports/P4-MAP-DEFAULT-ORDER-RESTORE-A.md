# P4-MAP-DEFAULT-ORDER-RESTORE-A

状态：IMPLEMENTED / USER VALIDATION PENDING。恢复地图相册默认资产 ID 降序，提供默认、最新、最早三个互斥按钮；重复选择不刷新。MapLibre 聚合成员的默认排序按 ID 降序；查看器返回恢复三种排序。沿用后端轻量分页、每页 48 项和展示时间/视频批量读取，未修改 Schema、时间排序 SQL、建库或坐标算法。

排序切换复用当前成功绘制的点快照：范围、缩放与引擎一致时请求列表并核对成员、百度坐标和相关时间修订，一致则不请求 points；不一致则完整刷新。MapLibre 照片点利用原本为显示而读取的时间字段提供聚合排序键，不增加默认时间排序 SQL 或逐图读取。已选聚合区域维持选择并重排，重复点击当前排序不会请求。

## 验证

- `PYTHONUTF8=1 .venv/Scripts/python.exe -m pytest -q tests/integration/test_p4_place_map_api.py tests/unit/test_p4_perf_map_paging.py tests/unit/test_p4_map_cluster_preview.py tests/unit/test_baidu_cell_paging.py tests/unit/test_p4_ui2_map_photo_hover.py --basetemp=.pytest-tmp/p4-map-default-final2 --junitxml=test-results/p4-map-default-final2.xml`：27 项通过，退出码 0。覆盖默认 SQL 路径与分页、时间排序、地图 API、聚合和查看器分页、重复选择及过期响应。新增 SQL 跟踪确认默认页使用 `_asset_id_page` 且无 `ORDER BY time_sort`；显示用时间仍按现有方式批量读取。
- `node tests/unit/fixtures/p4_map_init_race_probe.js`、`node --check src/photo_search/web/map.js`、相关测试文件 Ruff、`git diff --check` 通过。
- 初次运行 24 通过、2 失败：旧百度测试桩缺 AbortController 和 window.addEventListener，资源版本断言仍指向旧 JS；补齐桩与更新断言后复测。新增分页测试首次因有效位置样本不足一页而错误地用空游标重取第一页；增加样本并核对游标，最终通过。原始 JUnit 保留于 test-results。
- 隔离 25 项合成库启动器新会话观察到默认选中、ID 降序、视频时长与日期；无地图服务配置，仅降级列表。之后用户要求自行浏览器验收，故三按钮实际交互、两种 SDK、移动缩放、聚合、查看器返回和窄屏均待用户验证。

## 待验证

用户在同一真实地图范围，空闲及建库期间分别切换三种排序，记录 `/map/assets`、`/map/points` 的响应耗时和列表实际显示耗时；未做实际性能对照，不推断根因。按 V3.1 §2.4 的独立完整受影响面工程复核待完成；本次自检不替代独立审查。未访问真实图库、未执行全仓测试、未提交推送。

## 排序切换优化复测

- `PYTHONUTF8=1 .venv/Scripts/python.exe -m pytest -q tests/integration/test_p4_place_map_api.py tests/unit/test_p4_perf_map_paging.py tests/unit/test_p4_map_cluster_preview.py tests/unit/test_baidu_cell_paging.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_baidu_map_engine.py --basetemp=.pytest-tmp/p4-map-order-refresh-final2 --junitxml=test-results/p4-map-order-refresh-final2.xml`：32 项通过，退出码 0。定向模拟覆盖两引擎的列表请求、成员/时间/百度坐标版本失配完整刷新、快速切换迟到响应与已选聚合区域。Node 语法、地图初始化竞态探针、Ruff、diff-check 通过。
- 初次 31 通过、1 失败：旧百度深链 Node 测试桩缺少 AbortController，已补齐并复测通过；原始 JUnit 保留。
- 用户自行浏览器验收；真实地图 SDK、用户图库、空闲与建库期间网络/页面性能未验证。独立 DS-H 全受影响面复核待完成。无全仓回归。
