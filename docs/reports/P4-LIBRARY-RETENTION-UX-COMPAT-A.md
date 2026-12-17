# P4-LIBRARY-RETENTION-UX-COMPAT-A

**状态：IMPLEMENTED / 浏览器验收 PENDING**；基线 `262323c`。未操作真实图库，未提交、推送或发布。

## 实现与安全边界

Schema 48 的位置创建时间表按实际外键级联识别；未知直接和间接引用仍阻断。按完整表定义缓存有限个 Schema 检查结果，结构变动和 DDL 回滚后不会复用错误结果；高级诊断显示首个无法解释的表或外键。

一次确认把可信失效候选及无登记位置资产的身份和确认时类别写入原有任务，按资产 ID 有界遍历、每批最多 20 项，复用屏障、向量删除确认和最终复核。单项清理同样走该执行器；查看器仅在资格检查通过时提供入口。自动清理保持既有 30 天和扫描复核规则，不包含无登记位置资产。来源、有效副本、人工引用、活动任务及未知引用继续阻断。源文件不参与删除。

为避免恢复时依据新位置状态扩大原授权，Schema 49 为候选增加类别，为任务增加授权标识；历史 ZERO_LOCATION 候选在升级时保留类别，既有迁移不改。地名包旧版本兼容桥经检查延伸至 49。Schema 变化按用户明确要求未运行全仓回归；仍执行了新库、48 升级保留人工数据及旧任务类别、迁移失败回滚、备份恢复和相关兼容检查。

维护页包含统一清理、按需增量同步、单项操作、结果及分页明细，缩略图只读已有缓存。增量同步复用原有流程，可能处理内容增量；清理动作本身不启动模型分析。统计显示唯一失效记录和已知照片/视频类型；可清理量明确标为待复核候选且可能重叠，保护和待确认数为当前页而非全库精确数。最近任务的明细只保留最近一批；全局兼容问题单独显示。原文件名缺失时显示原位置未知。

## CLI 验证

- `tests/integration/test_p4_library_retention.py`、Live Photo、迁移、收藏/合集、存储 UI、共享查看器等组合：**177/177**，`test-results/retention-ux-compat-final4.xml`。包括混合候选跨批、跳过、确认后位置变化、重启授权不扩张、单项、视频事实、缓存及 Schema 缓存失效；后续前端微调另见下项。
- 扫描、收藏、合集、缓存回收、视频、Live Photo 候选、地名包及向量重放组合：**162/162**，`test-results/retention-ux-compat-work5.xml`；与其他组合有重叠。视频封面 @1/@2 回收扩展在上述 177 项组合中复测。
- Schema 缓存、备份恢复及地名包：**41/41**，`test-results/retention-ux-compat-schema-backup.xml`。
- 额外共享前端组合：**188/200**，`test-results/retention-ux-compat-refresh-final.xml`；其中 12 项 `test_api_frontend.py` 旧文案/旧布局断言在 HEAD 原始网页资源逐项复现，`test-results/retention-ux-compat-baseline.xml`。两次查看器资源版本断言失败已随版本更新修正，最终相关组合 31/31，`test-results/retention-ux-compat-viewer-final2.xml`。
- Ruff、Python 编译、Node 语法和 `git diff --check`。检查范围和实际退出见本地记录；未进行全仓、30 万或真实图库测试。两项存储维护旧接口有 deprecation warning。

受影响路径保留 50 项分页、20 项批次和已有索引探针；未量化真实图库或规模延迟。按用户要求未使用浏览器；桌面、窄窗口、查看器、同步后的刷新及实际交互仍待用户验证，不能据 CLI 测试标整卡 PASS。现有同步可能进行增量语义及其他处理，不等于仅扫描。受保护/待确认全库精确统计未实现；当前仅显示本页数量。未验证视频与 Live Photo 的每种真实文件格式或实际磁盘回收量。

## 升级及操作

正常备份数据后启动新版本，数据库按既有迁移机制升级到 49。进入“存储与维护 → 失效照片与视频”，先重新检查；需要时同步相关图库，再确认“一键清理失效媒体”或单项清理。同步新发现的候选不会被旧确认自动授权；来源离线或受保护时先处理显示的原因。自动清理只处理满足原规则的已确认失效资产。

清理结果是图库记录和索引的逻辑清理，不等于磁盘空间已回收。停止所有应用进程后，可用 `photo-search storage clean-retained --data-root "<数据目录>"` 预览，再明确需要时添加 `--stopped --apply` 执行有界缓存回收；按结果重复，未估算空间，不自动 VACUUM。勿将数据目录指向原照片目录。

