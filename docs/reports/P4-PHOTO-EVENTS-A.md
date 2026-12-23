# P4-PHOTO-EVENTS-A 执行报告

状态：IMPLEMENTED / VALIDATION PENDING。精彩事件发现、分页查看、保存普通合集及扫描进度显示已接入；独立复核问题已修复并复看通过，用户自行浏览器验收待完成。用户已授权提交、推送，未发布。

## 实现与边界

- 回忆页面新增「精彩事件」分类；首次和每次继续最多四批，每批间隔 500ms，切页、隐藏或进入详情停止后续扫描。默认最近 90 天，按 90 天向过去扩展，最多 1095 天；不新增后台线程、任务队列、表、迁移、模型或在线逆地理编码。
- 使用可信有效拍摄时间、ACTIVE 资产、PRESENT 图片路径及当前 WGS84/ASSUMED_WGS84 GPS。每个索引批次先限制 400 个时间候选，再检查资格；每条扫描 SQL 预算 75ms。SQL 超时不推进该批游标，并要求用户继续；对单资产大量路径提供有界路径续读，避免固定游标反复饥饿。
- 固定规则以 4 小时、20 张、3 个十分钟区间及至少 20 分钟持续时间识别同日和跨午夜活动；以跨日、至少 8 张有效 GPS、至少两个日期各至少 4 张 GPS 的有界代表点相距约 15km 识别旅行候选。连续活动间隔不超过 36 小时、组最长 14 天；GPS 集中候选优先展示。候选标注自动识别，不宣称一定是旅行或聚会。
- 活动边界、计数和预览只包含选中四小时窗口的真实成员，支持横跨 25 个十分钟桶及跨午夜；边界桶采用整桶保守规则，极端同桶离群时间可能漏检，不夸大召回。GPS 集中度只检查该窗口。事件缓存采用工作区数据目录下 `cache/photo-events-v1.json`，绑定 Catalog 文件身份、工作区、两种修订、时间规则和回填状态；文件限 1MiB、原子替换，损坏或版本不符重建。未完成天和组只保存有界统计与最多 24 张预览 ID，不保存完整成员；释放读取快照后重新检查修订。
- 详情按时间降序以最多 100 个时间候选分页，页面只保留当前页并使用共享查看器；服务端重新读取完整成员，验证事件修订和图片资格，再事务内创建普通合集。超过 5000 张明确拒绝，保存请求复用现有幂等机制。发布冒烟增加新资源检查。

## 扫描进度补充

精彩事件列表显示已检查的带时间资产数、其中符合事件识别条件的照片数、扫描日期范围及当前检查位置；日期按有效资料时间解释，包含推定时间的资产不会被算作合格照片。每批只使用已取得的行数和游标计数，不增加数据库查询；超时、取消或未完成的路径分段不提前计数，恢复和向前扩展沿用已保存数量。旧缓存保留原事件与游标，无法还原的历史数量明确标注未记录，从更新后继续累计；修订变化按原规则失效并重新计数。回到前台只刷新状态，不自动继续扫描。

进度补充后受影响组合 `test-results/photo-events-progress-final.xml`：324 passed、0 failed、0 skipped，退出码 0；GPT-6.2-Sol / low 独立复核发现完成后图库修订变化时“扫描更早”会停在旧状态，已改为清除旧卡片并只读刷新，修复后 UI/回忆/API 增量 12 项通过并独立复看通过（组合证据）。Ruff、Node 语法和 `git diff --check` 通过。覆盖新旧缓存、关闭恢复、日期边界、超时、路径分段、修订失效、缓存写入失败及页面请求上限。此前 30 万索引与 API 争用证据复用：扫描 SQL、批次和线程策略未变化，本次未重跑容量基准，也不作新增延迟保证。用户浏览器验收待完成。

## 验证

