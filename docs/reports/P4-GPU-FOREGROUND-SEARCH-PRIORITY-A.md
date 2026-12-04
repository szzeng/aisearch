# P4-GPU-FOREGROUND-SEARCH-PRIORITY-A 执行报告

状态：SCOPED IMPLEMENTATION / SOL HIGH REVIEW COMPLETE；本次两个已知低概率交错已修并复核，真实 GPU 和图库未验。基线 `ba832511e251489e3985c319cb8d01bad90058c1`，实施前 fetch 核对 origin/master。用户确认实施、不提交、不推送；未触碰真实图库。

## 实现与边界

- 统一后台槽非重入准入检查本进程前台意图和 Windows `.Foreground` 标记；标记只覆盖对模型锁的非阻塞尝试，失败即释放。保留重入、取消、暂停、等待超时与跨进程 Mutex。候选模型独占协议不变。
- 前后台 Encoder 使用不同优先级入口、同一个底层 Worker；保留 gate、模型身份和旧代理失效检查。切换模型族前持槽释放 Worker；取消且前台占槽时不强行关闭，保留供下次安全释放。
- 语义阶段不再持槽包围完整阶段。模型初始化、每个 Scheduler 任务领取/执行/提交和必要的 Worker 关闭持槽；选取/入队、outbox/LanceDB 发布、SQLite 确认、profile 更新在槽外。槽忙或前台登记时先在槽外 drain 已提交 outbox，再等待；同一批的未执行 job 继续，避免让步后因批次游标跳过。每次 claim 前重新解析当前 Worker，替换后核对模型身份及设备/运行时事实，再执行。`build_index` 默认调用及候选模型路径不启用此机制。
- 人脸阶段只作短暂的可取消预检以保留忙/取消的持久化恢复；探测和单个 Scheduler 任务 claim/执行/提交持槽，CR2 恢复、目标选择、入队、索引发布及人物关联在槽外。模型族切换在持槽时释放语义 Worker。显式人脸 CPU 队列跳过 GPU 槽，auto 保守占槽；语义显式 CPU 仍保守持槽，因为共享 Worker 可被切换模型族的线程关闭，不能安全让已领取的任务失去生命周期保护。
- OCR 保持既有批次与调度，仅经统一后台准入。无 schema、新依赖或任务 ID/revision/lease/outbox 协议变更；不宣称真实 GPU 延迟。

## 验证与未关闭项

所有原始 JUnit 在 `test-results/P4-GPU-FOREGROUND-SEARCH-PRIORITY-A/`，以下组合重叠，**不相加**；每个 pytest 使用项目 `.venv`、项目 `PYTHONPATH` 和独立 `.pytest-tmp`，命令入口及测试清单见任务卡。

- `semantic-affected-final.xml`：182 项，179 passed / 3 failed，退出 1。3 个 `test_first_build_reports_missing_qwen_or_cuda_without_clip_fallback` 场景均要求模型不可用时无分类任务与标记写入；当前代码分类在加载模型前，产生一个任务。`semantic-baseline-failures.xml` 在干净基线相同 3 项复现失败，退出 1；该问题与本次锁拆分前的实现一致，但属于建库受影响面，仍为未解决项，不记通过。
- `consumers-rerun-final.xml`：244 passed / 31 skipped / 0 failed，退出 0；涉及前后台代理、GPU 槽、OCR、人脸、暂停、共享 Worker、候选构建和关联。原 `consumers-final.xml` 243 passed / 31 skipped / 1 failed：OCR 隐私测试把随机 lease token 中偶然出现的 `999` 当识别文本；`priority-fault-final.xml` 的单项及全组合复跑均通过，原失败保留。
- `priority-fault-final.xml`：7 passed，退出 0，含前台等待时首图槽外确认、下一任务无 RUNNING lease、同批剩余任务自动继续且不重复、Worker 关闭重建、异模型身份在 claim 前拒绝、取消后续建、暂停后续建，以及语义 CPU 保守持槽。`face-full-final.xml` 为 214 passed / 16 skipped；`face-association.xml` 为 41 passed。
- 人脸拆锁初版 `face-split-first.xml` 4 failed；后续 `face-split-second.xml` 1 failed、`face-full.xml` 2 failed。原因分别为取消待办持久化、旧测试要求整段 detect 持槽、旧 OCR 争用桩依赖原整队列锁；补充持久化、把旧锁范围断言改为锁外执行并用实际队列争用覆盖，相关节点和组合复跑通过，未删业务不变量。早期两个并行 pytest 因共用 Windows 命名槽互相干扰而人为中断，无通过结论。
- 最终 Ruff、Python compileall、`git diff --check` 通过。无真实图库/GPU、1+2+20、全仓、安装包或真实延迟测试；31 跳过项不计通过。高风险 DS-H 独立全受影响面审查 PENDING；3 个基线失败后经下述修复关闭；独立复核仍阻止 PASS。

## 2026-12-04 零写入失败修复及复验

将首次建库的模型可用性预检移至分类写入和来源建库标记之前，孤立 Lance 表拒绝仍先于模型加载。模型缺失、工厂异常、返回空、模型槽忙或取消时不写入分类任务或 built 标记；成功加载后不持续持槽进行分类。预加载 Worker 在分类暂停前持槽安全关闭，分类出错/取消也由 `ExitStack` 安全清理；任务执行阶段重新解析并保留既有生命周期保护。

