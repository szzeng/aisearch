# P4-PHOTO-EVENTS-INCREMENTAL-A

状态：SIMPLIFIED / VALIDATION PENDING。基线 `73a1f13438fc4583d7c1d280aad7085d3d6dfc5f`。简化路径和过滤候选查看已接入，用户负责浏览器和真实图库验收。完整回归为 5511 通过、33 失败、51 跳过；失败归类和增量验证见文末。用户随后授权提交并推送，不发布。

## 已确认的实现约束

- `photo_events_cache.py` 的 JSON 缓存同时绑定 Catalog 和地图全局 revision，并有 16 MiB 限制；不能直接移除绑定来宣称事件有效。
- `photo_events.py` 的事件 ID 包含完整 binding，详情、成员分页、保存合集和人工操作均依赖该有效性检查；新的逻辑身份与有效版本必须覆盖所有这些入口和提交时复验。
- `photo_events_routine.summarize_day` 的空间摘要最多 24 点，无法代替 `photo_events_accumulator` 所需的完整有界日聚合、跨午夜桶及旅行代表证据；已完成窗口还会丢弃日常原始摘要，旧缓存不可凭空重建这些数据。
- 扫描以 effective-time 的 civil 时间键为单位，并按最多 400 个候选读取；增量构建需要同时保证批次输入版本一致、变更水位和派生库发布可恢复。

## 阶段性结果（历史记录）

已保存用户任务卡并核对基线、相关实现及迁移规则。新增未接入正式链路的日聚合重放接口，以及独立 SQLite 每日分段存储基础模块；前者复用原 `_finish_day` 规则，后者限制单日 512 KiB、单次最多读取 90 日并由调用者控制事务。新增 Schema 53 日期追踪、索引分页发现及待处理队列，提供缓存身份绑定和按版本校验的单日分批扫描；尚未接入正式发布链路，也没有完成跨数据库恢复协议，不能用于发布事件。阶段 A–D 尚未完成：完整写入覆盖及性能、统一引擎、关联范围收敛、版本发布及界面仍需实施；现有事件功能和 16 MiB 限制未变化。

