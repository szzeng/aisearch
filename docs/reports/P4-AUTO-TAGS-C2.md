# P4-AUTO-TAGS-C2 · 自动标签日常增量

2027-01-01 **C2 范围完成，保留 3 项历史失败**。基线 `66b74c80`，见[任务卡](../tasks/P4-AUTO-TAGS-C2.md)及[方案 §8](../plans/P4-AUTO-TAGS.md)。在项目内用合成 SQLite、合成千问格式向量和实际 Lance 引擎验证。未接入真实图库、照片、缩略图或模型权重。无页面、搜索协议、生产开关入口和默认阈值。A 多库评测仍暂停。

## 运行方式

- Schema 57 追加设置与租约、资产队列、逐主题 OCR 证据状态。普通库和升级库默认关闭，升级不回填照片。冻结 1–56。旧库升级前自动备份，版本回退须用旧备份。地点包格式不变，已同步 Schema 兼容上界及下一版本拒绝用例。打包脚本、冒烟工具使用动态版本和迁移清单，无需改验收口径。
- C1 先发布显式规则。内部通过 `IncrementalRunner.configure(enabled=True)` 启用，应用启动持有数据根目录锁后才为已启用库启动一个专用线程。进程内也可以显式驱动 `run_once()`。暂停保留通知，停用后重新启用按固定上界核对覆盖。正常重启续用原队列和进度。首次启用或切换索引可能检查全部资产的确认元数据，已有有效覆盖不重新计分。
- 单条和批量索引写入在 SQLite 确认事务内合并通知。OCR 和位置恢复也按资产合并。读算在写事务外，提交重核库标识、租约、通知令牌、规则、活动空间、可见性、确认版本和 OCR 快照。重放无重复，人工决定优先。失败事务回滚，单项失败前两次退避，第 3 次停放，新通知或显式 `retry(limit=...)` 唤醒。未确认向量等待正常索引通知。
- C1 与 C2 每库共用操作系统执行锁。无论令牌撤销、租约到期或回调重入，实际读算都须等上一批退出。手动任务暂停或阻断时允许补齐旧发布批次。前台优先，关停等待在途操作退出后释放数据根目录锁。
- 纯视觉规则不读取 OCR。资料规则取现有 OCR 搜索副本，词组按同一分词方式匹配。必需证据缺失或分词版本不兼容显示 `WAITING`，可选模式另需显式视觉阈值。改变或撤回证据即撤销依赖项可见性，同批其他视觉主题不重写。无向量不打标。

## 性能与故障验证

- 后台每次最多 32 张，工作间隔 0.1 秒，空闲等待 3 秒。空闲 SQL 跟踪和查询计划确认只探测状态及到期索引，不写目录、不读规则、资产、文字原型或向量。关闭状态不启动线程。真实应用生命周期测试在阻塞 Lance 读取时由前台读取成员并写入个人标签，随后后台完成，退出保留锁至工作结束。
- 正常路径按 ID 谓词延后取向量，多批规则共读。无索引或未索引尾部较大时，逐步建立可丢弃的 ID 定位表，工作期间复用，空闲清理。4,103 行无索引及 4,100 行未索引尾部均先处理 4,096 个 ID 后释放租约，下一步完成。补齐索引后验证查询计划包含 `ScalarIndexQuery`。此降级路径可能遍历整代的 ID 列，不代表固定物理 I/O 或大库时延保证。
- 真实 Lance 在写后、确认前中断，恢复后通知合并。故障覆盖含低 ID、离线后重现、切换世代、重复记录、单批文字缓存损坏、人工优先、发布中断、提交回滚、过期接管和备份恢复。增量与强制重算核对成员、零命中与覆盖状态。未验证 30 万容量、真实 GPU、真实相册效果或 Windows 打包发布。

## 编码和独立复核

两位 Terra / high 分别实现增量计算和 OCR 规则。主代理完成迁移、运行接入、合并和修复。独立 Sol / low 在合成库中复现了撤销令牌仍可重叠读算、重复行影响同批正常资产。已加执行锁和分步定位，补上前台中途让行、快照争用不消耗失败次数和暂停时旧规则补算。复看发现同批重入例外后已移除。恢复测试加强为租约到期时旧读未结束不可接管，旧结果拒绝后才允许新执行者推进，保留崩溃恢复断言。Sol / low 最终复看未发现剩余代码阻断，并核对了互斥恢复 25 项、OCR 7 项和最终定向 591 项的 JUnit。这些测试有重叠，不累加。

两组新测试初次收集的导入路径有误，改为包内导入。人工覆盖夹具改为读取已发布成员版本。按实际 OCR 分词格式新增中文测试，修复原先漏掉“门票”及把 artist 误当作 art 的问题。修复前单项失败保存在 `tags-c2-ocr-cn-before.xml`，修复后 7 项证据测试通过。各轮原始 JUnit 与日志留在忽略的 `test-results/`。