- `preflight-semantic-full.xml`：182 passed，0 failed/skip，退出 0，包含 3 个此前基线失败的原断言；之后仅移除不可达分支并补齐预检忙/取消返回字段。
- `preflight-consumers-final.xml`：180 passed，0 failed/skip，退出 0；`preflight-fault-final.xml`：12 passed，0 failed/skip，退出 0，覆盖最终忙/取消零写入、模型不可用、孤立表拒绝、分类期间暂停释放 Worker、单图前后台让步、重绑定、取消/暂停续建和异模型拒绝。上述组合重叠，不相加。
- 最终 Ruff、Python compileall、git diff-check 通过。既有 `semantic-affected-final.xml` 三项失败和干净基线同样失败原证据保留，修复后已实跑通过；此前 OCR 随机令牌误命中已复跑关闭。
- 用户明确指定独立 **Sol High 全受影响面工程复核**代替原卡 DS-H；在代码/验证完成后启动，审查前状态 PENDING。真实 GPU、真实图库、正式规模和安装包未验，不宣称实际时延或发行验收。

## 最终身份与关闭边界补验

首次加载的 Worker 也在领取前核验 processor、space 和维度，不能只核验批次内替换；关闭过程中抛出 `BackgroundSlotBusy` 时，只把取槽失败当作正常跳过，关闭本身的异常必须上报，且槽必须释放。

最终语义组合 `initial-identity-semantic.xml` 186/186，直接消费者 `identity-consumers-final.xml` 175/175；新增身份/暂停/取消/零写入组合 `identity-release-final.xml` 33/33，最后补强的跨线程异常释放检查 `release-exception-final.xml` 1/1。组合重叠不相加；前一轮 244 passed / 31 skipped 的更广消费者结果中的未受影响项为补充证据。Ruff、compileall、diff-check 再次通过。用户指定 Sol High 在全部修复和验证之后执行完整受影响面独立复核，当前待结果。

## Sol High 简要独立复核与修复

用户指定 Sol High，随后要求个人项目按常见场景简要复核，极低概率条件可先不考虑。独立 `gpt-6.2-sol / high` 审阅全部任务改动、直接调用链与 JUnit，正常建库/前台搜索并发、暂停取消、身份及数据状态范围无剩余阻断项。首轮提出并已修复：前台登记意图后可能拿到即将关闭的旧代理；分类暂停与最终 profile 读取暂停可能未先释放 Worker；暂停恢复后 health 失败时可能丢失 Worker 清理；缓存能力查询不应为只读状态无谓等待模型槽。修复后 `review-lifecycle-first.xml` 4/4、`simple-review-final.xml` 105/105；独立复核复看这些反例通过。早期 3 项模型不可用零写入测试修复后通过，原基线失败记录保留。

按用户要求暂缓两种罕见交错：① 搜索首次编码后，权威版本发生漂移触发内部重试，同时后台关闭旧 Worker，可能返回可重试的资源忙；② 首次建库最后发布 profile 之前，Worker 重建后运行时包标识恰好变化，可能留下不匹配的不可变 profile 并阻止激活。标准启动绑定固定模型和运行时，普通重启不会改变包标识；两项未修，不声称对应边界通过。

## 历史死锁专项检查

用户单独要求核对此前死锁优化。A0 查询池 `catalog_reads.py` 未修改，回调注册仍在池锁外；独立审查检查 A0 查询池锁序、P4-LOCK-CONTENTION-RECOVERY、A2 模型槽/Worker 关闭及候选 gate 顺序，在本次常见路径未发现新增等待环。`historical-deadlocks-first.xml` 为 102 passed / 6 skipped / 0 failed，覆盖 A0 锁序复现、模型锁争用、Worker 生命周期、候选等待与暂停；跳过项不计通过。它是合成及代码级证据，真实 GPU、显存能否同时容纳驻留模型、真实图库和长时间压力仍未验证，不保证不存在所有死锁。

## 两项低概率交错修复与复核

用户要求继续完成此前暂缓的两项。文本搜索在同一次请求内复用第一次经模型身份、维度和数值验证的向量，权威状态变化时仍重新执行检索及发布校验；不跨请求保存向量。语义建库记录本批已验证运行时事实，最后创建 profile 前核对 Worker 模型与运行时；不一致或 Worker 为空时结构化拒绝，不创建不匹配 profile。

独立 Sol High 首轮复看指出拒绝发布后日常刷新因无待处理图片而跳过 profile 恢复。已修复：已发布 generation 但无活动 profile 时执行零任务的证据和 profile 恢复，已有 profile 的普通 no-op 快速路径保留；日常刷新与首次建库均验证恢复激活、原确认向量保留且不重复编码。Sol High 再次只读复看通过，未发现新的阻断项；确认两个入口最终 Worker 为空时均结构化拒绝。

`two-fixes-recovery-final.xml` 154 passed / 0 failed / 0 skipped，含人脸搜索权限漂移、语义、暂停和新的搜索重试及两种模式的 profile 拒绝恢复；Ruff、compileall、git diff --check 通过。之前历史死锁专项 102 passed / 6 skipped，相关旧锁代码本次未变；真实 GPU、显存、真实图库、长时并发及正式规模仍未验证。
