# 时间轴首页、日期统计与定位优化

2026-12-29 · [任务卡](../tasks/P4-TIMELINE-PERF-A.md) · IMPLEMENTED / VALIDATION PENDING

## 变化与边界

- 默认全部照片首页在有效时间和视频迁移均已发布时，沿用续页的时间索引范围查询。上界取最大合法时间加一。保留无日期尾部、同时间按资产 ID 排序、原游标、首屏位置和页大小。
- 全库及单来源的有效时间统计与未按年月或时间类别缩小的导航范围，共享按月、来源及处理状态分组的只读结果。每个活动图库按筛选版本和范围区分，至多 8 份，每份最多 3602 行，不保留照片列表。并发相同请求只构建一次，等待方可取消，构建方失败或取消后等待方可自行重试。指定年份冷缓存沿用旧查询。目录、回忆、其他业务范围和迁移期保留原统计路径。
- 命中摘要时，按日期定位取完整月份累计数，加上首张照片所在月内更靠前的数量。无摘要时保留原精确计数。普通首页和滚动续页不主动构建统计。有效时间统计及请求位置元数据的页面支持断开取消，复用既有机制。
- 未改前端、API 参数、数据库、后台任务或打包契约。本次不涉及搜索线程池、慢盘、搜索返回状态及工具栏布局。

## 本机对照

同一合成库 5,000 个 JPEG 资产，单位置，明确时间分布在 3650 天内。以 981a07d 的 timeline.py 对照当前实现。预热后交替先后顺序 10 轮，每轮各自重置统计缓存，依次调用下表服务函数，逐项比较完整返回值，结果全部一致。耗时为中位数，单位 ms。

| 操作 | 修改前 | 修改后 |
|---|---:|---:|
| 首页 50 张 | 4.979 | 1.568 |
| 续页 50 张 | 1.555 | 1.544 |
| 初次年份及分类统计 | 8.135 | 6.015 |
| 导航范围和位置摘要 | 7.596 | 0.495 |
| 展开 2022 年各月 | 5.066 | 0.093 |
| 定位 2017-01-01 并读取位置 | 8.623 | 2.008 |
| 再读年份统计 | 8.110 | 0.114 |

首页主查询从临时排序改为 idx_effective_time_sort 范围查找。日期定位的前序计数使用有上下界的索引范围。首次统计仍随匹配量增长，单月密集照片会增加月内计数工作量。各项不能相加推断浏览器体验。本轮按用户要求不跑 30 万测试，不访问真实库。

## 验证与复现

首轮 3 项按预期复现临时排序和三次重复聚合。首批时间轴 44 项和关联 160 项通过。独立 gpt-6.2-sol / low 复核后恢复指定年份未命中时的原查询，补充两类路由断开取消、并发接管、版本变化、筛选隔离、月末、闰年和最大合法日期验证，复看无阻断。最终定向组合 210 项全部通过，随后加强等待方取消断言并整理导入，聚焦复跑 11 项通过。另有合成对照 1 项通过。均有 JUnit，最终各轮退出 0、无跳过。已有 record_property 与 xunit2 的兼容警告。Ruff 及 git diff --check 通过。无完整回归触发项。

~~~powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:PYTHONPATH="$PWD\src;$PWD"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$env:HF_HUB_OFFLINE="1"
$env:HF_HOME="$PWD\.tmp\timeline-perf-a\hf"
$out="test-results/timeline-perf-a"
$integration="effective_time_api folder_browse_integration p4_perf_catalog_reads video_beijing_migration core_api_responsiveness p4_ui_timeline_integration" -split " " | ForEach-Object { "tests/integration/test_$_.py" }
$unit="p4_perf_source_photo_policy photo_collections p4_photo_memories photo_date_navigation p4_ui_timeline_core photo_timeline_context p4_perf_timeline" -split " " | ForEach-Object { "tests/unit/test_$_.py" }
$related=Get-Content "$out/related.txt"
uv run --no-sync python -m pytest -q $integration $unit $related --junitxml="$out/full-scope.xml" --basetemp=.pytest-tmp/timeline-perf-a-full-scope
uv run --no-sync python -m pytest -q tests/unit/test_p4_perf_timeline.py tests/integration/test_core_api_responsiveness.py -k "calendar or actual_query or share_one or effective_position_navigation" --junitxml="$out/final-focus.xml" --basetemp=.pytest-tmp/timeline-perf-a-final-focus
uv run --no-sync python -m pytest -qs .tmp/timeline-perf-a/test_pair.py --junitxml="$out/paired.xml" --basetemp=.pytest-tmp/timeline-perf-a-paired
~~~

原始本机材料在忽略目录。related.txt 为地点、地图、合集、视频、回忆及人物 7 个集成测试文件中直接调用时间轴或位置接口的 13 项。浏览器由用户检查首次打开、切换年份、按日期定位后前后滚动和快速切换筛选。真实体验待验。
