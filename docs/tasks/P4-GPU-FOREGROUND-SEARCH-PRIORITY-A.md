# P4-GPU-FOREGROUND-SEARCH-PRIORITY-A

- 状态：SCOPED IMPLEMENTATION / SOL HIGH REVIEW COMPLETE；用户确认实施，不提交、不推送。
- 基线：origin/master `ba832511e251489e3985c319cb8d01bad90058c1`；保留其他任务的未提交修改。
- 目标：前台优先、语义/人脸每个 GPU 任务领取前取槽并在提交后释放；锁外发布和关联。保持候选模型独占协议、任务/租约/outbox、设备与 Worker 生命周期。
- 必读：V3.1 §2.2、§2.4、§3.2、§3.4；V3.0 资源与任务恢复相关章节；直接调用链和测试。用户提供的任务说明为实施契约。

## 性能设计与验收

- 链路与风险：建库期间单图推理与前台搜索争用；锁范围和等待可能阻塞后台或租约恢复。
- 做法与边界：PERF-BOUNDED；沿用既有等待预算，单任务 claim 前取槽，锁外按等待需要批量 drain，保持任务状态和索引结果；不新增规模或延迟承诺。
- 验证与停止：线程及跨进程优先级、取消/异常、语义 outbox、人脸关联、OCR、暂停恢复和 Worker 生命周期定向验证；若需要更改 schema/任务协议或无法安全拆分则停止。

## 当前验收

模型不可用时分类前先做可用性预检，原 3 项基线失败已通过且保留原记录；预检不占槽进行分类、暂停时安全释放 Worker。最终语义受影响组合 186/186、直接消费者 175/175、身份及恢复组合 33/33，另有跨线程异常释放 1/1；组合有重叠，不相加。Ruff、Python 编译、diff-check 通过。详情见[报告](../reports/P4-GPU-FOREGROUND-SEARCH-PRIORITY-A.md)。人脸显式 CPU 不取队列级 GPU 槽，语义 CPU 因共享 Worker 生命周期保守持槽。

用户指定 Sol High 独立复核；两种原暂缓交错现已修复并经 Sol High 复看，搜索/建库/恢复组合 154/154。历史死锁专项 102 passed / 6 skipped。真实 GPU、真实图库未验；按用户要求不做全量、1+2+20 或安装包。真实 GPU 和规模未作验收结论。

复现：`.venv\Scripts\python.exe -m pytest -q <tests> --junitxml=test-results/P4-GPU-FOREGROUND-SEARCH-PRIORITY-A/<run>.xml --basetemp=.pytest-tmp/<run>`；测试集：语义 `tests/unit/test_p4_02o_semantic_build.py tests/unit/test_p4_embedding_provider.py tests/unit/test_p4_embedding_default_build.py tests/unit/test_embedding_management_coordination.py tests/unit/test_p4_candidate_resource_waits.py tests/integration/test_p4_embedding_provider_flow.py tests/integration/test_p4_02y_library_refresh.py tests/unit/test_refresh_pause.py`；消费者测试及具体结果在原始 JUnit。环境设 `PYTHONPATH` 为项目根及 src、`UV_CACHE_DIR=.uv-cache`。

## 复核及历史死锁专项

独立 Sol High 复核发现的常见路径竞态已修并复看；此前暂缓的两种低概率交错已修并复看，详情见报告。历史 A0 查询池源码未改，A0/模型锁/Worker 关闭等定向 102 passed / 6 skipped；真实 GPU 和长时并发未验。
