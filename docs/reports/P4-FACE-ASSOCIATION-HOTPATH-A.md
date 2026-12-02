# P4-FACE-ASSOCIATION-HOTPATH-A 执行报告

IMPLEMENTATION PARTIAL / VALIDATION PENDING，基线 `4666720`。候选行和排除人物的规范 ID 使用一次读取的人物重定向快照代替逐人 SQL；保持缺失、悬空、循环的原错误代码及细节。该快照按人物总数增长，规模和并发一致性仍需验证。

`pytest -q tests/unit/test_face_candidate_identity_batch.py tests/unit/test_p3_face_association.py tests/integration/test_p3_face_lifecycle.py --junitxml=test-results/face-hotpath-r1.xml --basetemp=.pytest-tmp/face-hotpath-r1`：19 passed、16 skipped，退出 0；跳过项不能计为通过。新测试对照单 ID 解析的合并、缺失和环错误，并检查批量读取仅一条 SQL。

候选向量改为只读 float32 视图，余弦仍使用原逐元素 Python 累加；字节值、相似度和损坏长度拒绝的定向对照以及归组单测 20/20（`face-hotpath-r2.xml`）。候选快照复用、人工控制范围和决策累计尚未实施。`reconcile` 结果由业务服务透传，不能假设决策字段只供内部使用；缓存必须覆盖发布与人工关系变化。仍需完整状态、故障、排序及并发验证与 DS-H 独立审查，不标 PASS。未访问真实图库。

人物详情、人工纠错生命周期与人物操作集成测试 `test_p4_person_detail_b.py test_p3_face_correction_lifecycle.py test_p3_person_operations.py`：48 passed，退出 0（`face-hotpath-r3.xml`）。

增加阈值、相近候选、低质量及同图占用的旧 tuple 与新 float32 表示决策对照，归组定向组合 23/23（`face-hotpath-r4.xml`）。

归组事务中的规范 ID 映射也改为批量读取。最初保留了旧代码对损坏映射的逐人回退（`face-hotpath-r5.xml` 71/71），但这与本计划“不能忽略缺失、循环或损坏关系”冲突；现改为拒绝损坏关系，不再将损坏人物当作自身。该变更仅针对损坏状态，必须作为语义变化接受独立审查。

发布候选时的单脸代表检查改为按该脸查询人工锁和排除，使用现有 face_id 索引；完整候选列表仍保留全局损坏关系检查。分块范围及全量结果过滤对照、人物状态组合 72/72（`face-hotpath-r6.xml`），退出 0。

补充事务内缺失人物拒绝与不修改人脸链接/队列的集成反例；最新人物单元与状态组合 73/73（`face-hotpath-r7.xml`），退出 0。候选缓存、发布失效和 DS-H 审查仍待完成。

2026-12-02 批次候选复用：相同 Catalog 连接通过 `total_changes` 检查本连接修改、`PRAGMA data_version` 检查其他连接提交，读取候选前后和取得写事务后均核对；仅本次事务没有决策且唯一变更为删除该资产队列行时保留快照。其他事务变化全部失效，持续竞争最多重试三次后保留队列并计 deferred。写事务取得前若状态变化，正常退出事务以保留 Catalog 可能执行的时钟回退恢复，再重试。

`face-snapshot-r6.xml` 人物归组、人工状态、暂停恢复及快照组合 104/104；`face-snapshot-r7.xml` 快照集成 10/10，覆盖同输入逐次读取对照、人物变更、外部提交、发布后下一资产实际归组、事务前竞态和持续竞争拒绝。`face-snapshot-r3.xml` 首次新增测试因夹具 INSERT 值数量错误失败，修正后 r4 8/8；上述 r7 在修复后通过。该缓存仅对无决策的资产复用，尚未证明正常有脸图库的收益，完整并发、规模内存及 DS-H 独立审查待完成。

