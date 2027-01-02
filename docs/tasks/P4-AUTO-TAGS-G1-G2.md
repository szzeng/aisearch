# P4-AUTO-TAGS-G1-G2 · 内置美女与 56 项试用识别

基线 40aa36ab。依[试用计划](../plans/P4-AUTO-TAGS-FIRST-BATCH.md)、[词库](../plans/P4-AUTO-TAGS-ZH-V3.md)、[证据](../reports/P4-AUTO-TAGS-V3-EVIDENCE.md)、[设计 §6～8](../plans/P4-AUTO-TAGS.md)、[迁移约定](../database-migrations.md)、V3.1 §3.2/3.4。按用户要求 Terra / high 分工编码，CLI 合成数据验证，独立 Sol / low 复核。不运行真实图库、模型或新增人工评测。自动识别保持关闭。

- G1 追加 Schema 58 登记 T161「美女」，保留同名个人标签、旧编号、人工决定、智能合集及开关，核对兼容与打包契约。
- G2 将 55 项及原词 T161 接入首次整理和增量识别。服务端显式试用，默认无批准规则，禁止自动启动或静默重算。日落需方向证据，复杂规则参考 V3-R2 和第三轮结论。骑行缺少历史混排绝对线，采用独立标明的试用线，待校准。沿用执行器严格大于的比较规则。不实施 G3 的单项管理 UI。

## 性能与验收

- 按[性能规范](../performance.md)与[模板](TASK-TEMPLATE.md)，首屏与关闭状态不加载模型或扫描图库。升级仅登记定义，不回填资产。
- 沿用 C1/C2 的分页、批次、前台优先和文本缓存。合批复用现有图像向量，辅助证据仅查当前页。不读取图片或为每个标签重新编码图片。
- 依[测试规范](../testing.md)做新库、冻结 57 升级、失败回滚、边界及两条执行链、默认关闭、兼容拒绝、旧结果保护、增量和资源复用检查。迁移触发完整 unit/integration，保留 JUnit，出现越库、误启用、丢人工状态或错误发布即停修。CLI 不代替视觉或真实设备性能验收。

## 2027-01-02 · 实施与复核结果

**G1、G2 已实施，CLI 范围验证及独立复核完成。** 不作为正式准确率或发布验收。未连接真实图库、读取原图或运行真实模型。未改应用默认开关。仅在可丢弃的测试进程和合成库中测试启停、重试及撤销。

- 两位 Terra / high 分别完成目录迁移和复合规则评分。主代理负责试用配方、证据读取与失效、管理入口、执行保护和端到端验证。迁移 1～57 未改，58 仅新增定义及触发器，不重排旧 ID。以 40aa36ab 的代码创建压缩合成夹具，验证新库重开、57 升级和备份、失败回滚、旧版拒绝及同名个人标签、人工决定、旧发布指针、智能合集和设置保留。地点包格式不变，兼容审查上限和动态打包契约检查已完成。
- [规则包](../plans/P4-AUTO-TAGS-FIRST-BATCH.md)绑定已交付清单的完整空间、处理器和维度。进程未显式提供试用包时无批准规则。首次整理和每日增量分别确认。关闭试用后重启不驱动已有试用任务，不清除已发布结果。T161 使用原词，不做人脸身份或偏好学习。日落同时依赖日轮、原词组和可信时段。人像只使用本页是否存在合格人脸，不读取人脸向量。
- 56 项共 211 个文本引用，去重后 187 个。每次至多 32 个新文本，使用缓存，向量按页合批。3 张合成照片的 56 项首次整理只读一批图片向量，旧 5,000 项以上的合批用例仍通过。证据变化只撤销对应资产和规则的有效凭据，关闭时也不显示过期结果。未测试实际 GPU 冷启动、真实识别质量或大库总耗时。
- 已核对 56 项模板与冻结材料。骑行 R2 仅保留两个分数余量的最小值。单用旧线加 0.05 对 4,329 个旧分数回放得到原 10 个候选，但不能复现新照片的双条件。复核后保留独立动作描述，采用旧分数 > 0.42617 且混排 > 0.37617 的**试用**规则，后者待校准。严格大于和历史含等号的差异见规则包。
- 首次 Sol / low 复核中断，所疑目录别名已核实由公共 SQL 提供，并加入真实进度查询断言。第二位独立 Sol / low 完成复核及修后复看。补齐时间版本失效保护、人脸与产物变化、后台工作线程运行和关闭试用后重启检查。单项编码失败原可误报整包发布，新增用例先复现，再改为试用整包阻断，保证旧 56 项指针不变，显式重试成功才发布。通用 C1 仍允许独立规则部分发布。最后复看未发现遗留阻断。

### 验证证据

Python 3.12.10，项目内 uv 环境。JUnit、日志均在忽略目录 `test-results/`。以下是分组基线加增量的组合证据。

| 检查 | 结果 |
|---|---|
| G1、首次评分集成 | 开发期间模块未落地导致首次收集失败，补跑 g1-target2 167 项、g1-browse 5 项通过。一次临时目录清理中止未生成 JUnit。增量评分测试桩入口失效，保留原入口后 g2-engine-final 31 项通过。 |
| 首轮全仓 | g12-full 退出 1。并行 pytest 清理共享临时目录，3,106 项 setup 报 WinError 3。该轮不计为通过证据。 |
| 分目录重跑 | g12-suite-0～3 分别为 unit 和按文件名排序后按下标模 3 分配的 integration。退出 0、0、1、1，合计 5,900 通过、2 失败、51 跳过，0 错误。 |
| 两项失败 | 在改动前 40aa36ab 的独立源码目录和 Schema 57 复跑，g12-baseline 退出 1，两处断言相同。扫描后筛选版本实际 6、期望 5，候选索引恢复实际 FAILED、期望 PAUSED。继续保留[历史问题](../development-status.md)，不修改无关实现。 |
| 修复与复核 | g12-affected-final 626 通过。g12-atomic-before 1 失败，g12-atomic-after 34 通过。最终 g12-closure 165 通过，三份成功记录去重 627 项。Ruff 与差异检查通过。 |
| 合并核对 | 以最终收集清单对照每个 JUnit 节点。5,960 个测试节点全部有运行记录，另有 1 个模块级跳过。合计 5,908 通过、2 个上述历史失败、51 跳过（含外部资源等前置条件）。未运行 Windows 打包或浏览器。 |

### 复跑方式

在仓库根目录执行。全仓可串行运行，分组时每个进程必须使用不同的临时子目录和 JUnit 路径。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$env:PYTHONPATH="$PWD\src;$PWD\tests;$PWD"
uv run --no-sync python -m pytest -q tests/unit tests/integration --basetemp=.pytest-tmp/g12-recheck --junitxml=test-results/g12-recheck.xml
$tests=@(Get-ChildItem tests/integration/test_auto_tags*.py,tests/integration/test_tag_*.py,tests/integration/test_album_tag_*.py,tests/unit/test_trial_scoring.py,tests/unit/test_auto_tags_g1_migration.py,tests/unit/test_auto_tags_data.py,tests/unit/test_auto_tags_scoring.py,tests/unit/test_tag*.py).FullName
uv run --no-sync python -m pytest -q @tests --basetemp=.pytest-tmp/g12-tags --junitxml=test-results/g12-tags.xml
```
