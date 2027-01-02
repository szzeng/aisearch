# 大图库建库第一批优化

2027-01-02 · [任务卡](../tasks/P4-BUILD-FACE-INCREMENTAL.md) · 基线 `e1d4876e`。只改数据库查询与原图人脸归组的重复工作。独立 GPT-6.1 Terra / high 分别实现迁移和等价测试。按用户指示，主代理实现归组、补测并自行复核全部变更。

## 改动与复核

- Schema 59 仅新增两个人脸事件索引，分别支持按空间、人脸、世代取最大版本及按世代、时间、事件编号领取未完成任务。1–58 冻结。未改版本分配、事件顺序、模型、阈值、相似度、同图冲突、每人 32 选 8 和人工控制规则。地点包只更新审核版本上限，打包冒烟与发布脚本动态检查支持版本和迁移文件，未运行 Windows 打包。
- 相同自动建议保留版本和时间，分数或原因变化仍更新。原图归组在单轮内复用原候选查询和排序，只重选刚完成发布的人物。核对本连接写入量、外部提交版本、实际确认的人脸及合并关系。中断、额外发布、旧版结果被替换、关联到合并别名、人工变更或其他无法确认的写入均保守重读。每张照片仍在写事务内核实人工状态。无跨批常驻缓存。
- 对照逐张重读和批量处理的决定、分数、归属、建议和最终代表脸。覆盖超过代表池上限、同图双脸、低质量、人工指定、外部及本连接修改、合并、队列混入其他事件、暂停、重复建议及新代表脸影响下一张照片。原有混合队列用例由预期三次全读改为一次，另断言再次处理后整条建议含版本、时间完全一致。

## 隔离验证

- 旧代码生成的冻结 58 合成库包含人工指定、名字、控制版本和版本 2、7 两条事件。新建重开、升级备份、失败回滚均通过，旧版拒绝 59。升级后版本 7 能继续确认，人工数据保留。回退应使用升级前备份。另测 20,000 条混合历史的查询计划、工作量及跨世代优先顺序。
- 连续新增 12 张的基线全读 12 次，优化后 12 张和 128 张两组均只全读一次。4,683 张稳定无脸和已归组两种合成页均无新推理或重发。单人查询与完整结果筛选相同，4,683 个人物样本的查询约 90.1 万 → 2.2 万条 SQLite 指令。
- 补充串行对照使用相同构造的 4,683 条已归属人脸、500 人、23,761 条历史事件及 128 条待归组人脸。旧版全读 128 次，归组耗时 28.377 秒。新版全读 1 次，耗时 2.853 秒。两份决定与分数、4,811 条归属及 500 张代表脸标识对比完全相同。单次本机合成诊断，可能受其他测试影响。未计读图及模型执行，不能外推真实准确率或总耗时。原始对照见本地 `test-results/f59-compare.log`、`f59-batch-*.json` 和 `.tmp/f59-compare.py`。

## 测试与复跑

Python 3.12.10。索引迁移和版本变化触发完整 unit/integration。分 7 组运行，分别为 unit 和将 integration 的 test_*.py 文件按名称排序后以零基下标模 6 分组。JUnit 与退出记录在本地 `test-results/f59-all0..6`，退出分别为 0、0、1、0、1、0、0，共 5,944 通过、51 跳过、2 失败。最后补充发布防护与测试后定向 325 通过，退出 0。最终收集的 6,004 项均核对到运行记录，另有 1 个模块级跳过。按最终文件替换旧结果的组合证据为 **5,952 通过、51 跳过、2 历史失败**。跳过中 23 项缺人脸权重。Ruff、差异检查通过。

两项失败在 `e1d4876e` 独立导出源码和 Schema 58 上复现，退出 1，见 `f59-before.xml`。扫描后搜索筛选版本为 6、预期 5，画面候选恢复状态为 FAILED、预期 PAUSED。未修改无关行为或降低断言。首次混合用例暴露旧读取次数预期与合成低质向量仍能匹配，另有迁移夹具校验值和确认列名错误，均已修正重跑。保留原始记录，未声称全仓通过。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONPATH="$PWD\tests;$PWD\src"
$affected = 'tests/integration/test_face_incremental_equivalence.py tests/integration/test_build_face_replay.py tests/integration/test_face_candidate_snapshot.py tests/unit/test_face_outbox_59_migration.py tests/integration/test_p4_person_detail_b.py tests/integration/test_p4_person_regroup.py tests/integration/test_p4_person_rematch.py tests/integration/test_p4_person_match_b.py tests/integration/test_p4_person_source_detail.py tests/integration/test_p4_person_face_upgrade.py tests/integration/test_p4_source_build_pause_face.py tests/integration/test_face_resilience_recovery.py tests/integration/test_p4_video_person_face.py tests/unit/test_face_candidate_identity_batch.py tests/unit/test_auto_tags_g1_migration.py tests/integration/test_place_dataset_schema17.py tests/unit/test_catalog_migrations.py tests/unit/test_release_windows.py tests/unit/test_catalog_schema_cache.py'.Split(' ')
uv run --no-sync --frozen python -m pytest -q -o 'addopts=' --basetemp=.pytest-tmp/f59-check --junitxml=test-results/f59-check.xml @affected
uv run --no-sync --frozen python -m pytest -q -o 'addopts=' --basetemp=.pytest-tmp/f59-whole --junitxml=test-results/f59-whole.xml tests/unit tests/integration
```