## 手动与自动观察期文案修正

受保护记录优先展示“手动和自动清理均不可用”；存在有效失效观察时明确“手动无需等待 30 天，自动需等待并重新扫描”，不再误称观察起点未知。当时地点解析记录受到不可变触发器保护；下方 Schema 50 补充记录了用户随后要求的受控清理例外。

`pytest tests/integration/test_p4_library_retention.py tests/integration/test_p4_storage_ui.py -q --junitxml=test-results/retention-copy-clarification-final.xml`：66/66；Ruff、Python 编译和 diff-check 通过。新增测试先因合成地点数据缺少外键前置记录失败，改用现有地点数据夹具后复测通过（原始失败 `test-results/retention-copy-clarification.xml`）。浏览器由用户检查。

## 地点机器结果清理优化（后续用户要求）

Schema 50 在最终资产清理事务内使用短生命周期资产级门禁，校验 ACTIVE 清理屏障、向量删除确认及人工地点引用，先删除机器候选再删除机器解析；任何失败均回滚。常规更新/删除仍被触发器拒绝。人工地点归属、确认、历史、排除和操作记录继续阻断；其他资产对解析结果的引用及未知引用也阻断。已增加引用查询索引；候选被清理时同步推进 suggestion revision，使旧地点结果会话失效。更新了 ADR-0005 的受控例外。

定向验证：retention、完整 schema 迁移、新库与 49 升级、失败回滚、真实 Lance 删除确认与恢复、备份、搜索文档及地名包 **140/140**（`test-results/retention-place-targeted-final.xml`）；地点解析及地点读写/搜索/相册 **29/29**（`test-results/retention-place-read-write-final.xml`）；历史地点与数据包升级及迁移并发 **18/18**（`test-results/retention-place-migrations-final.xml`）。这些结果可能有重叠，不是全仓回归。新增覆盖机器候选及空结果清理、普通删除拒绝、人工确认/历史与跨资产引用保护、向量未确认、恢复、故障回滚、未知软引用和查询索引。初始的 5 项隔离检查亦通过。Ruff、Python 编译和 diff-check 通过。

用户此前明确不要求全仓回归、独立模型审核或 30 万专项；Schema 50 改变迁移和不可变契约，全仓回归仍属未执行边界。没有操作真实图库或原文件，没有提交、推送。浏览器不是本次后端变更的必要检查；先前维护页面浏览器验收仍待用户确认。升级后应用沿正常迁移过程从 49 升到 50；清理仍需用户授权及现有资格复核。

## 用户测试及 Terra High 有界复核

用户反馈“测试了可以删除”，未逐项说明覆盖的来源、媒体类型或保护边界。按用户要求，Terra High 独立静态抽查 Schema 49/50、授权候选及恢复、地点引用保护、向量确认屏障和相关 UI 结果路径，未发现有具体依据的新问题。该复核未运行测试或浏览器，也未覆盖完整 diff 与全部测试，不等同于全受影响面审查或整卡 PASS；强关联人工信息删除或隐藏尚未实现，不在此次复核范围。

提交前说明：两份此前未跟踪的迁移 SQL 最后一行使用 CRLF，之前的普通 `git diff --check` 未覆盖它们；暂存后默认检查会把该 CR 标为空白。考虑迁移可能已用于用户数据库，保持文件原样；`git -c core.whitespace=cr-at-eol diff --cached --check` 通过。

## 撤销精简后的关联清理基线

当前版本的 retention、人物操作和地点 API 隔离组合 85/85（`test-results/retention-associated-baseline.xml`）。这是改动前基线，不代表人工关联清理已实现。地点与人物操作记录仍承担幂等重放；本轮仅更新任务卡的现状和实施边界，没有修改产品清理行为。未操作真实图库。

## 关联信息清理目标回归（进行中）

新增隔离回归 `tests/integration/test_p4_retention_associated_cleanup.py`，覆盖两张资产、收藏、普通合集成员和原请求回执。当前执行 `pytest tests/integration/test_p4_retention_associated_cleanup.py -q --junitxml=test-results/retention-associated-target-initial.xml` 失败：目标失效资产仍被收藏/合集保护跳过（预期完成 1，实际 0）。这是尚未实现需求的真实失败，未跳过、未弱化；回执检查仅检查记录未改，尚不是完整 API 幂等重放验证。尚需实现并补齐共享人物、地点、离线、恢复和故障等覆盖，不能标 PASS。未操作真实图库。

