# P4-CATALOG-IO-PRIORITY-UNIFY-A1 执行报告

状态：IN PROGRESS / VALIDATION PENDING。基线 `259978d9570e246f53b722b4b03833606c1e034a`；与主任务联合收口；用户随后明确要求提交并推送，不发布。未访问真实图库或下载模型。

## 已确认及修改

- 搜索投影的外层暂停检查不能中断一轮内部多个写事务；增加事务之间的检查，停止时保留队列与 LAGGING，恢复后继续，关闭唤醒后不领取下一批。
- 语义 outbox 原先一次 drain 连续启动多个批次。增加批次外检查，暂停时未处理事件仍在持久队列；不拆分当前 LanceDB/SQLite 确认操作。真实隔离 SQLite/Lance 场景验证 1 个已确认、3 个待处理，恢复后 4 个均确认。
- 模型槽被占用时，原先暂停前的释放等待不能进入 PAUSED：受控替身场景原测试 1 秒期限失败；修改后相同期限内进入 PAUSED。槽空闲仍先安全释放；槽忙时保留原释放回调，暂停后恢复再释放，关闭时由既有取消及应用生命周期清理处理；已开始的释放失败不被当成槽竞争吞掉。此对照只反映受控模型槽，不代表真实 GPU 延迟。
- 暂停界面显示通用安全暂停点说明；用户暂停期间不再显示暗示自动继续的模型让步说明。浏览器由用户验收。
- 分类阶段已观察到暂停意图后，不再先将内存中待登记目标写入数据库；有界目标保留至恢复，关闭时仍持久登记。隔离实库测试持有外部写锁时仍到达 PAUSED，恢复后完成，关闭时已缓冲目标不丢失。
- SQLite 写锁合成测试确认暂停请求不依赖后台写事务完成；尚未消除普通 `BEGIN IMMEDIATE` 等待及其重试对到达暂停点的影响。投影沿用 100ms busy budget；其他普通写入仍有既有 5 秒 busy timeout 和 BEGIN 重试。不能将锁持有期间未到 PAUSED 误诊为死锁。

## 验证与失败记录

- `test-results/pause-a1-projection-final.xml`：投影及直接消费者 35 passed；受影响语义/outbox 与恢复组合见 `pause-a1-index-affected-rerun.xml`（147 passed，早于最后模型释放和检查点小修），最终刷新/暂停受影响组合 `pause-a1-refresh-final3.xml` 146 passed。
- 首次投影运行 `pause-a1-projection.xml` 的 7 个初始化错误来自测试用数据目录未创建；创建项目内隔离目录后 `pause-a1-projection-rerun.xml` 29 passed。
- `pause-a1-index-affected.xml` 中旧测试要求暂停前确认刚编码事件；任务明确允许持久 outbox 在恢复后确认，测试改为检查精确 PENDING 数、无虚假 CONFIRMED 和恢复后全部确认；`pause-a1-semantic-pause-rerun.xml` 通过。
- `pause-a1-classify-baseline.xml` 重现已收到暂停后仍登记新分类任务；`pause-a1-classify-lock.xml` 验证外部写锁下到达暂停并恢复，`pause-a1-classify-close.xml` 验证关闭时持久保存缓冲目标；满批竞态复现在 `pause-a1-classify-full-batch-baseline.xml`，随后在 `pause-a1-classify-full-batch-rerun.xml` 关闭。
- `pause-a1-model-baseline.xml` 重现模型槽争用时 1 秒内不能暂停；`pause-a1-model-lifecycle.xml` 31 passed（包含原有释放/分类恢复边界）；暂停后关闭、释放失败和释放等待取消另有定向 JUnit。
- `pause-a1-affected-final.xml` 195 项中 1 失败：测试替身的 checkpoint 不区分无暂停状态，后续改为仅在实际请求时调用并在 `pause-a1-reselection-rerun.xml` 关闭；最终受影响刷新组合 `pause-a1-refresh-final3.xml` 通过。
- 可复现：在仓库根目录使用 `.venv\Scripts\python.exe -m pytest -q`，测试模块及各轮 XML 文件名见上文；设置 `PYTHONPATH=$PWD;$PWD\src`、`PHOTO_SEARCH_DATA_ROOT=$PWD\.tmp\pause-a1\data`，使用唯一 `--junitxml=test-results/...xml` 与 `--basetemp=.pytest-tmp/...`。原始 XML 保留于忽略目录；不将多轮相加称为单次全量通过。

