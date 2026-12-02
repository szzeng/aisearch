# P4-SQL-BOUNDED-RESULTS-A

状态：IMPLEMENTATION PARTIAL / VALIDATION PENDING（2026-12-02），基线 `4666720` 加前三项未提交修改。用户要求连续实施后集中验收。

## 范围与不变量

优化缺失文件 reconciliation 的总数/最多 4096 个资产样本，以及 embedding profile 覆盖和 artifact 检查的物化；不改 schema、图库身份、完整覆盖、文件校验、切换内二次验证及图库变化拒绝。扫描写事务必须原子，失败回滚，保留空资产和截断语义。

## 性能设计（PERF-BOUNDED）

- 链路与风险：缺失位置 N 和全图库覆盖检查会物化重复结果；流式处理须防止数据库内部 RETURNING 缓冲与计算重复，不能漏掉文件或资产。
- 做法与边界：同写事务中精确计数、有界非空 ID 样本及 UPDATE 数量核对；覆盖检查沿资产顺序增量计算摘要、逐行核验，沿用已有样本及 artifact 校验上限。
- 验证与停止：0/4096/超限、空 ID、事务回滚、并发变化拒绝、覆盖/损坏/未发布 artifact 和合成 RSS；DS-H 完整受影响面审查，未完成不得 PASS，不测 30 万或真实图库。

## 验证与审查

读 V3.0 SQLite 身份、扫描和索引激活条款、V3.1 §2.4/§3.2/§3.4、相关实现和测试。事务/发布行为按 B+D；无迁移或依赖变化，不自动触发全量，若协议语义改变则重判。报告 `docs/reports/P4-SQL-BOUNDED-RESULTS-A.md`。

## 当前结果

IMPLEMENTATION PARTIAL / VALIDATION PENDING：缺失 reconciliation 改为事务内精确计数、有界样本和 UPDATE 数量核对；profile 资产摘要与 artifact 读取流式处理。定向测试 40/40、新增测试 7/7、扫描链路 63/63；50,000 条合成 RSS 诊断已记录；真实隔离 artifact 文件故障和切换组合 33/33，完整故障/并发及独审待验。详见 [报告](../reports/P4-SQL-BOUNDED-RESULTS-A.md)。

## 用户指定复核（2026-12-02）

独立 GPT-6.2 Sol High 已复核受影响面并复看修复，无剩余已确认阻塞；这是用户指定的审查，不是 DS-H。任务的未实现内容与必需验收仍保持 PENDING，详见[报告](../reports/P4-SQL-BOUNDED-RESULTS-A.md)。