隔离单元测试：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_events_day_store.py tests/unit/test_photo_events_accumulator.py tests/unit/test_photo_events_rules.py tests/unit/test_photo_events_routine.py --junitxml=test-results/events-incremental-foundation-2.xml --basetemp=.pytest-tmp/events-incremental-foundation-2`，59 passed，退出码 0；覆盖日重放与原始行在旅行、跨午夜、超过 14 天分组的合成等价、分页、持久化、回滚、旧版本及完成状态倒退拒绝、格式和损坏拒绝。Ruff 首次发现导入排序问题，修复后受影响文件通过。上述测试并非完整增量业务一致性或性能验收。

未运行完整受影响产品测试、性能对照或独立代码复核；用户浏览器和真实图库验收待实施完成后进行。Schema 若变更，必须按任务卡执行完整回归及新库、旧库升级、失败回滚测试。不得将本次调查视为功能验证或 PASS。

## 本轮迁移与初步验证

- 新增 0053，使用日期版本记录、单调水位和追踪世代，旧 migration 未改；实际生产接入前仍须完成备份恢复、写入路径覆盖和安全复核。现有全局事件缓存校验未移除。
- `test_catalog_migrations.py`、`test_photo_events_day_revision.py`、`test_photo_events_scan.py` 组合第二轮通过（JUnit `test-results/events-incremental-migration-2.xml`，退出码 0）；首轮因新表清单和 52 升级版本断言 3 项失败，已修正并复跑。覆盖新库、52 升级和故障回滚。后续扩展日扫描、发现队列测试分别见 `events-day-revision-3.xml`、`events-day-discovery-1.xml`，二者后续修改尚需再跑。
- 仅作排查的单进程内存 SQLite 对照：每组 3 次，各写入 5000 条时间和路径，未开启新增迁移中位 0.142 秒，开启后 0.246 秒；仅反映该合成操作，未覆盖真实导入、前台争用、磁盘、内存或产品入口，不能作为性能验收。额外写入成本待优化及正式验证。
- 新增迁移触发全量回归，`events-incremental-full-1` 因运行期间修正地名包兼容而中止，仅保留中间日志；期间观察到失败与错误，尚未全部定位和复跑，不能宣称全量通过。用户自行负责浏览器及真实图库验收；最终独立复核仍待实现完成后进行。

## 后续基础实现（尚未接入正式链路）

- 实施单日分批扫描、持久化待处理日期、水位与完成状态；两万零一张同日合成记录分 51 步完成，关闭缓存后继续（`test-results/events-large-day-1.xml`，退出码 0）。
- 新增逐日重放、原始候选及逐日检查点、稳定 90 天窗口、局部日常基线、流式去重和事件身份/依赖版本基础函数；合成重放与 v8 旅行、跨午夜、14 天分组一致，详见 `events-replay-window-1.xml`、`events-stream-dedup-1.xml`；成员数量不变但更换成员的依赖版本变化见 `events-identities-4.xml`。这些只证明局部基础，不证明完整增量和全量结果一致。
- 缓存身份和窗口锚点有拒绝检查，已测 >16 MiB 分段读写及模拟磁盘写满时保留上一份记录（`events-store-capacity-1.xml`）。仍没有正式缓存迁移、跨数据库原子发布或页面使用；旧 JSON 限制尚未解除。
- Schema 53 不改变地点包语义，旧地名包兼容桥已审至 53，77 项相关测试通过（`events-place-compat-1.xml`）。
- 中间事件受影响组合 `events-affected-1.xml` 退出 0，但后续代码已有变动，不能视作最终版本全部通过；完整发布路径、故障和性能验收及最后独立复核仍未完成。

- 流式去重已补充原始候选顺序处理并有合成测试，尚未接入正式发布和完整受影响面验证。关联链收敛、分阶段发布、跨库重新校验和恢复后世代保护也尚未接通。

- 原单日扫描的 SQL 超时降级已补路径分页续扫，801 条无资格路径后找到有效媒体并继续，见 `events-day-fallback-1.xml`。
- 新增隔离暂存区与逐日聚合检查点；合成测试覆盖变化日期向旧日期重算直到聚合状态收敛，过程中原候选与摘要不被暂存修改（`events-staging-1.xml`）。这不是已实现发布：所有受影响日期、窗口、过滤、去重与跨数据库版本仍须整体验证，长链分段发布及暂存清理也未实现。
- 发布保护相关原有备份测试 `events-backup-1.xml` 两项通过；这不证明缓存追踪世代在各种数据库恢复/回退场景均安全。最新基础模块和地点兼容组合 `events-current-1.xml` 175 项通过，但后续还有代码变动，需要最终重跑。
- 中断的全回归存在未定位失败/错误；后续 `test_effective_time_api.py` 及 `test_classification_progress.py` 分别定向通过，但不等于所有中间失败已闭合，独立集成定位运行 `events-integration-first-1` 正在执行。

- `events-queue-1` 因测试缺少导入而失败，补齐导入后 `events-queue-2` 通过；保留两次 JUnit。

- 完整回归首轮中的一类 ERROR 已由 `events-integration-first-1.xml` 定位为测试启动时 `PHOTO_SEARCH_DATA_ROOT` 的父目录未创建（`WinError 3`）；创建隔离目录后 `events-core-search-1.xml` 13 项通过，未由此推断其他全部错误均已解决。第二次完整回归已用存在的目录启动，源文件指纹见 `test-results/events-incremental-full-2-sources.txt`。
- 第二次完整回归首个 F 定向为 `test_api_source_rename_ui.py::test_home_source_rename_save_cancel_validation_and_error`，`events-rename-ui-1.xml` 单独复现：JS 测试桩缺少 `window`；该测试和 `app.js` 与 HEAD 无 diff，和本任务实现无直接改动。仍保留原失败，不能把回归称为全通过。

- `events-staging-window-4.xml` 覆盖常去地点证据从 7 到 8 天及删除后恢复的暂存窗口与完整重放对照；`events-staging-4.xml` 覆盖超过 14 天仍未收敛的分组链。都仅为底层合成证据。
- 新增旧缓存匹配检查与暂存原型：过期旧缓存不被认作有效、原 JSON 保留（`events-legacy-1.xml`）；现已改为每批最多 400 条并持久化游标；重启、回滚及原文件摘要核对的合成测试见 `events-legacy-4.xml`。跨数据库复验和正式迁移流程仍未接入用户路径。
- 未完成项仍包括关联范围收敛后的安全分段发布、显示／访问版本校验、保存事务、暂停恢复、旧缓存迁移的正式接入、前端交互和任务卡规定的完整正确性及性能证据。

- 正式备份恢复在完成副本校验后更新事件追踪世代，避免恢复出的旧缓存与后续不同数据库历史混淆；`events-backup-2.xml` 22 项通过，注入失败不发布部分目标的 `events-backup-fault-1.xml` 通过。补充组合 `events-backup-affected-1.xml` 为 35 通过、1 失败：未修改的 `test_p4_storage_ui.py` JS 桩同样缺少 `window`；对应测试与 app.js 均与 HEAD 相同。未把该失败计为通过。

- 恢复世代更新后增加 WAL checkpoint 状态检查，`events-backup-3.xml` 21 项通过；仍需最终完整受影响面复核。

- 路径触发器改为最多检查同资产其他 400 条 PRESENT 路径；实际合成扫描入口测试 `events-real-scan-1.xml` 证实无变化刷新和保持同一资产的移动均未推进日期水位。超过路径检查界限时保守标记，额外 SQL 成本仍需测量。
- `events-stage-chain-2.xml` 和 `events-stage-converge-1.xml` 分别比较了长链到历史末尾及中途收敛的原始候选与完整重放；仅属底层合成测试，尚非完整过滤、去重、发布和接口等价。

- `events-incremental-full-2` 运行过程中未提交的 0053 触发器发生更改，继续运行会混合不同 schema；在 61% 左右中断，日志和启动时文件指纹保留。该运行未结束且未生成完整 JUnit，已观察的失败未全部定位，不能视为最终全量证据；代码稳定后必须重新执行。

- 最新路径资格触发器的同一微型内存对照：基线中位 0.144 秒，新追踪 0.269 秒（各 3 次、5000 条时间及路径写入）；这不是实际建库性能结论，写入放大和前台争用仍需正式验证。

- 已增加分段构建和发布原型：最多每步 32 个依赖窗口校验、分段指针原子切换、相关变更拒绝、无关分段复验、待更新卡不带旧计数、旧构建有界清理。相关 `events-publish-5.xml`、`events-publish-race-1.xml`、`events-publish-rollback-1.xml`、`events-publish-cleanup-1.xml` 和 `events-pending-cards-1.xml` 为合成底层证据；尚未接入 API，跨长依赖链高频无关写入可能反复重验，尚未做性能及并发验收。
- 现有 V8 日常过滤规则已抽取为共享函数，同时提供分批过滤；人工保留及过滤候选上限的底层测试 `events-filter-1.xml` 通过，受影响服务/API 测试 `events-filter-refactor-2` 正在运行。

- 新增人工忽略／保留的独立日期变更记录与展示队列，不推进照片输入水位；相关分段对人工决定做版本校验，无关日期不失效。合成测试见 `events-human-version-2.xml`、`events-human-version-3.xml`、`events-decision-discovery-1.xml`。该迁移仍为工作区未提交版本，尚需最终迁移／全量验证及独立复核。
- 现有 V8 日常过滤已共享同一规则；分窗口候选、索引分页、可恢复流式去重和单窗口过滤→去重→分段发布合成贯通见 `events-filter-window-2.xml`、`events-filter-pages-2.xml`、`events-dedup-build-3.xml`、`events-pipeline-2.xml`。这些模块仍未接入现有 `EventDiscovery`、成员分页、查看器、合集保存或页面；长依赖版本分页原型见 `events-long-version-1.xml`。
- 统一调度持久状态原型覆盖手动完整重整确认、暂停重启和变化日期优先（`events-scheduler-1.xml`），尚未驱动真实扫描，也未接入页面。

- 调度状态、人工决定日期队列、分段依赖冻结、长依赖分批事件版本计算及单窗口端到端原型均有独立合成测试（`events-scheduler-1.xml`、`events-decision-discovery-1.xml`、`events-dependency-freeze-2.xml`、`events-long-version-1.xml`）。现有页面和 API 仍使用旧全局绑定；普通合集保存的写事务仍未接入新有效版本。
- 路径资格优化后的微型对照仍显示可测额外开销（0.144 秒对 0.269 秒，5000 条、各 3 次、内存 SQLite），实际批量导入及前台争用未验证，不得标性能通过。

- 过滤与去重的候选已增加按索引分页和批次检查点；长依赖的正常及被过滤候选均支持分批计算版本，`events-long-suppressed-1.xml` 覆盖重启续算及相同逻辑 ID 候选分页。`events-publish-occurrence-1.xml` 因中途修改表结构而出现 3 项失败，完成对应代码调整后 `events-publish-occurrence-2.xml` 3 项通过，后续完整流水线在 `events-publish-occurrence-3.xml` 和 `events-long-suppressed-1.xml` 通过；保留原失败证据。

- `events-filter-cleanup-1.xml` 因新增测试缺少导入而失败；补齐后 `events-filter-cleanup-2.xml` 相关 3 项通过，原结果保留。

- 本轮补充可恢复单步驱动：按水位发现变更、扫描一个日期批次、持久化暂停并保留未发布任务；`events-driver-1.xml`、`events-driver-2.xml`、`events-driver-cancel-1.xml` 覆盖重启、新变化和取消。只读检查 `events-inspect-3.xml` 验证无变化、收藏和同资格改名不扫描；仍未连接页面和完整重算发布。
- 新增增量事件版本成员游标和事务内保存检查基础，`events-members-2.xml` 覆盖同数量换成员拒绝旧游标，`events-save-guard-3.xml` 覆盖实际普通合集写事务中拒绝陈旧证明和零写入。这些入口尚未替换现有事件详情、时间轴、查看器及保存调用链。
- 用户确认的完整重整使用独立单日摘要及独立暂存，保留旧摘要；`events-full-isolation-2.xml`、`events-full-stage-2.xml` 覆盖重新扫描、重启保护、放弃后有界清理及不复用旧聚合检查点。完整结果切换仍未接通。
- `events-integrated-1.xml` 为运行时采集的中间组合 148 项通过；运行期间随后仍有改动，不代表当前最终版本的完整验证。

- `events-affected-round-1.xml` 的中间受影响组合 408 项通过，运行中随后有代码变化，不代表最终版本通过。窗口锚点改动的首轮 `events-stable-anchor-1.xml` 因编码时漏掉括号导致 2 项语法失败；修复后 `events-stable-anchor-2.xml` 两项通过，原失败保留。
- 隔离完整重整额外覆盖整日删除时仍处理旧日期（`events-rebuild-deleted-day-1.xml`），首次整理在尚无已发布结果时继续处理历史（`events-scheduler-first-1.xml`）；关联范围发布及前端调用仍待完成。

- 真实 `CatalogService.run_scan` 入口的小型隔离合成对照：`PYTHONPATH=src .venv/Scripts/python.exe tools/benchmarks/p4_photo_events_tracking_scan.py --files 500 --rounds 3`，同一组合成文件、三轮交错、开／关事件追踪分别建隔离 Catalog；首次中位 1.218／1.260 秒，无变化重扫中位 1.067／1.130 秒，追踪水位保持不变。原始数据 `test-results/events-tracking-scan-benchmark-1.json`；仅为小规模诊断，不是实际图库、批量 EXIF/GPS 写入、P95、内存或前台争用验收。
- `events-legacy-driver-2.xml` 覆盖旧缓存分批驱动的重启续跑及图库变化拒绝；`events-save-end-to-end-1.xml` 覆盖增量成员重读、合集写入前复验、旧请求幂等和失效拒绝；这些仍未接入现有页面。

- 已增加旧缓存迁移的真实分批驱动：可在重新打开后继续，图库／旧文件变化拒绝验证，失败可重试且原 JSON 保留（`events-legacy-driver-2.xml`、`events-legacy-retry-1.xml`）；迁移结果尚未发布到正式列表。未经确认的完整重整和旧缓存失效后伪装首次整理会被拒绝（`events-legacy-first-gate-2.xml`）。
- 版本化成员分页现支持路径扇出降级及返回前重新读取两个数据库的快照（`events-members-fallback-1.xml`、`events-members-race-1.xml`）；合集准备与最终事务端到端验证见 `events-save-end-to-end-1.xml`。仍未连接现有 API／查看器。
- 每日扫描、重放及暂存读取前校验摘要结构，拒绝损坏状态（`events-day-corruption-1.xml`、`events-replay-corrupt-1.xml`）。

- 分段过滤和流式去重已接入隔离单步驱动，受影响窗口同时读取两侧上下文；过滤阶段发现来源日期或人工决定变化时，会保留待处理队列并有界丢弃过期暂存后重算。`events-filter-context-3.xml` 的完整历史对照发现只读取前一窗口不充分；加入后一窗口后 `events-filter-context-4.xml` 9 项通过。`events-filter-recovery-1.xml` 4 项及清理互锁 `events-filter-guards-1.xml` 21 项通过；此前组合 `events-filter-affected-2.xml` 在最后互锁改动之前通过，不能称为最终回归。
- 正式任务仍未完成：驱动目前停在 `awaiting_publication`，长关联链的精确依赖、分段发布及暂存合并、实际 API/页面接入、旧缓存正式迁移、完整回归和独立复核尚未完成；旧事件路径仍在使用，用户浏览器验收尚不具备条件。未提交、未推送，未访问真实图库。
- 本轮进一步接入隔离驱动的旧／新分组链有界搜索、分段依赖构建、发布和暂存合并；首次整理、变更后增量和确认的完整重整在微型合成库跑通。迁移后历史日期水位为零、空库、发布期间变化与重试分别见 `events-history-zero-2.xml`、`events-empty-1.xml`、`events-integrated-publish-recovery-1.xml`。`events-real-candidate-1.xml` 因无 GPS 的样例按既有规则被抑制而失败；显式保留该范围后 `events-real-candidate-2.xml` 验证合成 30 张产生可见事件、删除后事件消失。长链进度见 `events-chain-4.xml`；这些都不是生产路径或完整等价、故障及性能验收。
- 上一条记录中 `awaiting_publication` 为当时进度，现已过期。正式 `EventDiscovery`、API、页面和旧缓存迁移仍未接入增量引擎；完整回归、全部故障恢复、性能证据和最后独立复核均未完成，任务继续为 NOT IMPLEMENTED。不要将工作区作为完成版交付用户浏览器验收。
- `events-full-e2e-1.xml` 验证首次、局部更新和确认的完整重整的微型合成驱动；`events-merge-restart-1.xml` 在暂存合并中修改来源并重新打开驱动后完成再整理；`events-members-pipeline-1.xml` 从已发布的合成事件校验成员准备。`events-current-affected-1.xml` 为 99 项通过的中间组合，随后仍有测试改动，不是最终全回归或正式路径验收。
- `events-history-zero-1.xml` 在针对升级后零水位调整用例时，因仍要求水位驱动扫描而失败；零水位历史采用历史扫描的断言修正后 `events-history-zero-2.xml` 通过。原失败保留。

- 用户于 2026-12-27 选择简化方案，补充日常新照片对应新事件，已确定旧事件通常不再加入照片。原逐事件精确依赖及分段切换方案不再作为要求；实验仍未接入生产，后续应收缩实现并核对删除/时间调整安全、旧缓存兼容和原始 16 MiB 问题。
- `events-legacy-affected-1.xml` 对迁移、备份、目录扫描、合集及现有事件服务/API 的中间组合 164 项通过；`events-current-affected-1.xml` 为 99 项底层组合通过；两者都不能替代简化实现的最终验证。`events-zero-full-1.xml` 覆盖历史零水位的确认重整和合成事件数据。
- 简化方向已建立独立每日摘要、完整快照及按变更日期续扫的基础；已验证空历史水位首次扫描、无变化不扫描、变化日期重扫、快照过期标记、已验证旧缓存保留和旧日期变化提示、确认完整重整、从摘要重放 V8 状态。`events-simple-service-legacy-1.xml` 暴露水位游标错误（等于已处理水位的旧日被再次发现），修复后 `events-simple-service-legacy-2.xml` 通过；`events-simplified-core-1.xml` 为简化原型 9 项通过。简化代码仍未替换正式服务或用户界面。
- 简化服务首轮直接替换现有服务的尝试 `events-simple-api-1.xml` 为 6 通过、66 失败：大量既有测试依赖单次扫描的进度和旧缓存契约，不能将结果视作通过。已恢复正式 `EventDiscovery` 的原有实现，保留隔离简化原型；`events-service-restored-1.xml` 对事件扫描、人工封面和 API 保存的 3 项定向复测通过。错误尝试的 JUnit 保留，正式接口仍未接入简化路径。
- 简化路径已接入 `AppContext.photo_events`，新增暂停／确认重整接口和页面提示；旧缓存不可靠时显示需要确认重整，旧缓存原文件保留；历史日期变化提示重整。`events-connected-affected-3.xml` 290 项通过，范围包括事件页面脚本、服务/API、日期追踪、迁移、备份、目录扫描及合集；`events-pause-api-1.xml` 覆盖确认、CSRF、暂停与恢复。用户浏览器及真实图库验收仍待完成。
- `events-simple-windows-1.xml` 含 1 项失败：空日期造成过多历史窗口；修复后 `events-simple-windows-2.xml` 和稀疏窗口优化后 `events-simple-windows-3.xml` 各 5 项通过。`events-connected-affected-1.xml` 的 1 项失败来自测试夹具仍直接写旧 JSON 缓存；改用当前 SQLite 快照且保留断言后 `events-connected-affected-2.xml` 通过。完整回归 `events-final-full-1.xml` 收集时报 27 项模块导入错误，未执行测试；已补充项目路径，`events-final-full-2` 正在重跑。
- 独立复核使用 `gpt-6.2-sol / low`。发现 ready 阶段跨请求输入变化导致无法继续、派生缓存身份或内容损坏后确认重整失败、迁移前未来日期照片遗漏，以及热路径和更新提示问题。修复与定向证据：`events-review-ready-1.xml`、`events-review-corrupt-1.xml`、`events-review-final-repair-1.xml`、`events-review-legacy-future-1.xml`、`events-review-repair-2.xml`；复看确认此前 P1 均已关闭。单次快照重建仍可能处理整份历史，实际大图库内存和耗时未验证。
- `events-review-future-1.xml` 因新增日历表调用位置遗漏导致 17 项失败，补齐后 `events-review-future-3.xml` 中简化组合 23 项通过。`events-review-cache-1.xml` 与 `events-review-repair-1.xml` 分别因测试漏导入和异常文案匹配错误失败，修正后对应 `events-review-cache-2.xml` 和 `events-review-repair-2.xml` 通过。`events-package-check-1.xml` 50 项通过，涵盖发布脚本、打包诊断和新增暂停／重整接口；未执行完整 Windows 打包。
- 完整回归 `events-final-full-2` 在约 2% 时因独立复核发现需修改源代码而主动中断，无完整 JUnit，不能视为通过。`events-final-full-1.xml` 则为导入路径配置错误导致的 27 项收集错误。代码稳定后仍需完整回归。
- 最新独立复核追查了缓存快照世代异常、多个实例缓存命中以及损坏的未完成日期进度。`events-review-final-repair-1.xml`、`events-review-partial-2.xml` 覆盖对应恢复；独立 `gpt-6.2-sol / low` 复看确认报告的高优先级问题关闭。`events-reviewed-affected-1.xml` 345 项通过；后续进度和恢复修复分别由 `events-review-latest-1.xml`、`events-final-ui-1.xml` 和 `events-review-partial-2.xml` 增量验证，不能称为同一轮最终全量通过。
- 取消历史日期含损坏摘要时，改为跳过不可解析的进度展示并继续有界清理；`events-review-repair-1.xml` 的测试异常匹配文本错误修正后 `events-review-repair-2.xml` 通过。`events-final-full-3` 因独立复核发现新问题而在执行初期主动中断，无完整 JUnit；修复后 `events-final-full-4` 已启动。
- 已接入简化产品路径，不再要求逐事件依赖和分段发布。之前复杂方案的未接入实验代码仍留在工作区，属于维护负担，尚未清理；简化路径发布时仍需整份历史快照，长期容量及内存/耗时没有足够证据。用户浏览器、真实图库、完整回归结果仍待验收。
- 完整回归 `events-final-full-4` 在收集后运行中：发现旧 v1 升级测试的严格当前表清单缺少 Schema 53 新增的 4 张表（`events-full-fail-diagnosis-1.xml`）。已补全枚举，保留逐表等价及原始数据完整性断言，`events-full-fail-diagnosis-2.xml` 该节点通过。完整运行已在测试文件修改前完成收集，最终仅可作为完整运行加定向修复的组合证据，需保留原失败；剩余失败仍待检查。
- 完整运行收集后仅对 3 个测试文件统一换行并移除末尾空格，未修改测试逻辑；`git diff --check` 通过。这些测试节点此前 345 项受影响组合及定向测试已执行，后续以必要增量复测和完整运行组合核对。
- 完整回归另出现 `test_fast_refresh_backfills_creation_without_hashing` 失败：当前代码 `events-full-fastscan-1.xml` 和独立提取的 HEAD 源码、Schema 52 `events-full-fastscan-head-1.xml` 均复现相同 `3 != 0`，扫描器与该测试无工作区 diff；作为既有未解决失败保留，不计通过。基线源码仅复制到项目内 `.tmp/events-head-src`，未访问真实图库。
- 完整回归的 `test_home_source_rename_save_cancel_validation_and_error` 再次失败；该测试与 `app.js` 均无工作区差异，先前 `events-rename-ui-1.xml` 单独复现测试桩缺少 `window`。作为既有失败保留，未计为通过。
- 完整回归 `events-final-full-4.xml` 退出码 1：5511 通过、33 失败、51 跳过。逐节点核对：1 项 Schema 53 严格表清单已补齐并由 `events-full-fail-diagnosis-2.xml` 复测通过；3 项人脸租约/服务器关闭测试由 `events-full-transient-rerun-1.xml` 定向重跑通过；其余 29 项在隔离 HEAD 源码和测试中复现，证据 `events-full-fastscan-head-1.xml`、`events-full-rename-head-1.xml`、`events-full-diagnosis-head-1.xml`、`events-full-diagnosis-head-2.xml`。原始结果及失败均保留，不称单次最终全套通过。
- 按用户选择简化，18 个未接入分段实验模块及其专属 39 个测试已移至 `.tmp/event-experiment-archive/`，不再使用的合集事务扩展已恢复为基线实现；核心日期追踪、旧功能测试及简化版安全测试保留。清理后 `events-simplified-cleanup-1.xml` 182 项通过；进一步移出仅用于实验的窗口模块后，重放与 V8 输出对照 `events-simplified-cleanup-2.xml` 4 项通过。独立复核已检查清理后引用，未发现新增 P1/P2；逐日人工决定追踪仍保留，尽管当前产品只使用全局决定水位。
- 最终待验：用户浏览器及真实图库、首次启动迁移前备份、真实大图库的内存/耗时；旧缓存已覆盖日期内的变更（包括同一天新增）会提示确认重新整理全部。单份快照仍会整体读取及生成，不保证大图库低内存或延迟。未提交、未推送、未发布，未操作真实图库。
- 清理后再次独立只读复看：`gpt-6.2-sol / low` 确认正式源码、测试及工具无已移出模块/索引残留，最后清理未发现新 P1/P2。`events-simplified-cleanup-2.xml` 4 项通过，包含实际持久化重放与 V8 候选/每日摘要/日常判定对照，以及简化服务与旧算法输出对照；`git diff --check` 通过。
- 容量边界：新简化快照存于 SQLite，旧 JSON 的 16 MiB 文件上限不限制新快照；但仍未测量足够大的图库，旧 JSON 继续整理期间仍受旧上限约束。整份快照读取及最终重建可能随历史规模增长，不能以小型合成结果承诺性能。
- 最后补充时间索引未就绪保护：暂停、确认重整和人工写入准备/校验返回既有 `PHOTO_EVENTS_TIME_PENDING`，`events-simple-time-guard-1.xml` 3 项通过。
- 用户后续授权提交并推送。提交前 `events-precommit-1.xml` 页面脚本及事件 API 组合 35 项通过；浏览器和真实图库仍未验收，完整回归既有失败与性能边界见上文。


## 已过滤候选查看（2026-12-27 追加）

- 新增只读候选照片分页与卡片详情、恢复按钮；过期候选及游标拒绝，普通事件的保存、封面等写入仍沿用原权限。详情支持分页、浏览器返回和键盘焦点回退；新增接口纳入打包冒烟契约。
- `suppressed-browse-final.xml`：129 passed；`suppressed-packaged-1.xml`：49 passed。首次 `suppressed-browse-1.xml` 的 3 项失败因卡片 DOM 改动后旧探针索引未更新，修正后通过；`suppressed-pages-1.xml` 的 1 项失败因测试误以为普通事件分页超过 100 项，修正预期后 `suppressed-pages-2.xml` 通过。代码级独立 gpt-6.2-sol / low 复核发现分页、失效、路由和焦点问题，修复后复看无阻断；浏览器和真实图库由用户验收，仍待验证。未新增规模性能结论，未进行 Windows 完整打包。
- 用户另反馈整个相册视频时间不准。初步静态核对：视频解析器对 `Z` 时间保留原始 UTC 时钟值，统一时间同样使用该值；这些代码在 `73a1f13` 至 `423aac6` 之间无差异。合成解析样例证实 `01:30Z` 输出 `01:30`，不能据此断言真实视频的具体原因或全部偏差；北京时间修复及数据兼容验证尚未实施。
