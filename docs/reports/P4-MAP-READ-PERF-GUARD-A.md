# P4-MAP-READ-PERF-GUARD-A 执行报告

状态：IMPLEMENTED / USER VALIDATION PENDING（2026-12-09）。

Schema 48 新建按 location_id 关联、级联删除的创建时间表；扫描复用观察的 stat，在观察事务记录或删除，内容确认后以最终观察更新。Windows 可回退 ctime；其他平台没有 birthtime 时未知。旧库迁移不触碰原文件，正常快速刷新逐步补齐且不因此重新哈希或建库。地图列表和照片点批量读取 PRESENT 位置的创建时间；可信拍摄时间优先，创建时间仅显示、不参与排序。批量时间投影保留 capture_time 字段；地图四个读取端点监听断连并沿用 catalog worker 的取消和 SQLite interrupt。视野数据请求由 AbortController 管理，保留序号与版本检查。线程数未调整。旧地名包兼容桥从 47 扩展到 48，原包及 pin 未修改。

## 验证

所有 pytest 使用项目本地 `.pytest-tmp` 和 JUnit `test-results/`；`UV_CACHE_DIR=.uv-cache`，需要工具导入的组合设置 `PYTHONPATH=.;src`。以下是分组组合证据，存在重叠，不称全仓通过：

- `uv run pytest -q tests/unit/test_catalog_migrations.py tests/integration/test_p4_02y_fast_scan.py tests/integration/test_p4_place_map_api.py tests/unit/test_p4_perf_map_paging.py`：71/71，含新库、47 升级与 48 失败回滚、扫描补齐不哈希、SQL 中断后 worker 完成和后续读取。
- `test_p4_place_map_api.py::test_map_page_and_points_batch_time_without_filesystem`：1/1；48 项页面与照片点执行时禁止 stat 和逐图 asset_view，检查创建时间批量 SQL。
- 地名包与百度前端相关四文件（`test_p2_dataset_manifest.py`, `test_place_dataset_schema17.py`, `test_bundled_place_dataset.py`, `test_p4_map_thumbnail_markers.py`）：123/123，包含 48 接受和 49 拒绝。
- 五个地图前端模拟文件（`test_map_init_race.py`, `test_p4_map_virtual_grid.py`, `test_p4_map_cluster_preview.py`, `test_p4_place_map_review_ui.py`, `test_p4_ui2_map_photo_hover.py`）：14/14；包含信号取消、独立设置请求隔离与延迟初始化焦点。
- `test_baidu_map_grid_sizes.py`, `test_p4_perf_map_count_cache.py`, `test_p4_perf_map_grid.py`, `test_p4_video_media.py`：62/62。
- `test_catalog_scan.py` 和 `test_release_050_data_safety.py` 的首次组合 31/32；失败为用当前扫描器构造 Schema 41 测试夹具而缺少新表。夹具构造旧库时模拟旧扫描行为，备份恢复文件重跑 2/2。扫描文件其他测试首次均通过，属于组合证据。
- 首轮迁移用例 7 项失败源于版本与表清单预期停留 47，已更新并复测；地名组首次缺 PYTHONPATH 导致收集失败，补环境后 3 项旧 Node 模拟缺 AbortController，已补齐。地图模拟另有 3 项既有夹具问题，经 HEAD 对照确认两个模拟失败为基线；修正窗口接口、时间版本数据与资源版本断言后复测 14/14。中途一次夹具语法错误已修复复测。
- Ruff（本任务修改的 Python 文件）、Python py_compile、Node --check、git diff --check 通过；原始记录留于 test-results。

## 待验与限制

用户自行在真实应用验证拖动、缩放、离开页面、列表/聚合/收藏/视频与地图恢复；未做浏览器或真实图库测试，不作真实延迟和容量结论。用户接受 Terra High 独立复核，不再要求 DS-H；用户验收待完成，未标 PASS。未运行全仓或大规模压力测试；未提交或推送。

## 独立 Terra High 复核（2026-12-09）

只读复核全受影响面，未运行测试；发现三项 P2（现已修复并复看）：

1. 初始化 summary 与视野共用取消控制器，初始化尚未完成时切换排序会取消 summary，导致地图不初始化。
2. 深链照片定位查询与视野共用取消控制器；刷新或移动取消后清除定位意图，导致不能定位目标。
3. 创建时间读取仅检查位置 PRESENT，未考虑来源 ONLINE；多来源时可能选离线副本历史时间，与原路径解析行为不同。需确定期望的离线显示语义并覆盖测试。

现有前端模拟 fetch 不会因 AbortSignal 拒绝，不能验证上述取消竞态。真实浏览器、真实图库和规模性能未验。

## 复核修复与侧栏版本缓存（2026-12-09）

修复摘要和深链被视野取消误伤；摘要、定位与视野分别受地图生命周期及视野控制，离开页面均取消。页面从浏览器往返缓存恢复时重新初始化或刷新，清除未结束的相机移动状态，并恢复未完成的定位意图。创建时间选择限制 ONLINE 来源及 PRESENT 位置，保持原先在线优先语义。侧栏版本文本按当前标签页及认证会话缓存；人物页命中缓存不单独请求能力，无缓存则请求轻量接口。其他页面的能力请求还控制人物入口及图库健康，不因侧栏缓存而跳过。认证会话变化后不复用旧显示，存储不可用时正常请求；同一会话内服务外部更换数据根并不常规支持，未作实时变更检测。

模拟测试让被取消 fetch 抛出 AbortError，覆盖初始化时排序、深链时移动、pagehide/pageshow 恢复及相机状态清理；离线多副本与未知、版本缓存跨页面/会话隔离及存储失败均有定向测试。`map-read-perf-review-final2.xml` 39/39，随后的 `map-read-perf-bfcache-final3.xml` 8/8，Ruff、Node 语法、py_compile 与 diff-check 通过。初次多副本测试夹具数量不足、恢复测试缺 clearInterval 桩，各已修复复测。浏览器真实操作及用户验收仍待完成，独立复看记录以最终结果为准。

独立 Terra High 最终聚焦复看上述修复，未发现新增确定性 blocker；真实百度 SDK、真实 BFCache 与用户手测待验，用户明确接受 Terra High 复核作为审查收口，不再要求 DS-H。
