# 人脸整理卡顿：实施与验证记录

状态：**IMPLEMENTED / VALIDATION PENDING**。轻量选组和单脸反馈已改；用户说明单脸确认卡顿只出现过一次，暂不继续该专项。浏览器由用户验证；极端单照片分组的额外读取边界见下，不能宣称原卡所有性能要求均已通过。

整组选择此前逐页读取完整卡片。现复用候选竞争与过滤条件、受控读线程及单一读取事务，按索引逐脸读取，最多返回 501 条唯一人脸并在超限时不返回部分选择；返回人脸 ID 与控制版本，批量写入仍重新校验。前端对请求和迟到响应做保护，保留原有选择，成功后一次更新；单脸写入等待提示、未知结果保留原请求及幂等重试，确认成功保留卡片与分组，折叠后刷新。若前 501 张均来自同一照片，为判断候选组是否仍有第二张照片，需在同一快照额外探测，极端情形下该探测可能扫描超过 501 条候选，不能声称该边界严格有界。未更改写事务和 schema。

隔离数据的一次观察（非跨机器保证）：30/100/500 张脸的旧分页分别 1/4/17 次，API 合计 7.65/33.11/191.94 ms；新接口各 1 次，14.17/13.86/15.67 ms。旧新顺序非交替、各一次；不含真实浏览器渲染。501 张脸返回超限且不返回部分结果；5,000 张候选的 SQLite 指令数低于一百万，重复候选链接不误计人脸。复现：`.venv/Scripts/python.exe -m pytest -q -s tests/integration/test_person_inbox_group_selection.py --junitxml=test-results/selection.xml --basetemp=.pytest-tmp/selection`。

隔离真实 API/Worker 写入一次观察：首次 38.43 ms（服务初始化 22.41 ms）、第二次 5.89 ms；10 万无关历史事件时查询计划为 `SCAN face_index_outbox`，该 SQL 39.35 ms、确认 API 46.05 ms；诊断用临时索引创建 252.70 ms，索引查询 0.057 ms；人为持锁 250 ms 后确认 342.56 ms 并成功。100/500 批次 API 31.86/117.26 ms，测试数据库此时带诊断临时索引，合成人脸无现有索引条目；不能推断真实大库吞吐。命令：`$env:PYTHONPATH="$PWD;$PWD\src"; .venv/Scripts/python.exe tools/benchmark_person_confirm_latency.py .tmp/NEW-UNUSED-PATH`。初始化在小夹具不明显，未改；历史扫描有规模风险但本次 10 万样本不足以解释用户的长等待，未引入迁移。队列、锁、事务及操作记录等细分占比，真实建库重叠、更多历史规模及索引写入成本仍待测。

复核修复后定向组合 `test-results/organize-latency-after-review.xml`：124 passed、0 skipped、退出 0；随后修改刷新成功清理和异常重试，对受影响 UI/选择增量重跑 8 passed（`test-results/organize-latency-review-final.xml`）。这是组合证据，不是最终全套一次通过。此前 UI 组合有两项失败：旧测试假定未知结果可直接重按、忽略组选取逐页；已更新为要求原请求重试与单次读取，重跑通过。复核修复中一次失败来自旧测试假定刷新失败后无需重试，已按新行为修正并重跑；原失败 XML 保留 `organize-latency-affected.xml`、`organize-latency-ui-rerun.xml`、`organize-latency-review-fixes2.xml`。API/页面入口新增后已检索相关冒烟与发布脚本，未发现对应直接引用；未执行打包。

独立复核实际使用 **gpt-6.2-sol / low**：指出选组迟到、合集提交竞态、响应体截断、SQL 提前物化、重复候选、单照片资格和刷新状态等问题；已修复并定向测试。

后续分段诊断：100 万条合成历史事件、真实 HTTP/Worker 单次观测，首次确认 180.95 ms，其中索引事件维护 166.18 ms、Worker 排队含初始化 9.50 ms、提交 2.31 ms；暖确认 169.91 ms。临时诊断索引建立 1.43 s，同数据暖确认 5.93 ms，持锁 250 ms 的确认 325.42 ms，锁等待 316.38 ms。该索引仅在隔离数据库运行中验证，没有纳入 schema；这些数据证明历史扫描成本随数据增长，不能证明用户那次偶发等待的原因。诊断首试在 Worker 初始化前临时加索引，被现有严格 schema 校验正确拒绝，调整为 Worker 初始化后临时加索引复测；未修改校验。100 万条 baseline 和索引对照的原始 JSON 位于 `test-results/person-breakdown-baseline-1m.json`、`test-results/person-breakdown-index-1m-b.json`；10 万条场景验证 Worker 排空后停止，结果在 `test-results/person-breakdown-shutdown-100k.json`。复现：`$env:PYTHONPATH="$PWD;$PWD\src"; .venv/Scripts/python.exe tools/benchmark_person_confirm_breakdown.py .tmp/NEW-UNUSED-PATH 1000000 baseline`，再用另一新目录及 `index`。

用户调整范围后新增真实 API 端到端测试：轻量选择后分别批量确认候选、指定其他人物、忽略/恢复和加入合集；版本冲突原子拒绝及幂等重放通过。另测请求失败、切相册/筛选、清除、重复点击和总选择超限时的状态；单照片超过 500 脸时的分组资格判断与并发写入处于同一快照。受影响组合 `test-results/organize-selection-final.xml`：**129 passed，0 skipped，退出 0**；包含现有合成建库与读取重叠及 Worker 测试，没证实真实图库/真实建库负载。最终独立复核发现延迟筛选、跨列表刷新状态、合集创建时选择及整卡选择竞态，修复后定向组合 `test-results/organize-review-fix-final2.xml` **31 passed**；随后资源缓存版本更新，相关 UI `test-results/organize-cache-final.xml` **4 passed**。两轮为组合证据，非最终版本单次全套。

复核者复看指出取消旧请求与创建期间筛选守卫的剩余缺口，已修并测试；复核者随后因工作区额度限制中断，最后修复尚未再次独立复看。仍待用户浏览器检验正常及已忽略分组的选择、超限、切筛选/清除后迟到响应、批量操作、连续确认、断网重试与折叠刷新；用户暂不继续单脸偶发卡顿专项，真实图库成因和实际建库写入竞争不作结论。此前 P4-PERSON-INBOX-PERF-A 的真实图库/退出验收仍未关闭。
