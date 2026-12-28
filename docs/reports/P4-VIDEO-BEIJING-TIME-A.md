# P4-VIDEO-BEIJING-TIME-A 报告

状态：IMPLEMENTED / VALIDATION PENDING；基线 `7cd85ea`，任务所列基线 `e58a99f`。用户授权后台分批读取照片位置数据库记录，不读取照片文件、不新增 Schema；用户负责浏览器检查。未访问真实图库。

容器时间转固定 UTC+8，合法且可表示时保留原始字符串、原偏移和毫秒；新视频的明确时区原始时间若北京日期越界，仍保留原始字符串并回退文件时间。历史事实待修时沿用旧的可信日期，事实和有效时间在同一事务切换；文件时间视频使用 UTC+8，照片沿用图库偏移和既有多位置最早时间规则。旧回填完成后复用同一优先写队列，先按视频元数据资产 ID、再按位置 ID 分页；每批至多 300 个视频元数据行或 200 个位置行（最多 400 个关联资产）。视频事实、有效时间和游标同事务提交，跨阶段及失败支持恢复；不存在旧游标时从头扫描，旧式纯数字游标安全重扫。期间不重新探测、解码、改变封面或向量，不使用新 Schema。

不可信原始时间、原偏移不匹配或北京民用时间越界的历史容器事实，统一降级为文件时间，避免拍摄时间视图、收藏排序与有效时间矛盾。原始时间字符串保留；现有 CHECK 要求 FILE_MTIME 的 `timezone_offset` 为 NULL，原始字符串仍含其原始偏移；可信时间的偏移不变。系统修订按事务合并，旧、新日期修订使用既有触发器。

## 验证

- 历史完整 unit/integration：5455 passed、29 failed、51 skipped，退出码 1（`test-results/video-time-full.xml`）；29 个失败节点在隔离基线 `7cd85ea` 全部复现，退出码 1（`test-results/video-time-baseline-failures.xml`）。此后进行了本任务修复，不称最终代码单次全量通过。
- 本轮合成受影响组合：覆盖时间轴、回忆、事件、合集等的 241 项通过（`test-results/video-time-final-affected.xml`）；后续按独立复核补齐迁移过渡和边界后，最终受影响组合 281 项通过（`test-results/video-time-final-review-repair.xml`）；涵盖视频、调度、搜索、收藏、人物、地点、事件和时间轴。组合有重叠，是增量证据。快速扫描组合 23 通过、1 失败（`test-results/video-time-fast-scan-final.xml`）；失败的照片创建时间缺失处理在任务前基线已复现，既有实现保留未变化位置的已确认创建时间，旧断言要求删除；本任务未改变该照片规则，仍列为未关闭的基线失败。Ruff、`git diff --check` 通过。
- 失败留档：阶段改造后首测 3 项因测试仍假定旧单阶段游标，适配新两阶段断言后通过；双绑定测试夹具首次违反有效时间 CHECK，修正夹具后通过。原 XML 见 `video-time-bounded-first.xml`、`video-time-dual-bound.xml`，修复后见 `video-time-bounded-second.xml`、`video-time-dual-bound-fixed.xml`。
- 注入 SQLite 更新失败和事务中断，验证事实、有效时间、修订、游标一起回滚并可重试；覆盖错误时区、越界、原始字符串和封面保留、收藏未知时间、无视频元数据、待确认及双绑定位置、两阶段、暂停、继续和重新创建应用上下文。
- 性能：5000 个合成照片位置、无 MP4，位置游标前页与后页各取 200 条；查询计划使用位置主键，SQLite 每 100 条指令回调分别 30 和 31 次。4000 个合成照片位置的运行中收藏写入一次 0.71 ms、暂停时一次 10.43 ms（`video-time-final-review-repair.xml`）；仅为本机单样本观察，不代表真实图库延迟或容量保证。额外本机诊断中，一个 MP4 资产有 5000 / 20000 个位置时，各两次事务耗时分别 16.55 / 12.59 ms 与 52.41 / 50.93 ms（`video-time-fanout-diagnostic.json`）；不是前台争用测量。位置分页有界，每个视频资产仍须读取其全部候选位置以保留最早时间；同一资产跨页会重复计算，极端扇出及真实图库前台延迟仍未验。

复现：项目 Python 3.12.10、`PYTHONPATH=$PWD;$PWD/src`；对应 JUnit 的 pytest 参数在本地执行记录中，测试文件以 `tests/integration/test_video_beijing_migration.py`、`test_effective_time_scheduler.py`、`test_p4_video_media.py` 和有效时间、搜索、收藏、地点、事件测试为主。原始 XML 保存在 `test-results/`，临时数据在 `.pytest-tmp/`。

独立复核：GPT-6.2-Sol / low；指出迁移前跨入口日期不一致及新视频越界时丢失原始字符串，已修复并独立复看无新阻断；搜索 API 跨日期与游标越过后绑定新 MP4 的合成测试已通过。用户浏览器、真实图库历史修正数量及剩余数量、真实模型/向量文件、真实进程重启、大图库体验以及上述基线扫描失败 PENDING；应用上下文重建与合成数据测试不替代这些验收。任务不标 PASS。
