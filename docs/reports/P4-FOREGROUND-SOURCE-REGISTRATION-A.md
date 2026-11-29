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