## 回归与证据

- 最终定向 `tags-c2-close.xml` 覆盖 34 个测试文件，591 项全部通过，退出 0。迁移包含新库、冻结 56 旧库保留人工排除与暂停进度、注入错误后回滚、升级备份与旧版拒绝。两项真实索引确认中断、应用生命周期、保留清理与打包契约均包含在内。Ruff 与差异检查通过。
- 旧版对照从 `git archive 66b74c80 src tests tools pyproject.toml` 解出至项目内隔离目录，核对模块实际加载路径及 Schema 56 后，以同一 Python 运行三项历史失败与一项升级对照。`tags-c2-baseline.xml` 为 1 通过、3 失败，退出 1。对照用例包括回忆卡片日标题、扫描搜索版本、恢复跳过位置时的候选索引，以及 v1 升级保留行与备份。
- 迁移触发完整 unit/integration。`tags-c2-full.xml` 记录 5,736 通过、3 失败、51 跳过，退出 1。三项失败与上述旧版对照逐项相同，分别为回忆卡片桩缺少 `setAttribute`、扫描后 `filter_revision` 为 6 而预期 5、恢复跳过位置后状态为 `FAILED` 而预期 `PAUSED`。本次未修改这些路径或降低原断言。
- 完整运行开始后补充了测试及独审修复。相同解释器和依赖下，用最终定向结果替换同名节点并补入 23 项，按 JUnit 类名和用例名与 `tags-c2-current.log` 的 5,812 个收集节点核对，无漏项，另有 1 个模块级跳过。**组合证据为 5,759 通过、3 项历史失败、51 跳过**，没有新增失败，自动标签用例均通过。单次完整运行与最终定向分开留存。跳过中 47 项依赖缺失权重，其余为模块收集、符号链接权限、GPU 开关和外部地点包。收集结果仅用于核对清单。

## 复现

Python 3.12.10，依赖不变，项目内临时目录。单独重跑时使用不同的临时子目录与 JUnit 名称。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8='1'
uv run --no-sync python -m pytest -q tests/unit tests/integration --basetemp=.pytest-tmp/tags-c2-full --junitxml=test-results/tags-c2-full.xml --durations=12
$affected = @(
    # tests/unit
    "tests/unit/test_auto_tags.py"
    "tests/unit/test_auto_tags_data.py"
    "tests/unit/test_auto_tags_scoring.py"
    "tests/unit/test_catalog_migrations.py"
    "tests/unit/test_ocr_background_slot.py"
    "tests/unit/test_p4_05_backup_restore.py"
    "tests/unit/test_p4_storage_ui.py"
    "tests/unit/test_photo_smart_collections.py"
    "tests/unit/test_place_cover_warmer.py"
    "tests/unit/test_release_windows.py"
    "tests/unit/test_workspace_maintenance.py"
    "tests/unit/test_workspaces.py"
    # tests/integration
    "tests/integration/test_auto_tags_evidence.py"
    "tests/integration/test_auto_tags_incremental.py"
    "tests/integration/test_auto_tags_incremental_guard.py"
    "tests/integration/test_auto_tags_lifecycle.py"
    "tests/integration/test_auto_tags_notifications.py"
    "tests/integration/test_auto_tags_protection.py"
    "tests/integration/test_auto_tags_recovery.py"
    "tests/integration/test_auto_tags_runs.py"
    "tests/integration/test_auto_tags_vectors.py"
    "tests/integration/test_map_engine_preferences_lifespan.py"
    "tests/integration/test_p2_index_submission.py"
    "tests/integration/test_p2_scheduler_recovery.py"
    "tests/integration/test_p4_05_backup_restore.py"
    "tests/integration/test_p4_foreground_catalog_write_lane.py"
    "tests/integration/test_p4_library_retention.py"
    "tests/integration/test_p4_perf_catalog_worker_lifecycle.py"
    "tests/integration/test_p4_person_write_worker.py"
    "tests/integration/test_p4_photo_memories_api.py"
    "tests/integration/test_p4_retention_associated_cleanup.py"
    "tests/integration/test_p4_storage_gc.py"
    "tests/integration/test_p4_storage_gc_b.py"
    "tests/integration/test_place_dataset_schema17.py"
)
uv run --no-sync python -m pytest -q @affected --basetemp=.pytest-tmp/tags-c2-close --junitxml=test-results/tags-c2-close.xml --durations=12
uv run --no-sync ruff check src/photo_search/tags src/photo_search/api/tag_incremental_worker.py tests/integration/test_auto_tags* tests/unit/test_auto_tags* (git diff --name-only -- "*.py")
git diff --check
```
