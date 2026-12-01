# P4-FOREGROUND-SOURCE-REGISTRATION-A 设计走查报告

日期：2026-11-29。状态：**STOPPED / DESIGN REVIEW / VALIDATION PENDING**。基线 HEAD `0cc29f1`；工作树在走查前干净。只阅读源码及既有设计记录，未修改产品代码、运行产品测试、访问真实图库或模型。

## 结论

当前方案未证明能同时保持来源登记的响应/事务语义，以及扫描任务身份交接和关闭安全。按任务停止条件暂停，不扩大到通用关闭、lease、数据库事务或来源删除的重构。以下为静态时序分析，不是动态故障复现，也不是对所有局部解法的穷尽证明。

- **来源登记与删除**：`src/photo_search/ingestion/service.py` 的 `register_source` 在写事务提交后调用 `get_source`；当前两条 API 路由的同步部分在同一事件循环串行。登记转移线程后，`DELETE /sources/{id}` 可在提交与读取之间执行，导致登记已提交但无法按原契约返回完整详情。该竞态已在前序设计审查记录，现有代码仍有该窗口。需要兼顾原事务边界、删除入口和非阻塞行为的具体方案；不能直接将方法移到 Worker 后视为契约不变。
- **登记、交接与关闭**：`PersonWriteWorker` 会排空已接受任务；`ApiContext.close` 即使该 Worker 超时仍继续关闭 Runner；`ScanRunner.close` 设置关闭并清空 pending。若在关停时登记尚未返回，简单 Future 回调会遇到已关闭的 Runner；即使提前交接，清空队列也可能丢掉执行意图。需要对预留受理、关闭、超时和回调线性化进行完整设计，并证明现有延迟清理和 lease 在所有活动资源退出前有效。不能把 callback 本身当作证明。
- **任务身份与既有入口**：`ScanRunner` 按 source 去重，而 `execute_scan` 开始时再次调用 `start_scan`；旧 scan 已终结但 Runner 尚未清 active 时，新 scan 可被按 source 误判为重复。需要指定并核对 scan_id/job_id，同时处理 `LibraryRefresher` 等入口与有效 lease、重试、恢复的竞争；本次尚无已验证的兼容实现。

上述关闭机制也有独立的既有风险：扫描完成回调可检查 `_closed` 后再创建 retention worker，可能与关停快照交错；当前没有将其认定为已复现或本任务必然需要修改通用生命周期，但不能用未经验证的关闭方案宣称 lease 安全。

## 验证与交付

本次未运行 pytest、Ruff 或 compileall；未声称功能、性能或独立审查通过。任务卡列出后续必需的合成并发、故障恢复和独立 DS-H 全受影响面审查。只有明确解决上述边界并在用户限定范围内验证后才能实施和验收；真实图库、规模、真实模型和发行验证不在本次范围。

## 2026-11-29 新方案走查

用户授权在原登记事务内读取响应快照，允许小范围增加写锁时长，提交成功后才返回；此举消除 API 删除介入提交后读取的空隙。路径/重叠校验和 counts 原口径保留，须测持锁成本与交错。扫描拟由写 Worker 同步登记与提交 Runner；关停交接失败明确 503 且持久任务可重试，Runner 队列丢弃时不假称已执行。执行必须校验三元身份与任务状态，保留现有领取和 lease 规则。实现及故障注入未完成前不作安全结论。

## 2026-11-29 实施与验证结果

**SOURCE IMPLEMENTED / SCAN STOPPED / VALIDATION PENDING**。实施基线 `c9803f7`。来源登记迁入现有单线程有界 Worker；`register_source` 在原写事务中调用原 `get_source`，保留统计口径，事务成功提交才返回。来源路径检查、事务内重叠复核和 HTTP 201 保留；读取异常会回滚。未更改通用生命周期或 lease，未访问真实图库或模型。