本轮续做：目标回归改为在清理后调用真实 `edit_members` 幂等重放，并检查另一资产和外键。`test-results/retention-associated-replay-r2.xml` 仍失败在清理完成数（收藏和合集仍受保护），因此重放断言尚未执行；Ruff 通过。没有更改产品清理逻辑，关联清理未完成。

## 关联清理续做：未完成

已实现通过安全复核的手动清理同时删除目标收藏与普通合集成员，并在同一事务更新收藏版本、合集成员数和版本；保留其他照片与既有请求重放回执。自动清理暂对这两类关联继续阻断，地点、人物及其他人工关联仍按原规则保护。本轮是未完成的增量，不能视为最终交付。

隔离测试 `retention-associated-incremental-r2.xml`：2 passed、1 failed；失败为用户要求的自动清理仍未开放，原测试保留。受影响组合 `retention-associated-consumers-r1.xml`：92 passed、11 failed，其中 UI 文案和资源版本两项按新行为更新后 `retention-associated-ui-r2.xml` 15/15；其余 9 项涉及原收藏/合集保护假设及相关安全回归，仍未核对修复，不得标 PASS。手动测试验证其他照片、合集计数、原请求重放及注入失败回滚；尚未覆盖完整风险面。Ruff、Node 语法与 diff-check 通过。未操作真实图库、未提交推送。用户自行浏览器验收仍待完成。

续测：`retention-associated-manual-r3.xml` 3/3，包括手动收藏/合集关联清理、其他资产及原请求幂等重放、注入失败回滚和离线来源保留；自动关联目标仍未开放，地点/人物及受影响 9 项旧测试仍待处理。用户要求 CLI，未进行浏览器验收。

## 关联清理测试续做（仍未完成）

受影响 retention、收藏、合集和界面组合 `retention-associated-consumers-r3.xml`：103/103，exit 0。原保护测试改用仍受保护的搜索反馈，保留批量跳过、清理中途出现保护时的屏障撤销和向量修复断言；收藏及合集预览断言改为当前手动清理语义。首次复跑仍有一项因搜索反馈被统计为其他跳过，已修正分类并完整复跑通过。Ruff 与 diff-check 通过。自动关联清理目标测试仍未通过；地点、人物关联和共享回执清理尚未实现，旧结果不能因此视为全任务通过。未操作真实图库、未提交推送。

## 自动清理收藏和普通合集关联（增量，未完成整卡）

自动模式已对收藏和普通合集关联复用手动清理事务，仍需首次可信失效满 30 天及到期后各在线来源成功复核、无有效副本、无未知引用/活动任务，零位置不进入自动任务。仅目标照片的收藏/成员被清理，关联计数、版本及其他成员保留；既有请求回执用于原结果重放，不重写其他照片。地点、人物和其他受保护人工引用仍阻断，本项没有完成。

隔离 JUnit：`retention-associated-auto-consumers-r1.xml` 108/108；`retention-associated-auto-r3.xml` 6/6，包括自动 30 天资格、恢复副本、故障回滚后重试、手动和离线、其他资产及原请求重放。两组重叠，不是全仓；Ruff、Node 语法及 diff-check 通过。用户自行浏览器验收，未访问真实图库，未提交推送。

## 地点关联目标回归（未完成）

新增双照片同一地点批量请求的隔离回归，要求清理失效照片后保留另一张地点及原请求重放。首次夹具未使用有效地点目录而失败，已改用项目合成地点夹具；`retention-associated-place-target-r2.xml` 现复现实际阻断：失效照片被人工地点归属及操作历史保护。目标清理尚未实现，重放断言因此尚未执行；不得标 PASS。未操作真实图库。


## FINAL-CLEANUP-A 续作（2026-12-17）

手动、单项及自动任务沿用既有资产屏障、来源与扫描证据、20 项批次、向量确认、最终事务及恢复机制；缺失资产的收藏、普通和智能合集关联、资产标签备注、地点关联与人脸/人物关联按目标资产清除。人物与地点实体、其他照片、人物级隐藏状态及其他合集成员保留；失效人物封面清空并通过现有封面读取逻辑回退。仍阻断有效副本、离线或异常来源、活动任务、未知或跨资产异常引用、未确认的向量及不可安全解除的搜索反馈历史。此处的标签及备注表在当前 Schema 不存在，已用合成兼容表验证；未声称提供新的标签功能。

