# P4-BUILD-REDUNDANT-WORK-A 执行报告

状态：IMPLEMENTED / VALIDATION PENDING。基线 `6ce7e53141f3fe8205433cc063c12921b43074f3`；用户自行验收真实图库和浏览器，尚无结果。不提交、推送或发布。

## 原因与修改

建库 `_drain_scope()` 按页调用 `_taken_time_stage()`，原 `taken_time_targets()` 无论指定什么 ID，先读取所有资产及位置并在 Python 分组后过滤，少量日常同步也走同一候选查询。现在 SQL 对去重后的可绑定 ID 使用有界 `IN`，每批最多 900，空列表和超出 SQLite 整数范围的纯 ID 列表不查库；未指定 ID 仍沿用全库/原来源查询。来源与 ID 共同指定时用候选资产的 `EXISTS` 保持交集，不限制外层 LEFT JOIN 的位置。多批次使用单个短期读快照，避免跨批观察到不同的数据库状态，在摘要和入队前释放。

位置 ID、availability（含 MISSING）、size、mtime_ns、SHA256 及位置顺序均保留，包含无位置资产和跨来源的全部位置；摘要、任务身份、处理和恢复规则不变。全局排序与 limit 在合并后执行。5000 ID 为 6 次查询，无逐资产查询。原实现和新实现对照覆盖版本一致性、无位置、多位置、源交集、负数/零 limit、重复和不存在 ID；WAL 交错写入测试覆盖跨批同一快照。建库分页集成测试核对每页 SQL 返回资产仅来自该页。

## 合成对照

使用同一内存数据库，20,000 个资产、20,000 条位置，选取 3 个资产（其中一项有两个位置），Windows 11、Python 3.12.10、SQLite 3.49.1；串行各三次，未清系统缓存，不代表真实图库或整体建库速度。

| 指标 | 旧实现 | 新实现 |
|---|---:|---:|
| SQL 返回资产 / 位置行 | 20,000 / 20,000 | 3 / 4 |
| Python 临时分组资产 / 位置行 | 20,000 / 20,000 | 3 / 4 |
| SQL 调用次数 | 1 | 1 |
| 查询及分组耗时中位数 | 26.219 ms | 0.037 ms |

这些是 SQLite 返回给 Python 的行数，不是底层磁盘页或物理读取次数。执行计划显示按资产主键和 `idx_file_locations_asset` 检索，LEFT JOIN 保留；3 个样本仅为局部观察，不承诺固定加速比例。结果及 input_revision 完全一致。原始样本：`test-results/P4-BUILD-REDUNDANT-WORK-A/comparison.json`；重现：`.venv\Scripts\python.exe tools/diagnostics/p4_build_redundant_work.py`。

## 其他阶段

GPS 和 resolver 使用指定 ID 的哈希查询；缩略图的媒体选择、face_targets、ocr_targets 均按候选 ID 过滤。部分独立 backlog 查找有自身的有界范围；resolver 既有逐候选事实读取不是本次全库物化问题，未改动。未发现明确需要顺带修复的同类问题。

## 验证与审查

- 最终受影响组合 286 passed，0 failed，0 skipped，退出码 0；JUnit `test-results/P4-BUILD-REDUNDANT-WORK-A/tests-3.xml`。覆盖新增候选测试、拍摄时间单元、建库/暂停恢复、时间提取、故障恢复、API、HEIC。命令：

  `.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_build_redundant_work.py tests/unit/test_p4_taken_time.py tests/integration/test_p4_02y_i_source_build.py tests/integration/test_p4_taken_time_faults.py tests/integration/test_p4_taken_time_extract.py tests/integration/test_p4_taken_time_api.py tests/integration/test_p4_heic_pipeline.py --basetemp=.pytest-tmp/p4-build-redundant-3 --junitxml=test-results/P4-BUILD-REDUNDANT-WORK-A/tests-3.xml`

- Ruff 和 `git diff --check` 通过。中间测试 `tests-1.xml`、`tests-2.xml` 通过但早于最终快照修复，不作为最终代码证据。中间导入顺序检查提示已修正。
- 独立 `gpt-6.2-sol / low` 只读主审发现越界 ID、仅来源查询访问计划及多批快照三处问题；修复后独立复看通过。审查者未独立运行 pytest。
- 这是限定受影响面的查询与恢复验证；无依赖、schema、迁移或广泛合流变更，未触发完整回归。未做 30 万、真实图库、真实后台与前台争用或浏览器验收；自动化暂停/继续与搜索覆盖不能代替用户实际体验。

## 待用户验收

在真实使用中继续较大图库建库、少量新增后日常同步、暂停继续，并同时浏览、打开查看器及搜索，检查拍摄时间。无需重新建库。结果尚未反馈，因此任务不标记 PASS。