最终源码定向命令（PowerShell，设置 `UV_CACHE_DIR=.uv-cache`、`PYTHONPATH=$PWD;$PWD\src` 和隔离的 `PHOTO_SEARCH_DATA_ROOT`）：

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_source_registration_concurrency.py tests/integration/test_p4_foreground_catalog_write_lane.py tests/integration/test_api_sources_assets.py tests/integration/test_p4_person_write_worker.py tests/unit/test_catalog_worker_lock_order.py tests/unit/test_p4_build_stability_a2_lifecycle.py --junitxml=test-results/source-registration-source-final.xml --basetemp=.pytest-tmp/source-registration-source-final
```

结果 **54 passed，0 failed/skipped，退出 0**。覆盖合成外部写锁下 health/人物浏览响应、完整 counts、删除在提交后交错、详情读取失败回滚、共享队列满 503、HTTP 等待取消后登记完成、来源 API、B1、A0 与生命周期。初次 `source-registration-stage1.xml` 为 26 passed / 1 failed：测试误假定合成夹具只有 1 个 asset，实际为 2；按既有计数口径改为从夹具读取期望，后续 `source-registration-stage1-r3.xml` 35/35，最终完整受影响组合如上。

简单性能观察：`test-results/source-registration-lock-timing.py` 在独立数据库内放 50,000 条合成 assets，12 次新来源登记，从取得写事务至提交返回观测 0.615–3.075 ms；对应详情及 counts 单独观察 0.061–1.417 ms（`test-results/source-registration-timing.py`）。非配对基准，不证明真实图库规模或响应 SLA。静态检查 `ruff check src tests tools`、`compileall -q src tests` 和 `git diff --check` 通过。独立只读来源范围复核未发现具体阻断；强制独立 DS-H 全受影响面工程审查未完成，不能标整卡 PASS。

### 扫描候选停止及可复现反例

试验过 Worker 中提交 scan/job 与 Runner 三元身份交接、关闭 503 保留持久任务、终态拒绝和有效 lease 保护；候选定向测试 `source-scan-new8.xml` 13/13 仅覆盖当时所测时序。独立复核指出：第二次请求在任务仍为 BLOCKED 时获取状态快照并暂停；Runner 随后领取第一次重试；第二次依旧按旧快照安排 replay；第一次再次 BLOCKED 后 replay 再次执行同一任务。新增合成闸门实际复现同一 scan 执行 **2 次**，`test-results/source-scan-stale.xml` 1 failed、退出 1。

此结果不能通过已有通过测试覆盖。候选扫描实现及其实验测试已撤回，未更改现有扫描行为；候选差异、完整实验测试和失败 JUnit 保留在 `test-results/source-scan-candidate.patch`、`test-results/source-scan-candidate-tests.py` 和 `test-results/source-scan-stale.xml`，用于后续解决并重新纳入回归。另一次组合 `source-registration-final2.xml` 因候选继续修改而中断，不作通过结论。旧来源登记失败以修正后实际重跑关闭；扫描重复执行问题仍开放。原扫描登记仍可能阻塞 API，任何完整扫描验收和 DS-H 审查均 PENDING。

## 2026-11-29 独立只读工程复核（DS-H 门禁待完成）

基线 `e70a220`；`4b259ae` 至该 HEAD 的 `src/` 和 `tests/` 无差异。独立审查完整检查该提交的三个产品文件、两个测试文件及文档，顺着 Worker 白名单/分派、线程内创建与关闭 CatalogService、1+4 队列、Future 取消、ApiContext 停收/排空/延迟清理/数据根 lease、API 错误映射、来源路径和两次 overlap 检查、写事务内插入/详情/counts、提交/回滚及删除事务边界，并核对 A0/B1 测试证据。未发现具体 P0/P1/P2。满队列新增可重试 503 属于该任务明确范围。

原始 `test-results/source-registration-source-final.xml`：54 tests、0 failures/errors/skips；原执行的工具记录为退出 0，XML 本身不记录进程退出码。此前运行发生在工作树含候选变更期间，但最终代码和测试已在当时恢复；无逐文件运行哈希。本轮在干净 `e70a220` 源码下重跑同一报告所列组合，独立 JUnit `test-results/source-registration-review-repeat.xml`：54 passed / 0 failed / 0 skipped，实际退出 0，覆盖 7 个 A0 锁序场景和 B1 取消、正常/延迟关闭、子进程结束及 lease。两轮为独立记录，不累加为 108 个不同节点。未访问真实图库，50k 合成持锁观察不代表真实规模；冷服务启动恢复延迟时普通读取等待是旧有、范围外限制。

本轮只读工程复核无法确认审查模型为 DS-H，因此不是规定的 DS-H 全受影响面审查，不关闭该门禁；报告待手动选择 DS-H 的独立审查进一步核验，不将本次结果标成 SOURCE 最终 PASS。未修改产品代码。

## 2026-12-01 来源限定范围最终审查与用户验收

基线为远端 master `273821a6d75d04d6cc7db9deb487d6a2227d1ea3`，`4b259ae` 后 `src/` 和 `tests/` 无变化。最终独立只读全受影响面审查 **REVIEW PASS**，未发现具体 P0/P1/P2/P3 或阻断来源登记的实现问题。审查涵盖路由及白名单、线程自有连接、1 执行加 4 等待及 503、取消、关闭与 lease、事务内详情和 counts、路径及重叠复核、删除交错、回滚，以及 A0/B1 锁序和生命周期。未发现新锁序反转、连接跨线程使用或 lease 提前释放。

原始和前次独立 JUnit 均为 54 项零失败/跳过；本次以隔离合成数据再次运行同一组合，`test-results/source-registration-final-independent-review.xml` 54 passed、退出 0。XML 不记进程退出码；不将三轮重复的同一组合相加。未发现必须补充的最小测试。结论以实际覆盖和静态调用链为限，不证明所有时序安全；未访问真实图库、运行真实模型或构建发布包，50,000 合成资产观察不构成真实图库性能保证。

用户明确表示不再要求 DS-H，接受既有独立审查 PASS，来源登记正式通过限定范围验收。用户提出 Terra PASS 即可；审查会话模型身份未独立确认，不将该身份记作已验证事实。扫描登记仍为独立 STOPPED 任务，不纳入来源登记验收。上述历史 DS-H PENDING 记载保留当时状态，以本节用户决定为准。
