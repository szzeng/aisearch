# P4-AUTO-TAGS-B · 标签数据与人工保护

2026-12-31 · [任务卡](../tasks/P4-AUTO-TAGS-B.md) · [设计 §7](../plans/P4-AUTO-TAGS.md#data) · 基线 `f79708cf`。**B 范围完成，定向 297 项通过。全量仍有 3 项已在基线复现的失败。** 本次只用隔离合成库。没有启动用户相册或访问真实图库、向量、缩略图、原图。自动识别保持关闭。

## 交付与边界

- [0055](../../src/photo_search/catalog/migrations/0055_auto_tags.sql) 保留既有迁移。新增 `tags`、`asset_tags`、`tag_library_identity`、`tag_requests`、`tag_rules`、`tag_rule_packages`、`tag_batches` 和 `tag_coverage`。初始化库标识与 [10 类 65 项](../plans/P4-AUTO-TAGS-ZH-V3.md)，没有规则、阈值、逐图回填或自动任务。旧库以后由新版打开时按既有流程备份并升级，旧程序拒绝 Schema 55。回退用升级前备份。
- [内部接口](../../src/photo_search/tags/__init__.py)支持个人标签新建、改名、停用和恢复，人工加入、排除、恢复自动，查看定义、人工决定、有效成员与覆盖。按库和资产身份绑定，重放校验请求内容。每次一个主题、最多 100 张，单写事务检查可见性、清理屏障和预期版本，冲突全退。同名系统与个人标签分开，停用保留引用。备份恢复沿用原逻辑库标识。
- 同一资产只计一次。人工决定优先，机器候选仅接受当前发布规则、定义、规则包、活跃索引、已确认图像向量及其输入一致的记录。完成但零命中与缺失、失败、过期分开。切换索引后旧失败也标过期。识别任务和规则发布留给 C，涉及 OCR 或视频时须增加对应输入校验。页面、API、搜索和合集尚未接入，A 多库质量评测继续暂停。
- [清理](../../src/photo_search/library_retention.py)两种策略在预检与最终事务保护人工加入、排除、个人关联和手工封面，停用仍保护。允许清机器记录并级联覆盖。晚到排除和未知级联引用均阻止清理。地点包兼容审查至 55，保留 56 拒绝测试。打包脚本按源码版本和迁移文件集合校验，未改冒烟门槛。

## 4 个失败的对照

基线从 Git 单独导出原代码和原测试。先核验 Python 实际导入路径及 Schema 54，再运行同样四个节点。JUnit `tags-b-baseline.xml` 1 通过、3 失败，退出 1。最终工作区同四项 `tags-b-four-final.xml` 同样 1 通过、3 失败，退出 1。未改动三项旧失败涉及的业务或测试。

| 测试文件与节点 | Schema 54 | B 初次完整运行 | 处理 |
|---|---|---|---|
| test_p2_scheduler_recovery · test_v1_upgrade_preserves_every_existing_row_and_writes_a_backup | 通过 | 严格表集合多出新增表 | 已将 8 表补入 V6_TABLES，保留精确比较、旧行及备份断言。定向复测通过 |
| test_personal_album_b_memory_actions · test_memory_card_actions_keep_server_scope_and_stale_guard | 缺少 memoriesSectionDay，setAttribute 访问失败 | 相同 | 旧问题，保留 |
| test_p2_acceptance_search · test_add_rename_move_and_delete_stay_consistent_with_search | filter_revision 实际 6，预期 4 + 1 | 相同 | 旧问题，保留 |
| test_p4_embedding_provider_flow · test_candidate_rechecks_scope_when_scan_restores_a_skipped_position | 实际 FAILED，预期 PAUSED | 相同 | 旧问题，保留 |

## 验证与独立复核

- 迁移语义变化触发完整 unit + integration。最初一次因迁移仍在调整中止，退出 -1，无 JUnit。随后 `tags-b-full2.xml` 为开发中的 5,683 通过、4 失败、51 跳过，退出 1。修表清单后 `tags-b-focused3.xml` 13 通过、3 项基线失败。各轮分别记录，不累加。
- 最终定向 `tags-b-affected.xml` 297 通过，无失败、错误或跳过，退出 0。包括建新库、冻结 54 旧库升级、注入失败回滚、备份一致性、旧程序拒绝、双连接并发冲突、重放、可见性、同路径换内容、清理与停机备份恢复。Ruff 通过。
- 最终完整运行 `tags-b-finalfull.xml` 共 5,747 项，5,693 通过、3 失败、51 跳过、0 错误，退出 1。核对节点后，297 项定向测试全部在最终完整运行中通过，失败集合与 Schema 54 四项复测的失败集合相同。B 的验收项已通过，全仓回归仍未全绿。
- 独立 Sol / low 复核提出关联身份可变、反向索引、旧批遍历及旧世代失败状态问题。已补数据库约束、索引和统一判定，复看未发现代码阻断。复核者也核对了上述四项归因和定向 JUnit。
- 查询计划确认按主题、来源、批次和资产游标定位，反向按本页资产及启用规则取当前结果。2,000 个历史批次、当前空批夹具在每条查询 2,000 步 SQLite 进度检查前返回。另以合成库逐项比对 v3 编号、名称、分类和次序，模拟新增第 66 个系统主题和改名，500 张个人标签成员分 10 页取回无漏重，原排除未变。该检查只验证存储和查询，未验证自动补算。
- 未做真实库升级、模型质量、真实 GPU、标签 30 万容量、Windows 打包或发行验收。没有产品界面改动。

## 复现

在仓库根使用 Python 3.12.10 及现有 uv 环境。原始日志、JUnit 和辅助检查脚本留在本机忽略目录 `test-results/`。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$affected = "tests/unit/test_auto_tags_data.py tests/integration/test_auto_tags_protection.py tests/unit/test_catalog_migrations.py tests/integration/test_p2_scheduler_recovery.py tests/integration/test_place_dataset_schema17.py tests/integration/test_p4_library_retention.py tests/integration/test_p4_retention_associated_cleanup.py tests/integration/test_p4_05_backup_restore.py tests/unit/test_p4_05_backup_restore.py tests/unit/test_release_windows.py".Split(" ")
uv run --no-sync python -m pytest -q @affected --basetemp=.pytest-tmp/tags-b-affected --junitxml=test-results/tags-b-affected.xml --durations=12
uv run --no-sync python -m pytest -q tests/unit tests/integration --basetemp=.pytest-tmp/tags-b-finalfull --junitxml=test-results/tags-b-finalfull.xml --durations=12
```

复核基线可用 `git archive --format=tar -o .tmp/tags-b-base.tar f79708cf src tests tools pyproject.toml`，解到项目 `.tmp` 下独立空目录，切至该目录并将 PYTHONPATH 设为导出目录的 src 和 tests。使用项目原虚拟环境解释器和独立 basetemp，按上表逐个指定原节点，输出单独 JUnit。
