# P4-BUILD-SEMANTIC-COUNT · 画面索引统计停顿

2027-01-02 · [任务卡](../tasks/P4-BUILD-SEMANTIC-COUNT.md) · 基线 `4de3aad7`。用户截图显示单来源扫描完成，线程存活，画面索引覆盖 21,085 / 23,761，待处理 0，失败或受阻 2,676。没有现场调用栈，不能认定唯一原因。隔离测试复现了无新编码任务时仍显示图片编码的批次收尾过程。

## 发现与修复

建库在编码前、每批结束和最终汇总时都要计算覆盖率，批次结束后至汇总完成前可长时间保留原活动。SQLite 3.49.1 在当前 Schema 上对每个资产按处理器遍历任务，重复工作随两边规模相乘。修改 `refresh/progress.py` 中的 `semantic_breakdown`，按来源内唯一资产关联规范文本 ID，对齐入队与选取的五字段唯一键。避免把 04、5other 之类的非规范 ID 计为其他资产。保留当前版本、处理器、世代、确认优先与多来源去重。确认项分支仍有遍历所选世代的成本。无任务写入或重试策略变更。

## 合成验证

| 资产数 | 原查询 | 修复后 | SQLite VM 步数约值（前 → 后） |
| ---: | ---: | ---: | ---: |
| 4,096 | 1.7424 秒 | 0.0182 秒 | 185,156,000 → 631,000 |
| 23,761 | 125.8921 秒 | 0.0712 秒 | 6,213,956,000 → 3,662,000 |

本机独立合成库、相同构造、单次 `_backlog_report`，前后结果完全一致。大样本与截图三个数量一致。仅测统计，计时可能受并行进程影响，不能推算实际建库耗时。原查询 256 → 1,024 资产回归失败（退出 1），修复后单来源、多来源及全库工作量都约增至 4 倍。新用例还验证共享照片、旧版本、其他处理器、受阻、待重试和确认优先。

Python 3.12.10。下列 CLI 组合 189 passed，退出 0，来源断连测试有一条既有 JUnit 属性兼容警告。Ruff 和差异检查通过。独立 gpt-6.2-sol / low 只读复核代码和定向证据，无阻断。未访问真实图库，未更新另一台电脑或验证真实失败原因，未打包。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONPATH="$PWD\tests;$PWD\src"
uv run --no-sync --frozen python -m pytest -q -o 'addopts=' --basetemp=.pytest-tmp/backlog-affected --junitxml=test-results/backlog-affected.xml tests/integration/test_semantic_backlog_cost.py tests/unit/test_build_status_accuracy.py tests/unit/test_refresh_progress_state.py tests/unit/test_p4_embedding_default_build.py tests/integration/test_p4_02y_i_source_build.py tests/integration/test_p4_02y_library_refresh.py tests/integration/test_p4_source_detail_stability.py tests/integration/test_classification_checkpoint_resume.py tests/integration/test_classification_progress.py tests/integration/test_p4_embedding_provider_flow.py::test_candidate_recovers_current_failures_across_batches_and_keeps_history
uv run --no-sync --frozen ruff check src/photo_search/refresh/progress.py tests/integration/test_semantic_backlog_cost.py
@'
from integration.test_semantic_backlog_cost import Catalog, _seed, _measure
from pathlib import Path
from tempfile import TemporaryDirectory
for n, k in [(4096, 3635), (23761, 21085)]:
    with TemporaryDirectory(dir=".pytest-tmp") as td, Catalog.open(data_root=Path(td).resolve()) as db:
        _seed(db, n, k)
        _measure(db, [17])
'@ | uv run --no-sync --frozen python -
```

本地原始证据在 `test-results/backlog-*`，含初次失败 XML、定向及组合 JUnit、退出码和两次执行计划。对照时使用相同测试助手与基线或修复后的统计模块。
