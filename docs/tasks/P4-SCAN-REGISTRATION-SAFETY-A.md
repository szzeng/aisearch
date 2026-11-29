# P4-SCAN-REGISTRATION-SAFETY-A

状态：**STOPPED / VALIDATION PENDING**（2026-11-29）。基线 `4b259ae`；仅处理独立 `POST /sources/{source_id}/scan`，不改变 `/library/refresh` 的完整建库入口或已完成来源登记。前序证据：[任务卡](P4-FOREGROUND-SOURCE-REGISTRATION-A.md)、[报告](../reports/P4-FOREGROUND-SOURCE-REGISTRATION-A.md)。

## 设计与范围

先在隔离合成环境重现前次 BLOCKED 旧快照导致重复执行，再在既有前台写 Worker 内登记并将明确 source/scan/job 交给 ScanRunner。Runner 以轻量活动代次判别延迟交接，不凭旧数据库快照创建 replay；事务内仍核验持久身份及 lease。HTTP 取消后写入和交接不依赖 coroutine，关闭失败返回可重试 503、保留持久任务待新请求恢复。CLI、LibraryRefresher、现有重试、退避和 lease 保持兼容。禁止在 Runner 锁内等待 SQLite；不新增 Worker、数据库表、全局锁、预留令牌，不改通用关闭/lease、来源删除或其他功能。

## 性能设计与验收

- 链路与风险：扫描登记等待 SQLite writer 会阻塞 API；重复任务及错误交接可能增加无谓扫描或丢失执行意图。
- 做法与边界：复用 1 执行 + 4 等待的前台写队列及单扫描线程，代次只在短锁内读写，数据库登记与扫描工作不在锁内；沿用既有预算，不声明容量或延迟 SLA。
- 验证与停止：合成持锁、BLOCKED 旧请求在执行中/结束后交接、新任务和新重试、有效 lease、刷新竞争、取消及关闭/lease，加受影响 B/D 回归；若必须大规模重构则停止并报告替代方案，不做规模性能承诺。

## 验证和审查计划

依据 V3.1 §2.4、§3.2/3.4 和 `docs/testing.md`：选择 scanner、API、refresher、生命周期、Worker、A0/B1 直接消费者与故障测试，JUnit 和实际退出码；Ruff、compileall、diff-check。无依赖、schema、迁移、广泛合流或发布触发全仓回归。任务触及身份、事务和恢复，须独立 DS-H 全受影响面工程复核；未完成不能 PASS。原始失败和中间证据保留 `test-results/`；不访问真实图库或模型，不发布。报告：[P4-SCAN-REGISTRATION-SAFETY-A](../reports/P4-SCAN-REGISTRATION-SAFETY-A.md)。

## 结果与停止原因

上次候选在隔离工作树中再次复现旧 BLOCKED 请求导致同一 scan 两次执行（`test-results/scan-safety-reproduction.xml`，1 failed，退出 1）。试验采用 API 受理时捕获 Runner 活动态与有界代次；原失败场景和交接延迟到执行结束的合成测试通过。

独立走查进一步指出刷新不在 Runner 代次内；合成测试复现 `LibraryRefresher` 把同一持久任务从 BLOCKED 领取、再次 BLOCKED，延迟的独立扫描请求随后又执行该任务。`test-results/scan-safety-aba.xml` 1 passed / 1 failed；完整候选 `test-results/scan-safety-target2.xml` 15 passed / 1 failed，退出均为 1。SQLite 原有有效 lease 防止同时领取，但不能仅由 BLOCKED 状态识别两次顺序活动。候选未完成本卡身份和重复执行要求，已撤回产品代码与未通过的实验测试；不标 PASS。候选 diff 及全部实验测试保留在 `test-results/scan-safety-candidate.patch`、`test-results/scan-safety-candidate-tests.py`、`test-results/scan-safety-experiment.py`；旧失败测试尚未纳入正式测试套件，是明确未完成项。

独立扫描仍在前端来源详情的“更多操作 → 完整校验扫描”；“开始/继续建库”及“同步变化”通过 `/library/refresh`，两者不能视为同一功能。较简单的临时选择是维持现有独立扫描及其已知前台阻塞，日常建库使用既有刷新入口；不能以刷新替代完整校验或擅自删除接口。若继续本任务，需要先明确并验证刷新与 Runner 的跨执行身份/同步方案，避免为了此低频入口扩展通用调度与关闭体系。独立代码走查已指出具体时序；必需 DS-H 全受影响面工程审查尚未完成。

## 2026-11-29 统一执行入口设计研究

保持 **STOPPED**；只读研究实际 Runner、刷新 pipeline、scanner、CLI 和 ADR-0002。现有 Runner 只传 source、仅返回 bool；刷新自身线程直接执行 FAST 并消费 outcome 增量、计数、进度和错误。统一所有权需要明确任务/模式与结果交付、跨线程等待、取消及关闭等协议；FAST 不能满足 FULL 的完整校验。统一可能在范围内成立，但并非局部替换，CLI/其他进程仍依赖数据库身份及 lease。

个人项目当前选择：暂缓此改造，保留独立完整校验和已知低频阻塞风险；日常完整建库/刷新沿用 `/library/refresh`，不把它等同于 FULL 校验。若实际使用证据表明值得处理，先设计并审查最小统一执行契约，涵盖冲突反馈、同身份合并、BLOCKED 周期、outcome/delta/进度、取消/关闭和恢复，再决定是否实施；不得以本研究标记原任务 PASS。比较及下一步边界详见[原报告](../reports/P4-SCAN-REGISTRATION-SAFETY-A.md)。
