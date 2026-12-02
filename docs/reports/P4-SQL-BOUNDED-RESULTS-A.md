# P4-SQL-BOUNDED-RESULTS-A 执行报告

IMPLEMENTATION PARTIAL / VALIDATION PENDING，基线 `4666720`。扫描缺失位置改为同写事务内计数、有限非空 ID 样本、UPDATE 及行数核验，异常回滚 savepoint；原计数包含空资产 ID，样本截断按非空 ID 计。profile 当前资产摘要按原顺序流式累加，移除无调用者的 revision 字典，两个有序资产流合并进行文件分类；artifact 行逐条检查，保留校验上限及未发布记录。

`pytest -q tests/unit/test_sql_bounded_missing.py tests/unit/test_catalog_constraints.py tests/integration/test_p4_embedding_provider_flow.py --junitxml=test-results/sql-bounded-r2.xml --basetemp=.pytest-tmp/sql-bounded-r2`：40 passed，退出 0。`test_sql_bounded_selection.py test_sql_bounded_missing.py`：6 passed（`sql-bounded-r3.xml`）；包含 4096 边界、空 ID、更新失败回滚、摘要及图库变化分类。初次 `sql-bounded-r1.xml` 有 10 个 setup error：测试指定的隔离数据根未创建；创建后 r2 复跑通过。更宽扫描组合 r4 及扫描文件 r5 在长等待后被中断，不计结果，需完整复跑并核对慢锁测试。

并发、额外调用者、真实文件校验完整性、合成 RSS 和 DS-H 全受影响面独立审查仍待完成；不能 PASS。未访问真实图库、未改 schema 或依赖。

补跑扫描及快速扫描链路：63 passed、退出 0（`test-results/sql-bounded-scan-r6.xml`）；包含有意等待外部写锁的慢测试，前两次中断不计入通过。

补充独立 autocommit 及外部写入竞争测试：计数期间第二连接写入被锁拒绝，更新后事务提交；边界组合 7/7（`test-results/sql-bounded-r7.xml`）。该合成验证不代替完整并发和 RSS 验收。

本机局部诊断：50,000 条 SQLite 内存位置，原 RETURNING 与新计数/样本路径各独立进程运行两次，均计数 50,000、样本 4096；记录的第二轮峰值工作集约 44.8→22.9 MiB，Python tracemalloc 峰值约 6.55→0.59 MiB（`test-results/sql-bounded-memory-{old,new}.json`）。仅是本夹具观察，不作整体加速、稳定比例或容量保证。探针 `.tmp/sql-bounded-memory-probe.py` 依赖本机 Windows，非正式可复用基准。首次探针因 Windows HANDLE 类型未声明失败，修正后重跑。

2026-12-02 补充 artifact 校验：使用隔离目录中实际文件和真实 ArtifactStore，覆盖同长度内容损坏、文件缺失、越界路径、未发布记录及超过完整校验预算后的路径与大小检查；同时联跑 profile 切换和图库变化拒绝测试。`test_sql_bounded_selection.py test_sql_bounded_missing.py test_p4_embedding_provider_flow.py` 共 33/33（`test-results/sql-artifact-r1.xml`），退出 0，Ruff 和 diff-check 通过。这里只验证合成文件，不代替 DS-H 全受影响面审查。

2026-12-02 用户指定独立 GPT-6.2 Sol High 对四项优化及百度队列做受影响面复核，代替原路由；本次不是 DS-H。发现人物归组索引并发检查、详情迟到响应、地图真实等待量三项问题，修复后同一审查者复看无剩余已确认阻塞；RAW 释放顺序建议亦修复。 复核未发现已证实的新增 SQL 正确性阻断；流式游标在文件读取期间可能延长 WAL 快照，完整并发/实际 I/O 仍待验。复用既有 33/33 文件/切换与 63/63 扫描证据，未重复运行未变 SQL。