内部建库和单脸后台任务使用只累计统计模式，避免逐资产明细跨批累积；`reconcile` 和公开 CLI/服务的默认行为仍返回原决策明细，内部模式保留空列表及相同统计。相同输入与完整明细模式对照统计、人物写入及候选读取次数。最新人物组合 105/105（`face-snapshot-r8.xml`），建库与暂停恢复组合 76/76（`face-refresh-r1.xml`），均退出 0；两组有重叠，不合计为单次运行。

合成局部资源观察：独立进程各一次，5000 个 512 维相同 float32 向量并计算前 100 个余弦，tuple 与只读视图的计算结果一致；开启 tracemalloc 下进程峰值工作集约 426.4→67.7 MiB，Python 分配峰值约 78.4→0.59 MiB。`test-results/face-candidate-memory-{tuple,float32}.json`；探针 `.tmp/face-candidate-memory-probe.py` 使用假向量、同机非配对单次运行，tracemalloc 自身开销明显，不代表真实图库或完整归组性能。

2026-12-02 后续：逐项余弦合成观察发现 NumPy 标量迭代比 tuple 慢；改用不可写的原生 float32 memoryview，继续对每一项执行原 Python 浮点乘加，不使用 NumPy 向量化或改变阈值。大端或 float 不是 4 字节时回退旧 tuple 解析，输入可变时复制以保持不可变。相同输入、阈值、人工状态、发布竞态及暂停组合 106/106（`face-memoryview-r1.xml`），追加可变输入/大端分支后定向 36/36（`face-memoryview-r2.xml`），均退出 0；Ruff 通过。单进程同机 30,000 次相同 512 维余弦观察：tuple 0.689 秒、NumPy 0.967 秒、memoryview 0.773 秒；只是小型热循环，不代表整库性能。另一次 5000 向量假数据峰值工作集约 68.8 MiB，原始记录 `test-results/face-candidate-memory-memoryview.json`，与此前 NumPy/tuple 观察非配对重复实验。DS-H 审查仍待完成。

补充固定随机种子、多人物的 512 维向量对照：逐个余弦值、最终归组决策和代表脸选择与原 tuple 路径完全一致；定向组合 37/37（`test-results/face-memoryview-r3.xml`），退出 0。首次静态检查提示新增 import 顺序，整理后复查通过。该合成对照不替代真实模型及独立审查。

2026-12-02 用户指定独立 GPT-6.2 Sol High 对四项优化及百度队列做受影响面复核，代替原路由；本次不是 DS-H。发现人物归组索引并发检查、详情迟到响应、地图真实等待量三项问题，修复后同一审查者复看无剩余已确认阻塞；RAW 释放顺序建议亦修复。 写事务内重新确认索引完整性；未就绪时不写归组、不删队列并计 deferred。对真实 SQLite 外部提交将索引设为 PENDING_REPAIR 的竞态做了测试；复修后人物受影响组合 109/109（`test-results/sol-face-final-r1.xml`）。

## 2026-12-03 审查要求确认

独立 Sol High 原复核及复看按用户 2026-12-03 授权满足原 DS-H 模型要求；此前提到 DS-H 待验的段落为历史状态。实际批次收益与尚未覆盖的故障验证不因模型替代而完成。

简短复测：Python 3.12.10、隔离合成数据，`python -m pytest -q tests/integration/test_face_candidate_snapshot.py tests/unit/test_face_candidate_identity_batch.py tests/unit/test_p3_face_association.py --junitxml=test-results/face-closeout-check.xml --basetemp=.pytest-tmp/face-closeout-check --durations=3`，38 passed、0 skipped、退出 0。原 `sol-face-final-r1.xml` 为 109/109，其中与本次 38 项重叠；相关人物实现和该三组测试自 `656a5c5` 未改，不能把两组简单相加，也不称当前版本全量通过。此次没有进行真实图库、真实模型或有脸批次性能测量。
