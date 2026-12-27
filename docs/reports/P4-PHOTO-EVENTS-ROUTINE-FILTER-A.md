# P4-PHOTO-EVENTS-ROUTINE-FILTER-A

状态：IMPLEMENTED / VALIDATION PENDING。用户负责浏览器与真实图库验收，不要求 30 万资产测试。最新用户决定：保留全部历史，取消原设计三年上限；每次仍向前整理 90 天。

## 目标与实现

- 沿用有界扫描和 v8 派生缓存，为每个已完成的 90 天窗口建立独立的常去地点、正反路线与候选质量判断。每天最多 24 个有覆盖误差上界的空间摘要、4 个路线片段；不足以安全压缩或路线比较达到 5000 次时保守保留。跨窗口候选整体保守保留。
- 过滤在事件去重前应用。GPS 不足或分散的弱候选进入恢复列表；常去地点活动的拍摄量明显增加、独立目的地及有可信空间聚集的特殊活动优先保护。多日活动和误判为旅行的重复通勤按日证据判断。
- 正常列表保留原有三类；页面提供默认折叠的“已过滤的日常候选”和恢复按钮。每窗口最多保存 200 个自动过滤候选，超出容量的候选保持可见；人工恢复和忽略使用 metadata，事务内互斥并以最后一次操作为准。列表、详情、成员、时间轴、人物和保存共同检查当前有效集合。
- 复用原扫描 SQL、工作区与修订身份、原子缓存及人工封面；v7 无法还原日常基线，首次使用 v8 需重新整理最近 90 天。完成窗口后丢弃不再需要的 GPS 日摘要，保留精简日事实和判断；未新增表、模型、后台线程或第二次扫描。
- 对恢复入口补充打包冒烟契约检查；此次未构建或运行 Windows 包。共用元数据查询读取人工决定，不引入逐照片 SQL。

## 验证

- 最终受影响回归：188 passed，0 failed/errors/skipped，退出码 0。JUnit：`test-results/photo-events-routine-final-3.xml`。覆盖地点和路线、部分日、特殊活动、窗口和缓存、恢复/忽略事务、成员/时间轴/人物/合集、UI 脚本及打包诊断单测。命令：

  `.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_events_routine.py tests/unit/test_photo_events_rules.py tests/unit/test_photo_events_accumulator.py tests/unit/test_photo_events_cache.py tests/unit/test_photo_events_service.py tests/unit/test_photo_events_scan.py tests/unit/test_photo_events_dedup.py tests/unit/test_photo_events_ui.py tests/unit/test_photo_events_manual.py tests/unit/test_photo_events_enrichment.py tests/integration/test_photo_events_api.py tests/integration/test_photo_events_enrichment.py tests/unit/test_packaged_startup_diagnostics.py --junitxml=test-results/photo-events-routine-final-3.xml --basetemp=.pytest-tmp/photo-events-routine-final-3`

- 独立 GPT-6.2-Sol / low 复核覆盖受影响链路，发现的部分日通勤、虚假旅行、新目的地、密度基线串用、恢复并发和缓存成本问题已修复并复看；其独立定向测试 `test-results/photo-events-routine-independent-final.xml` 为 87 passed，后续地点索引修正另行复看。中途失败 XML 均保留于 `test-results/`。
- 隔离合成诊断：90 天、每天 24 个轻微漂移 GPS 桶，一次基线计算约 26ms；仅为本机单次 CPU 观察，不代表真实图库、前台响应或容量结论。Ruff 与 `git diff --check` 通过。

## 未验与限制

- 用户浏览器、窄窗口、真实图库识别质量和实际交互仍待验；没有运行 30 万测试，未做完整 Windows 打包或发布验收。真实结果不能由合成数据推断。
- 保留全部历史指不再按三年截断，但现有缓存仍受 16 MiB 硬上限约束：达到上限时该批保存失败、保留上一批，继续尝试不能越过同一容量瓶颈。不能保证任意大历史均能整理完成；极端历史容量待实际证据或后续设计。
- 每日采样无法满足误差上界、路线预算耗尽、事件跨 90 天边界时保守保留；同日存在多段活动时原识别器仍选择已有的候选窗口，不承诺穷举每一段。自动规则无法理解生日等语义；恢复入口和人工决定是必要保障。

## 缓存上限初步测试（用户决定先测试现有功能）

未修改缓存实现。隔离合成事件摘要诊断：1 万条约 2.23 MiB，可保存和读取；10 万条约 24.76 MiB，现有 16 MiB 限制拒绝保存并报告容量过大。记录开启 tracemalloc，单次保存约 3.31 秒、追踪峰值约 49.5 MiB（不含追踪启动前已构造对象）；这些数字不是实际图库性能保证。`test-results/photo-events-cache-limit-check.xml` 为缓存原子写失败、上限、续扫和恢复等 7 项通过，退出码 0。

现有实现每批完整序列化缓存，展示路径也会复制、排序和渲染整个事件集合。去除容量检查本身不能保证内存或前台性能；若后续实施，应结合分段持久化、分页读取、原子发布与恢复进行设计和验证。用户现先行测试，新增实现暂缓。
