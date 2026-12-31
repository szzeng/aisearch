# P4-AUTO-TAGS-C1 · 首次整理与规则重算

2026-12-31 · 基线 `ff47b575` · [任务卡](../tasks/P4-AUTO-TAGS-C1.md) · [方案 §8](../plans/P4-AUTO-TAGS.md#data)

**C1 范围完成，采用完整回归加增量验证。全仓仍有 3 项基线失败。** 正式打标保持关闭。没有读取用户图库、图片、缩略图或真实向量，没有下载或运行真实模型。没有改动相册界面、搜索、合集、启动调度或已有图库。

## 实现

- [Schema 56](../../src/photo_search/catalog/migrations/0056_tag_runs.sql)新增 `tag_runs`、`tag_run_rules`、`tag_text_cache`，维护单库唯一活动任务、可恢复进度、规则快照和文字向量。仅扩展机器插入守卫，允许已登记的暂存候选。旧 SQL 冻结。旧库以后由新版打开时按既有流程先备份再迁移，回退使用升级前备份。
- [TagRunner](../../src/photo_search/tags/runs.py) 绑定当前 Catalog 与库标识。`preview` 返回活跃千问空间、资产 ID 上界和批量上限。调用方用 `start(space, rules)` 显式选系统主题，传入完整文字、算法和对应空间的阈值。无变化返回空串，强制重跑可指定 `force`。只处理所选主题下全部可见照片，避免把部分照片结果当成全量发布。
- 复用同一执行器调用 `step`。每步推进一次文字准备、位置索引、照片计算或发布核对。`active/status/rule_status` 提供当前任务、阶段计数和单主题结果。等待时尊重 `run_after` 和前台让行，避免忙轮询。支持 `pause/resume/cancel/retry`。结束驱动时调用 `close`。新进程可按任务 ID 重建执行器，位置索引可重建，输入未变的已完成照片跳过。
- [计算层](../../src/photo_search/tags/scoring.py)按处理器、空间、维度和实际提示复用文字向量，变更算法或阈值可复用原始文本编码。每步最多准备 32 条，加载一次后逐条编码，后台模型槽非阻塞申请，检查前台意图和任务所有权，强制 GPU 策略。默认先归一化再合成均值原型，多视角最大值需显式指定。严格高于阈值才命中。未配置任何生产阈值，日出、日落在缺少方向证据时拒绝启动。
- Lance 只读。为避免缺少标量索引时反复扫表，分步只读资产 ID，每步最多 4,096 条，在库的 cache 下建立仅含 ID、行位置及重复数的临时 SQLite 文件。每次最多取 256 张向量，默认 128 张，按每步最多 2,048 条候选写入收缩。分组计算至多 32 个原型。物理版本变化时丢弃旧位置，不以物理行号做持久断点。仅验证已发布、已确认、输入身份匹配的照片向量。无原图、缩略图或模型重建回退。
- 执行器经 Catalog 短写事务领取并复核。模型、Lance 及打分均在写事务之外。命中和零命中、缺失、异常与进度一起提交。发布前分页复核当前可见范围，补迟到、重确认及新增照片。反复变动或租约过期达到上限后阻塞，待条件稳定显式重试。前台抢占让行不计作数据失败。
- 同一运行共用输入覆盖，每个 `(batch_id, tag_id)` 独立记录规则和失败。主题定义改变或某个原型无效时该主题保留旧指针，其他有效主题仍可发布。调用方须查看 `rule_errors`，单项失败修复后可单独再启动。共同输入缺失或损坏时整批不切换。人工决定始终优先。保留未被替换的旧主题，已取消或完全退役的任务可以显式分批 `prune`，不自动清理历史批次。

## 验收与复核

- 冻结 Schema 55 夹具核对旧人工排除、机器记录、库标识和发布指针。替换触发器后注入失败，验证原结构与数据回滚，再验证成功升级、升级前备份和旧版拒绝。地点兼容验证至 56，保留 57 拒绝。打包和冒烟脚本按源码版本及迁移集合核对，未放宽检查。
- 5,003 张合成照片使用真实 Lance 存储、模拟文字编码，34 条原型共用 20 次向量批读，逐项核对每张只读一次。稠密 5,001 张跨页无漏重，稀疏 2 张。9,000 行无索引样本验证位置分步准备和版本切换。另验独立扩词、阈值放宽、同名个人标签、并发人工排除、过期工作者、提交前退出、发布中失败、暂停备份恢复、异常向量和多页持续变动。
- Terra H 负责计算层和对应测试。独立 Sol / low 复核发现旧快照、无索引代价、规则失败隔离、持续写入和超时恢复问题。修复后追加有命中及无命中的定义变化、提示无效、连续位置重建及版本变化、暂停观察和重试测试，代码复看无剩余阻断。
- 最终定向 `tags-c1-close.xml` 共 388 项通过，退出 0。Ruff 和差异检查通过。各轮 JUnit、原始失败与日志保留在忽略目录 `test-results/`。首轮 `tags-c1-full` 在执行模块完成前收集失败，退出 2。第二轮 `tags-c1-full2` 因独审后调整未提交迁移而中止，退出 -1，无完整 JUnit。初始异常向量夹具改用可构造损坏数据的底层 Lance。定向 `focus2` 一条新增断言误把分数 0.6 的照片列为高于 0.75，改为严格匹配第 1、3 张后通过。
- 未验证真实千问权重、GPU、图库准确率、实际检索延迟、30 万容量或 Windows 发布包。强制杀进程可能留下该次临时位置目录，后续执行不会复用它。常规完成、暂停或异常时释放目录。没有自动上线、后台日常增量或 UI。A 多库评测继续暂停。

## 完整回归与增量对账

- Schema 56 定稿后运行 `tags-c1-finalfull.xml`，5,774 项中 5,718 通过、5 失败、51 跳过，退出 1。运行期间补充了规则隔离、重试边界和相关测试。迁移 SQL 未再变更，新增的 7 个节点和所有受影响消费者由后续定向覆盖。
- 两个新失败分别是发布回滚与并发人工纠错、扫描与发布前补差。它们在普通定向中通过，在应用共享租约时钟下可独立复现。主连接用模拟时间，另一连接的真实时间推高同库时间，导致模拟租约过期。仅修正合成夹具，让同库的所有连接共用时钟。保留原断言，`tags-c1-clock-before.xml` 2 失败、退出 1，`tags-c1-clock-after.xml` 相同模式下标签相关 45 项通过、退出 0。
- 隔离的 Schema 55 基线 `tags-c1-baseline.xml` 4 项中 1 通过、3 失败，退出 1。升级表清单通过，回忆卡片缺少测试元素、扫描后筛选版本 6 与预期 5 不符、候选索引恢复 FAILED 与预期 PAUSED 不符，均和本次全量一致。三个旧问题未改。
- 逐节点对账，以最终定向结果覆盖同名节点。共 5,727 通过、3 项基线失败、51 跳过。5,780 个收集节点另加 1 个模块级跳过，合计 5,781 条 JUnit 记录。跳过含缺少人脸、OCR 与其他模型权重共 47，另各 1 项为模块收集、符号链接权限、GPU 开关和外部地点包。收集只核对清单，不作为通过证据。

## 复现

仓库根目录，Python 3.12.10，现有 uv 环境。重跑请为每轮选独立的 JUnit 和临时路径。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$affected = "tests/integration/test_auto_tags_recovery.py tests/integration/test_auto_tags_runs.py tests/integration/test_auto_tags_vectors.py tests/unit/test_auto_tags_scoring.py tests/unit/test_auto_tags_data.py tests/integration/test_auto_tags_protection.py tests/unit/test_catalog_migrations.py tests/integration/test_p2_scheduler_recovery.py tests/integration/test_place_dataset_schema17.py tests/integration/test_p4_library_retention.py tests/integration/test_p4_retention_associated_cleanup.py tests/integration/test_p4_05_backup_restore.py tests/unit/test_p4_05_backup_restore.py tests/unit/test_release_windows.py tests/unit/test_auto_tags.py tests/unit/test_ocr_background_slot.py".Split(" ")
uv run --no-sync python -m pytest -q @affected --basetemp=.pytest-tmp/tags-c1-close --junitxml=test-results/tags-c1-close.xml --durations=12
uv run --no-sync python -m pytest -q tests/unit tests/integration --basetemp=.pytest-tmp/tags-c1-finalfull --junitxml=test-results/tags-c1-finalfull.xml --durations=12
$tags = $affected[0..5]
uv run --no-sync python -c "import pytest,sys; from photo_search.runtime.lease_owner import begin_app_lease_owner; begin_app_lease_owner('isolated-c1'); sys.exit(pytest.main(sys.argv[1:]))" -q @tags --basetemp=.pytest-tmp/tags-c1-clock-after --junitxml=test-results/tags-c1-clock-after.xml
```

基线复测沿用 [B 报告的隔离导出方法](P4-AUTO-TAGS-B.md)，改用 `ff47b575`、Schema 55 和 `tags-c1-baseline` 的独立目录及报告路径。
