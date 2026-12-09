# P4-MAP-TIME-SORT-SQL-PERF-A

状态：IMPLEMENTED / USER VALIDATION PENDING。基准 c14fd2c；修改地图时间排序 SQL，保留当前视频事实优先、有效拍摄时间回退 assets.created_at、时间/ID 双键、48 项分页与游标校验。可信规则失效时不连接时间事实，并修正该分支媒体查询原有缺失空格导致的 SQL 错误。默认 ID 分页及其展示查询未增加工作；未改 schema、索引、坐标算法或建库流程。

## 瓶颈与对照

在相同 Schema 48 隔离合成库（10,000 个照片、75% 可信拍摄时间）串行对照，两个范围分别匹配 110 / 10,000 项；每个数值为 3 次热调用的中位数，单位毫秒。这是进程内 `_map_assets()` 调用，不是 HTTP、DOM 或真实图库耗时，系统缓存未清；没有后台建库争用。基准与当前代码的六组首屏 ID 一致，完整结果和跨页另有测试。

| 范围 / 排序 | c14fd2c | 优化后 |
|---|---:|---:|
| 小 / 默认 | 8.27 | 8.02 |
| 小 / 最新 | 47.91 | 8.66 |
| 小 / 最早 | 45.75 | 8.11 |
| 大 / 默认 | 12.87 | 12.75 |
| 大 / 最新 | 3299.41 | 50.21 |
| 大 / 最早 | 3354.45 | 51.74 |

基准计划显示 GPS 范围由索引筛选；时间视图 `UNION ALL` 被 `MATERIALIZE`，随后在候选上 `SCAN m LEFT-JOIN`，并以临时 B 树排序。改后对候选按主键查询视频和照片事实，仍需对整个候选集合排序；大范围最新排序 SQL 单独中位数 3340.25→41.79ms，小范围 39.71→0.49ms。单独的 GPS 数量 SQL 小/大约 0.33/30.51ms；缓存后的入口调用不重复数量查询。分页媒体读取仍物化时间视图，约 7ms，本轮保持不变以避免增加默认路径风险。计划与原始 JSON：`test-results/p4-map-time-perf-baseline-final.json`、`test-results/p4-map-time-perf-candidate-final.json`。

复现入口：`git show c14fd2c:src/photo_search/api/map_api.py` 保存为项目内 `.tmp/p4-map-time-perf/baseline_map.py`；以项目本地独立目录运行 `python tools/bench_map_time_sort.py --root .tmp/p4-map-time-perf/data --output test-results/map-baseline.json --baseline-module .tmp/p4-map-time-perf/baseline_map.py`，去掉 `--baseline-module` 得当前实现。首次创建合成库，无真实照片；原始结果和完整查询计划记录在 JSON。SQL 单阶段与入口分开计时，不把两者相加当作用户首屏耗时。

## 定向验证

PowerShell 中先设置 `$env:PYTHONUTF8='1'`，再运行 `.venv/Scripts/python.exe -m pytest -q tests/integration/test_p4_place_map_api.py tests/unit/test_p4_perf_map_paging.py tests/unit/test_baidu_cell_paging.py tests/unit/test_p4_map_cluster_preview.py tests/integration/test_p4_video_media.py --basetemp=.pytest-tmp/p4-map-time-perf-final2 --junitxml=test-results/p4-map-time-perf-final2.xml`：43/43 通过，0 skipped。包含旧 UNION 视图 oracle 对比全量升降序、跨页、相同时间、当前视频无可信时间时覆盖照片事实、失败/过期视频、失效规则、百度范围两方向以及既有取消和游标测试；Ruff、py_compile、diff-check 通过。

新增混合事实测试初次发现原有失效规则媒体 SQL 缺空格并失败，修复后通过；JUnit 初次/复测保留于 `test-results/p4-time-mixed*.xml`。首次 Ruff 指出基准脚本格式问题，格式修复后通过。

用户自行验收两套真实地图及空闲/建库期间性能，因此未标 PASS，不能宣称真实场景性能问题完全解决。按用户指定，独立 Terra High 已复核全部改动、时间事实优先级、游标、百度范围、默认路径及原始性能和 JUnit 证据；未发现剩余确定性代码问题。复核发现报告 PowerShell 测试命令不兼容，已修正并由复核者确认。用户接受 Terra High 作为本次独立复核；DS-H 未执行。既有断连测试验证共享中断与读取恢复，未单独实测新排序 SQL 执行中的中断。未访问真实图库、未执行全仓测试、未提交或推送。
