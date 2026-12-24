# 精彩事件地点显示与既有修复收尾

状态：IMPLEMENTED / VALIDATION PENDING。用户自行完成浏览器验收；独立复核见下方。未授权提交、推送或发布。

## 实现与边界

- 事件列表在现有 Catalog 只读快照内，对每个事件的精选照片首、中、末去重后批量读取地点；详情复用同一事件摘要。人工指定优先，人工未归类及排除按现有地点规则生效；中国使用当前行政区解析，国外使用现有合格附近城市候选并标明候选。无可靠名称不显示；文案限定为精选照片，不推断路线。
- 复用地点相册与行政区资格 SQL，限定样本输入并检查索引；不读取完整事件成员或原文件，不在线解析，不增加表、地点缓存或后台扫描，事件缓存格式、算法和 ID 不变。现有 `catalog_filter_revision` 可能仍使人工地点修改触发原有事件缓存失效，此次不改变。
- 原任务 324 项历史结果及范围见 [P4-PHOTO-EVENTS-A](P4-PHOTO-EVENTS-A.md)，不能称为当前版本一次性全部通过；本任务按影响重新执行事件、地点、回忆、查看器和工作区组合。浏览器及真实图库未验证。

## 验证

- 受影响组合：`test-results/events-location-affected-final.xml`，246 passed、0 failed、0 skipped，实际退出码 0。地点专项额外 `test-results/events-location-plan2.xml`：3 passed，退出码 0。包括人工优先/未归类/排除、当前和过期 GPS、行政区和地名实时变化、距离与并列候选、同名去重、采样 SQL 查询计划；中间失败保留 `events-location-tests1.xml` 至 `tests3.xml` 和 `events-location-plan.xml`，分别为测试导入、夹具实际名称、旧哈希格式和查询计数预期问题，修正后通过。
- 复现受影响组合：PowerShell 先通过 `Get-ChildItem tests/unit/test_photo_events*.py,tests/unit/test_p4_photo_memories.py,tests/unit/test_p4_memories_timeline_ui.py,tests/unit/test_workspace*.py,tests/unit/test_workspaces.py,tests/unit/test_context_viewer_time.py,tests/unit/test_p4_viewer_address.py` 收集路径，再以 `.venv/Scripts/python.exe -m pytest -q` 加上 `tests/integration/test_photo_event_locations.py`、`test_photo_events_api.py`、`test_p4_photo_memories_api.py`、`test_p4_place_cn.py`、`test_p4_place_auto_flow.py`、`test_p4_place_region_album.py`、`test_p4_place_unified.py`、`test_workspace_launcher.py`（后七项均位于 `tests/integration/`），指定独立 `--junitxml` 和 `--basetemp`。
- Ruff、Node 语法及 `git diff --check` 已检查。无依赖、迁移或无法界定的共享变更，不触发全量回归；复用历史未受影响的事件扫描证据，并不声称最终全量通过。
- 30 万资产合成 Catalog 副本，进程内真实 HTTP，3/300 个合成事件、9/900 个样本；地点分别无、稀疏（3000 条人工地点）、密集（300000 条人工地点）。每场景 30 次，0 错误；启动 `tracemalloc` 后包括 HTTP 在内的 Python 跟踪峰值，非进程 RSS。地名包未激活，行政区密集数据的时延未测；带已激活 CN 测试包的独立 SQL 计划测试通过。无冷盘或真实图库承诺。

| 地点密度 | 事件/样本 | API P50 / P95 ms | 地点 SQL 次数 | Python 跟踪峰值 MiB |
|---|---:|---:|---:|---:|
| 无 | 3 / 9 | 8.56 / 10.57 | 5 | 5.04 |
| 无 | 300 / 900 | 48.04 / 53.16 | 5 | 1.76 |
| 稀疏 | 3 / 9 | 8.11 / 9.00 | 5 | 1.14 |
| 稀疏 | 300 / 900 | 48.56 / 57.39 | 5 | 1.68 |
| 密集 | 3 / 9 | 8.09 / 9.59 | 5 | 1.16 |
| 密集 | 300 / 900 | 58.08 / 61.37 | 5 | 2.64 |

原始样本 `test-results/photo-event-locations-bench-final3.json`；复现需先准备 `tools/benchmarks/p4_photo_events_scale.py` 的隔离 30 万夹具，再设置 `PYTHONPATH=tests;src` 并运行 `.venv/Scripts/python.exe tools/benchmarks/p4_photo_event_locations.py --root .tmp/<新的目录> --output test-results/<新结果>.json`。脚本只复制项目合成夹具，目标必须不存在。测量期间 GET 读取预置事件缓存，不发扫描请求；地点查询读取有界样本而不是事件成员。已激活地点包时固定 SQL 数另有包身份查询，不能把表中 5 次泛化为所有配置。

## 待验与复核

- 用户浏览器：事件列表/详情地点、分页、共享查看器、完整详情和返回、合集保存、无地点/多地点、暗浅主题、窄屏和多图库切换。用户未反馈前保持 PENDING。
- 独立 GPT-6.2-Sol / low 复核发现详情分页和合集保存重复读取全列表地点、同名来源优先级、窄屏换行和样式版本、换包及 GPS/排除测试缺口；已修复并补测。修复后 `test-results/events-location-review-fix.xml` 为 114 passed，随后地点边界增量 `events-location-review-cases.xml` 为 3 passed，均退出码 0；为基线加增量证据。独立复看确认上述修复落实；进入或恢复详情时原有状态验证仍会读取完整事件列表及其地点摘要。
- **性能必测仍待关闭**：地点相册既有规则会在包索引冷缓存或切包时同步完整校验地名包，失败不缓存；该读取位于事件锁与只读快照内，不受样本数量约束，也未包含在无包基准中。为保持现有候选资格与包完整性规则，本次未削弱校验或重构地名包系统；实际包冷/失败场景的成本及受控方案尚未验证，不宣称整个请求工作量完全有界。