## 尚未完成

- 核实并修复确有影响的普通后台 SQLite 写锁准入/BEGIN 重试响应，同时保护已经持久化的任务、lease 与事务。现有通用写入协议不能简单改为无条件等待暂停或盲重试；进一步修改须先明确各调用链和安全边界。最小候选是仅在确认受影响的后台普通写入入口提供可中止的限时 BEGIN 准入，释放连接锁后检查暂停，再保留原总重试/失败及已进入事务、必要 lease/确认的语义；这需要独立故障/恢复验证，不是已实施的方案。
- 完成任务卡全部阶段、前台操作、快速暂停/恢复、诊断、正常建库开销及代表性暂停耗时的联合验证；小型测试不证明真实硬件表现。尤其未测真实模型、机械硬盘、真实图库。
- 用户自行完成真实应用浏览器验收；独立 Sol / low 子代理复核及复看已完成，不能将尚缺的验收标记 PASS。
- 历史 P4-SOURCE-BUILD-PAUSE-A 仅复用本次实测覆盖，真实硬件暂停时延仍未关闭；主任务真实环境和浏览器验收仍待完成。

## SQLite 续查与用户范围决定

- 基线 HEAD `328bb91989d7e3c131173d6685369dca9a6f21d2`；用户明确“如果要大改就不要做”。普通写入的 5 秒 SQLite busy timeout 与 BEGIN 重试位于公共 `Catalog.write`；扫描暂停前还需校验/续租，outbox 领取后必须继续确认或按原协议恢复。统一中断这些等待需要修改共享事务准入和多条租约/恢复调用链，因此不实施这一扩大改造。正常普通写入遇到外部锁时仍可能较久显示 PAUSING。
- 在不改变事务入口的范围内，补充投影 BUSY 拒绝后的暂停检查：有界写锁等待结束后，先在事务外响应已收到的暂停，再决定是否进入下一阶段。合成复现 `pause-a1-projection-refusal-baseline.xml` 失败；`pause-a1-projection-refusal-fixed.xml` 51 passed。正常 BEGIN、失败分类、写事务和 LAGGING 语义不变。
- 独立 `gpt-6.2-sol / low` 子代理审查完整本任务 diff、调用链及现有 JUnit：发现持续模型槽竞争时“继续→再次暂停”不能及时响应。`pause-a1-repause-review-baseline.xml` 复现失败，改为使用既有可暂停、可取消的模型槽等待；`pause-a1-repause-review-rerun.xml` 35 passed。子代理复看锁、退出及异常传播后未发现新阻断；空闲编码器暂停时暂存为卡面允许的延后释放，未发现泄漏证据。
- 用户负责浏览器验收。未实测真实图库、GPU、机械硬盘；普通 SQLite 写锁等待按用户指示保持现状，任务不可声称全部目标 PASS。

- 复核修复后的刷新、建库与暂停最终组合 `pause-a1-review-final.xml`：143 passed、0 failed、0 skipped；ruff 与 diff-check 通过。

## 用户实际测试反馈

- 用户报告在“整理待建库照片”阶段点击暂停后，至少等待 15 分钟最终才暂停。截图显示已检查 16604、待编码 16594、最近进度 10 分钟前；截图本身不能证明等待原因或各数字持续变化情况。测试所用程序版本、实际阻塞点及真实硬件细节未确认。
- 暂停响应问题仍未关闭，既有合成测试与复核不能替代这次实际结果。用户要求先收尾提交；保留待排查状态，不改变事务或新增诊断实现。