- `test-results/photo-events-review-final5.xml`：316 passed，0 failed，0 skipped，退出码 0；随后仅前端验证状态有局部修正，受影响 UI/回忆/API 组合 9 passed，末次 UI/回忆/API 增量 10 passed，均退出码 0（基线＋增量证据，不称最终版本单次全量）；覆盖新增规则、缓存、分批与超时/取消、路径扇出、跨午夜、跨 90 天边界、修订变化、工作区隔离、5000 张完整保存及超限拒绝、API/幂等、原回忆/合集/时间轴、前端静态及交互桩、打包诊断等。最终 Ruff、Node 语法及 `git diff --check` 通过。
- 初次 GPS 集中规则新增测试因字段未接入失败一次，修复后 `test-results/photo-events-cluster-retest.xml` 21 passed；保留原失败 XML `test-results/photo-events-cluster.xml`。第一次 Ruff 检查有格式问题，修复后通过。
- 30 万合成资产，Windows 11 / i9-13900HX / Python 3.12.10 / SQLite 3.49.1：时间索引首批及续批计划使用 `idx_effective_time_sort`、资产与 GPS 主键，位置走对应索引；`SCAN c` 仅扫描最多 400 条物化候选。该混合夹具含 225000 可信拍摄时间、75000 推定时间、100000 缺失路径、1000 当前有效 GPS、1500 过期 GPS、1000 无效 GPS（过期与无效可重叠）。稠密 90 天首批 30 次 P50/P95/最大 7.71/8.92/11.23ms、0 超时，Python 跟踪峰值约 135KiB；独立复制的稀疏最近 90 天（10 个候选）30 次为 0.13/0.50/0.63ms、0 超时。单资产 10 万非图片路径以真实 SQLite VM 中断和 400 路径续读验证。原始结果 `test-results/photo-events-shapes.json`、`test-results/photo-events-sparse.json`。
- 相同 30 万合成库上用进程内 HTTP 对比扫描前与 500ms 间隔扫描中，每项各 30 次、合法请求 0 错误，P50/P95/最大（ms）：浏览 6.42/10.89/17.82 → 6.18/7.73/9.74；纯筛选搜索 243.29/276.44/283.97 → 247.47/266.85/346.40；时间轴 266.54/351.66/380.11 → 267.21/278.56/280.34；地图 22.52/41.77/45.21 → 22.08/30.37/39.47；查看器详情 API 0.95/1.27/6.65 → 1.14/2.08/2.11。实际与扫描重叠样本分别为 4、17、24、3、30；短场景重叠有限，不据此作真实浏览器或全部设备延迟保证。扫描请求及逐样本见 `test-results/photo-events-scale-review-final5.json`。此前 250ms 观察到地图 P95 波动，改为 500ms 后重测，旧记录保留。

## 独立复核

GPT-6.2-Sol / low 完整受影响面复核发现：活动范围过宽、跨午夜 14 天切点漏识别、对齐桶漏掉合法四小时窗口、切换事件遗留旧照片、跨午夜日期重置进度、单日 GPS 离群点影响旅行判定、越界游标及尾部空页。现已分别修复并加入反例；GPS 集中优先也改为仅按选中窗口判断。保留扫描范围锚点直至修订变化，历史扫描跨自然日可恢复。首次修复后独立复看又发现三天行程两端位移漏判及同一事件重入时旧成员可操作；现已比较最多 14 个日期代表点的全部组合，并在修订验证前隐藏旧成员、标题和控件。修复后 316 项通过、最后 UI 增量 9 项及 10 项通过，并重测 30 万 API 对照。随后独立复看确认 GPS 修复，发现已打开的查看器在后台恢复时仍可操作；现已在复验前禁用查看器导航和完整详情、隐藏旧详情并补交互回归，GPT-6.2-Sol / low 对该修复复看通过，未发现阻断；真实浏览器验收仍待用户完成。

## 复现与待验

```powershell
$env:PYTHONPATH = "$PWD\tests;$PWD\src;$PWD"
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:UV_CACHE_DIR = "$PWD\.uv-cache"
.\.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_events_scan.py tests/unit/test_photo_events_rules.py tests/unit/test_photo_events_cache.py tests/unit/test_photo_events_accumulator.py tests/unit/test_photo_events_service.py tests/unit/test_photo_events_ui.py tests/unit/test_photo_collections.py tests/unit/test_p4_photo_memories.py tests/unit/test_p4_memories_timeline_ui.py tests/unit/test_photo_timeline_context.py tests/unit/test_workspace_isolation.py tests/unit/test_packaged_startup_diagnostics.py tests/unit/test_release_windows.py tests/unit/test_api_frontend.py tests/unit/test_p4_ui_photos.py tests/integration/test_photo_events_api.py tests/integration/test_p4_photo_collections.py tests/integration/test_p4_photo_memories_api.py tests/integration/test_p4_ui_timeline_integration.py tests/integration/test_api_frontend_routes.py --junitxml=test-results/photo-events-review-final5.xml --basetemp=.pytest-tmp/photo-events-review-final5
.\.venv\Scripts\python.exe tools/benchmarks/p4_photo_events_scale.py --reuse
.\.venv\Scripts\python.exe tools/benchmarks/p4_photo_events_shapes.py
.\.venv\Scripts\python.exe tools/benchmarks/p4_photo_events_sparse.py --reuse
```

30 万前台对照是 ASGI/API 层的合成争用，不包括图片显示、真实建库、浏览器交互或用户真实图库；用户自行验收桌面/窄屏的分类→事件→分页→共享查看器→完整详情→返回→保存链路。未验证实际图库或发布包。未触发依赖、迁移或广泛公共契约的全量回归；相关合集写入、现有回忆/时间轴/工作区与打包诊断已按受影响面验证。用户浏览器验收完成前不可标 PASS。