自动清理仍需可信失效满 30 天及所有来源到期后成功复核。Schema 51 将旧自动开关关闭，开启新版规则需用户在现有入口确认；旧自动任务未确认前不恢复。旧手动在途任务按旧保护规则恢复，不扩大原授权。零位置缺乏可信注销观察依据，仅支持明确授权的手动清理，不以创建或发现时间伪造观察期。用户确认新手动任务时可接替暂停的旧自动任务，旧屏障由新任务重新复核；不会扩展旧任务授权。

地点操作项与旧不可变历史有外键/触发器限制，Schema 51 在受控事务门禁下按资产删除相关项，并为受影响批次保存原响应，保证幂等及其余成员；人脸关联操作快照保留供原请求重放。添加人脸合集按资产及人脸索引以界定跨资产异常引用，不增加服务。物理缓存继续使用原来的应用停止后回收路径，不删除原文件；搜索反馈拥有独立不可变和幂等契约，暂保留阻断。

CLI 隔离验证：受影响地点、搜索文档、人物操作、面部纠错、人物拆分、Live Photo、备份组合 `retention-consumers-r1.xml` 91/91；旧任务升级权限及故障注入增量 `retention-final-r5.xml` 21/21；中间组合 `retention-final-r4.xml` 1 项失败系测试注入替身缺少新增参数，已修正并由 r5 复跑。新库、Schema 50 升级与注入迁移失败回滚包含在迁移测试中；主组合最终复跑见下方结果。未使用真实图库。用户自行浏览器验收；按新卡的 AGENTS.md 要求独立 DS-H 审查待完成，因此本项不标 PASS。未跑全仓及 30 万专项。

定向回归过程保留原失败证据：r3 的旧迁移授权期望未包含 `PRE51:` 前缀，已更新并由 r5 复测；r4 的故障注入替身未接收新参数，已修复并由 r5/r7 复测；takeover-r1 夹具将屏障时间设置在固定测试时钟之后，已修正并由 takeover-r2/r7 复测。新增自动授权在开始和最终事务内检查，撤销授权后不能继续提交；手动接替暂停的自动任务时继续复用并复核现有屏障。

复现命令（隔离测试数据）：`uv run pytest -q tests/integration/test_p4_retention_associated_cleanup.py tests/integration/test_p4_library_retention.py tests/integration/test_p4_photo_smart_collections.py tests/integration/test_p4_favorites_core.py tests/integration/test_p4_photo_collections.py tests/integration/test_p4_storage_ui.py tests/unit/test_photo_view_info_ui.py tests/unit/test_catalog_migrations.py --basetemp=.pytest-tmp/retention-final-r8 --junitxml=test-results/retention-final-r8.xml`，以及 `uv run pytest -q tests/integration/test_p2_place_api.py tests/integration/test_p2_search_documents.py tests/integration/test_p3_face_correction_lifecycle.py tests/integration/test_p3_face_redetection_decisions.py tests/integration/test_p3_person_operations.py tests/integration/test_p3_person_split_lifecycle.py tests/integration/test_live_photo_discovery.py tests/integration/test_p4_05_backup_restore.py --basetemp=.pytest-tmp/retention-consumers-r1 --junitxml=test-results/retention-consumers-r1.xml`；使用 `UV_CACHE_DIR=.uv-cache`。Ruff、Node 语法及 `git diff --check` 通过。

最终主组合 `retention-final-r8.xml`：172/172 通过。另受影响消费者组合 `retention-consumers-r1.xml` 91/91（覆盖有重叠，不合并冒称全仓）。浏览器用户自验及新卡要求的独立 DS-H 工程审查未完成，真实图库、容量和真实浏览器性能未验证。

## 用户追加 Terra High 独立复核

Terra High 对本次受影响面作静态复核：检查授权/任务状态、资格屏障、关联及其他资产隔离、地点和人物操作重放、前端资源差异、生产调用、0051 迁移和故障测试。发现自动任务接替后可能复活、关闭授权时误跳过候选，以及搜索反馈按资产查询缺少索引；均已修复，复看未再发现具体阻塞项。复核人未独立执行测试，未验证浏览器、真实图库或容量性能；用户指定 Terra High，非 DS-H 模型审查。

复核后的组合证据：`retention-review-final-r2.xml` 174/174、`retention-review-consumers-r2.xml` 91/91；之后仅增加 0051 反馈资产索引和相关查询计划断言，并扩展暂停测试，增量 `retention-index-review-r1.xml` 25/25、`retention-review-batch-r1.xml` 4/4。各组有重叠，属于基线加增量证据，不是单次最终全量测试。迁移升级/失败回滚与反馈查询计划包含在增量测试中。完整浏览器验收由用户执行；不声明真实图库或 30 万容量测试。
