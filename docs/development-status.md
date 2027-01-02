# 开发状态（当前摘要）
## 1. 当前项目基线
- **P4-MEMORIES-CACHE-IO-A — IMPLEMENTED / VALIDATION PENDING**。回忆缓存独立读写，慢盘不占公共目录线程。CLI 116 项通过，独立 Sol / low 复看完成，浏览器由用户验收。[任务卡](tasks/P4-MEMORIES-CACHE-IO-A.md) · [报告](reports/P4-MEMORIES-CACHE-IO-A.md)
- **P4-HDD-GPU-RESPONSIVENESS-A — IMPLEMENTED / VALIDATION PENDING**。限制前台 GPU 等待并响应取消，隔离浏览媒体磁盘访问。CLI 组合 839 通过，4 项无权重跳过，1 项扩展失败在基线复现。独立 Sol / low 复看完成，浏览器由用户验收。[任务卡](tasks/P4-HDD-GPU-RESPONSIVENESS-A.md) · [报告](reports/P4-HDD-GPU-RESPONSIVENESS-A.md)
- 复核路由：自 2026-12-19 起默认使用**独立子代理 Sol / low（Sol L）复核**，取代旧的 DS-H 等复核模型指定；风险范围和验收要求不变，历史及待完成证据不追认。详见[执行策略 V3.1](../个人图片搜索系统_V3.1_Codex_DeepSeek_开发执行策略.md)。
- 源码发布准备：应用和包版本已改为 **0.8.5**，发布准备已提交并推送、尚未发布；当前工作区 Catalog Schema **58（隔离升级已验，未操作真实库）**，API **v1**。此前完整回归基线为 `c05228b`；多项改动已合入主分支，契约修订已于 `48f0708` 提交并推送，此前发布准备的完整回归按用户要求中止，正式发布仍待用户验收。
- 发布状态：CHANGELOG 已准备 0.8.5 个人源码测试版，源码预发布尚未创建；用户反馈已测试脚本可以生成 Windows 发布包；产物对应提交、版本及冒烟覆盖尚未确认。0.8.0 发布报告记载 GitHub Release 页面待确认，详见[报告](reports/P4-RELEASE-080.md)。
- 完整回归：2026-12-18 首轮 **4443 passed、102 failed、52 skipped**；后续基线加增量已复测关闭所有首轮失败，契约修订已有独立受影响面审查，聚焦复核已完成，指定模型审查仍待完成，详见[发布报告](reports/P4-RELEASE-085.md)。
- 最近交接证据：时间轴定向组合 105/105，后续增量 5/5 和 6/6；更宽组合仍有 6 项未修改搜索测试桩失败，详见[时间轴报告](reports/P4-PHOTO-MEMORIES-TIMELINE-A.md)。
- 主要验收边界：未验证真实图库、30 万容量、真实 GPU/最低配置或干净 Windows 主机；按任务范围验收，不视为发布资格。
- **P4-BROWSE-CARDS-C — IMPLEMENTED / VALIDATION PENDING**。普通照片卡统一文字层级、间距与同行高度，已修正地图时间下方空行。初版 580 项、修正后定向 107 项通过，独立复核完成。浏览器由用户验收。[任务卡](tasks/P4-BROWSE-CARDS-C.md) · [报告](reports/P4-BROWSE-CARDS-C.md)
- **P4-BROWSE-CARDS-B — IMPLEMENTED / VALIDATION PENDING**。搜索显示匹配原因及原排名，文件夹精简路径，合照标目标头像，地点、地图和旅行补地名与来源。CLI 定向 808 项通过，独立复核完成。浏览器由用户验收。[任务卡](tasks/P4-BROWSE-CARDS-B.md) · [报告](reports/P4-BROWSE-CARDS-B.md)
- **P4-BROWSE-CARDS-A — IMPLEMENTED / VALIDATION PENDING**。地点确认绑定所示候选并重核，修正收藏、合集、事件与随机卡片。CLI 532 项通过，UI 收尾复跑 287 项通过，独立复核完成。浏览器由用户验收。[任务卡](tasks/P4-BROWSE-CARDS-A.md) · [报告](reports/P4-BROWSE-CARDS-A.md)
- **P4-TIMELINE-CONTINUOUS-A — IMPLEMENTED / VALIDATION PENDING**。公共时间轴同组跨页连排，修复上翻重复标题及回收后续页缺标题。CLI 330 项通过，独立复核完成，用户反馈浏览器简单测试可以，覆盖未逐项说明。[任务卡](tasks/P4-TIMELINE-CONTINUOUS-A.md) · [报告](reports/P4-TIMELINE-CONTINUOUS-A.md)
- **P4-UI-EXPERIENCE-E — IMPLEMENTED / VALIDATION PENDING**。第四批八项已处理，修复地图首尾短页恢复。CLI 定向 375 项通过，三项旧地图失败已关闭。独立复核完成，桌面由用户验收。[任务卡](tasks/P4-UI-EXPERIENCE-E.md) · [报告](reports/P4-UI-EXPERIENCE-E.md)
- **P4-UI-EXPERIENCE-D — IMPLEMENTED / VALIDATION PENDING**。第三批优化桌面工具栏、年月动作与日期条占位。CLI 276 项通过，独立复核完成，1920×1080 起由用户验收。[任务卡](tasks/P4-UI-EXPERIENCE-D.md) · [报告](reports/P4-UI-EXPERIENCE-D.md)
- **P4-UI-EXPERIENCE-C — IMPLEMENTED / VALIDATION PENDING**。第二批明确选择、保存和返回范围，修复地点跨页固定后勾选不同步。CLI 组合 436 通过，当时两项地图失败已在第四批关闭。独立复核完成，桌面由用户验收。[任务卡](tasks/P4-UI-EXPERIENCE-C.md) · [报告](reports/P4-UI-EXPERIENCE-C.md)
- **P4-UI-EXPERIENCE-B — IMPLEMENTED / VALIDATION PENDING**：第一批来源、搜索、事件与地图提示已调整。CLI 329 项通过，独立复核完成，1920×1080 起由用户验收。[任务卡](tasks/P4-UI-EXPERIENCE-B.md) · [报告](reports/P4-UI-EXPERIENCE-B.md)
- **P4-SEARCH-BROWSE-RETURN-C — IMPLEMENTED / VALIDATION PENDING**：普通时间轴从搜索后退可恢复筛选、位置与临时选择。CLI 164 项通过，当时三项旧失败已在 UI 第二、四批复测关闭。独立复核完成，浏览器由用户验收。[任务卡](tasks/P4-SEARCH-BROWSE-RETURN-C.md) · [报告](reports/P4-SEARCH-BROWSE-RETURN-C.md)
- **P4-FOREGROUND-IO-B — IMPLEMENTED / VALIDATION PENDING**：ab1f852 已推送。原盘核验移出主事件循环，搜索与目录读取分开调度，实况照片复用已校验句柄。搜索 354 项、媒体并发 220 项、延迟对照 5 项通过，独立复核完成。浏览器由用户验收。[任务卡](tasks/P4-FOREGROUND-IO-B.md) · [报告](reports/P4-FOREGROUND-IO-B.md)
- **P4-TIMELINE-PERF-A — IMPLEMENTED / VALIDATION PENDING**：默认时间轴首页改用索引，日期统计与导航复用月份汇总，按日期定位减少重复计数。CLI 210 项、补强后 11 项及合成对照通过，独立复核完成。浏览器由用户验收。[任务卡](tasks/P4-TIMELINE-PERF-A.md) · [报告](reports/P4-TIMELINE-PERF-A.md)
- **P4-REVIEW-FIXES-B — IMPLEMENTED / VALIDATION PENDING**：排名搜索省去范围 ID 读取，修正上限提示，断开后停止后续计算，视频人脸按组取帧。CLI 514 项通过，独立复核完成。补充资源 15 通过、1 项旧首页断言基线复现。浏览器由用户验收。[任务卡](tasks/P4-REVIEW-FIXES-B.md) · [报告](reports/P4-REVIEW-FIXES-B.md)。
- **P4-PHOTO-DATE-NAVIGATION-POSITION-A — IMPLEMENTED / VALIDATION PENDING**：时间轴、精彩事件、收藏、人物窗口、时间搜索和稳定智能合集已接入；受影响组合及增量验证、合成性能和独立复核已完成；导航条首尾消失经用户复验已改善；末页滑块问题修复后用户反馈简单测试可以。首屏及连续分页位置回归补强 37 项及本地恢复测试通过，用户反馈浏览器简单测试可以（覆盖未逐项说明）；其他浏览器场景及真实图库性能待验。[任务卡](tasks/P4-PHOTO-DATE-NAVIGATION-POSITION-A.md) · [报告](reports/P4-PHOTO-DATE-NAVIGATION-POSITION-A.md)。
- **P2-PHOTO-EVENTS-HOME-BASE-IDEMPOTENCY-A — IMPLEMENTED / VALIDATION PENDING**：常住地无变化时不写入或增加版本，避免无谓重放；定向 108 项及重放相关 46 项通过，独立 Sol / low 复核完成；用户浏览器和真实图库待验。[任务卡](tasks/P2-PHOTO-EVENTS-HOME-BASE-IDEMPOTENCY-A.md) · [报告](reports/P2-PHOTO-EVENTS-HOME-BASE-IDEMPOTENCY-A.md)。
- **P4-PHOTO-EVENTS-HOME-BASE-A — IMPLEMENTED / VALIDATION PENDING**：常住地设置与旅行首尾裁剪已接入，原分组判断旅行；合成摘要重放、成员、人工决定和旧基线测试及独立 Sol / low 复核完成。用户浏览器、真实图库、部分恢复场景和重放 75ms/400 条预算待验。[任务卡](tasks/P4-PHOTO-EVENTS-HOME-BASE-A.md) · [报告](reports/P4-PHOTO-EVENTS-HOME-BASE-A.md)。
- **P4-VIDEO-BEIJING-TIME-C — IMPLEMENTED / VALIDATION PENDING**：迁移期视频时间的共享发布、排序及完成通知已实施；独立复核问题已修并复看；完整回归 5505 通过、30 失败、51 跳过，30 项均复现于基线，其中 1 项夹具已修并重跑通过；剩余 29 项未关闭。迁移期间合成查询变慢，真实图库和用户浏览器待验。[任务卡](tasks/P4-VIDEO-BEIJING-TIME-C.md) · [报告](reports/P4-VIDEO-BEIJING-TIME-C.md)。
- **P4-PHOTO-EVENTS-STABLE-WINDOW-A — IMPLEMENTED / VALIDATION PENDING**：90 天统计锚点持久化，兼容旧快照、未完成重放及确认重整；最终事件受影响组合 277 项通过，独立 Sol / low 复核及修复后复看完成；整理中禁用重整按钮，页面脚本 31 项通过；用户浏览器、真实图库及部分场景待验。[任务卡](tasks/P4-PHOTO-EVENTS-STABLE-WINDOW-A.md) · [报告](reports/P4-PHOTO-EVENTS-STABLE-WINDOW-A.md)。
- **P4-VIDEO-BEIJING-TIME-B — IMPLEMENTED / VALIDATION PENDING**：启动后台自动修正旧视频、Schema 54 地图缓存和时间过渡处理已实施；完整回归先有 73 项失败，修正地点兼容后剩余 29 项均在基线复现。最终增量 547 通过、1 项基线失败；独立复核发现问题已修，末次复看因额度限制未完成，性能和用户浏览器待验。[任务卡](tasks/P4-VIDEO-BEIJING-TIME-B.md) · [报告](reports/P4-VIDEO-BEIJING-TIME-B.md)。
- **P4-VIDEO-BEIJING-TIME-A — IMPLEMENTED / VALIDATION PENDING**：北京时间、分批位置修正和无效时间一致性已实施，独立 Sol / low 复核问题已修并复看；最终受影响 281 项通过，快速扫描 23 通过、1 项基线失败未关闭。历史全量 5455 通过、29 失败（基线全复现）、51 跳过；真实图库、浏览器及规模体验待验。[任务卡](tasks/P4-VIDEO-BEIJING-TIME-A.md) · [报告](reports/P4-VIDEO-BEIJING-TIME-A.md)。
- **P4-PHOTO-VIEWER-RETURN-UNIFY-A — IN PROGRESS / VALIDATION PENDING**：公共查看器历史与时间轴返回及精彩事件分页上限修复已实施，独立 Sol / low 复核并修复；基线复现 7 项既有失败，增量 84 项通过；用户反馈浏览器简单测试 OK（覆盖未逐项说明）；完整组合和请求数对照仍待完成。[任务卡](tasks/P4-PHOTO-VIEWER-RETURN-UNIFY-A.md) · [报告](reports/P4-PHOTO-VIEWER-RETURN-UNIFY-A.md)。
- **P4-PHOTO-EVENTS-INCREMENTAL-A — SIMPLIFIED / VALIDATION PENDING**：已过滤候选查看及恢复已接入，自动化和独立复核完成，用户浏览器待验；全相册视频时间问题待专项核查。按日期扫描、摘要复用、旧缓存保护、暂停及确认重整已接入；独立复核问题已修并复看，受影响组合及清理后增量通过。完整回归 5511 通过、33 失败、51 跳过：其中 29 项在隔离基线复现，3 项定向重跑通过，1 项测试清单已修复；未称全套通过。用户负责浏览器及真实图库验收，大图库内存和耗时未验证。[任务卡](tasks/P4-PHOTO-EVENTS-INCREMENTAL-A.md) · [报告](reports/P4-PHOTO-EVENTS-INCREMENTAL-A.md)。
- **P4-PHOTO-EVENTS-ROUTINE-FILTER-A — IMPLEMENTED / VALIDATION PENDING**：按 90 天窗口整理全部历史、日常过滤和人工恢复已接入；188 项受影响测试及独立复核完成，用户浏览器和真实图库待验；16 MiB 缓存容量边界见报告，用户取消 30 万测试。[任务卡](tasks/P4-PHOTO-EVENTS-ROUTINE-FILTER-A.md) · [报告](reports/P4-PHOTO-EVENTS-ROUTINE-FILTER-A.md)。

- **P4-PHOTO-DATE-NAVIGATION-A — REPAIR / USER VERIFICATION PENDING**：用户反馈精彩事件查看器退出后未定位当前照片；已调整焦点与返回复查，定向 27 项通过，待用户浏览器复测。[任务卡](tasks/P4-PHOTO-DATE-NAVIGATION-A.md) · [报告](reports/P4-PHOTO-DATE-NAVIGATION-A.md)。

- **P4-LIBRARY-CLASSIFICATION-PROGRESS-A — IMPLEMENTED / VALIDATION PENDING**：建库分类累计、本轮、已保存与登记状态已接入；指定组合 223 项、前端及分类增量 132 项通过，独立 Sol / low 复核完成；用户浏览器、真实图库及实际进程重启待验。[任务卡](tasks/P4-LIBRARY-CLASSIFICATION-PROGRESS-A.md) · [报告](reports/P4-LIBRARY-CLASSIFICATION-PROGRESS-A.md)。

- **P4-FACE-RESILIENCE-A — IMPLEMENTED / VALIDATION PENDING**：限时续租、单图阶段及超时检查已实施；任务卡、调度器及产物组合 268 通过、16 项真实权重跳过，守卫和故障增量 45 通过，人脸 Scheduler 产物接管及独立测试进程退出恢复已验证；用户浏览器、实际图库及完整应用重启待验。[任务卡](tasks/P4-FACE-RESILIENCE-A.md) · [报告](reports/P4-FACE-RESILIENCE-A.md)。

- **P4-LIBRARY-CLASSIFICATION-RESUME-A — IMPLEMENTED / VALIDATION PENDING**：语义分类持久断点、事务失效及单库/全局恢复已实施；合成恢复和独立 Sol / low 复核完成；两项回归基线失败、用户浏览器及实际进程重启待验。[任务卡](tasks/P4-LIBRARY-CLASSIFICATION-RESUME-A.md) · [报告](reports/P4-LIBRARY-CLASSIFICATION-RESUME-A.md)。

- **P4-PHOTO-EVENTS-CONTINUOUS-SCAN-A — IMPLEMENTED / VALIDATION PENDING**：自动跨窗口整理及停止已接入；事件详情忙碌重试修复后 36 项通过、独立复核完成，用户反馈简单测试可以（覆盖未逐项说明）；6 项窗口旧测试在 HEAD 复现，其他真实图库场景待验。[任务卡](tasks/P4-PHOTO-EVENTS-CONTINUOUS-SCAN-A.md) · [报告](reports/P4-PHOTO-EVENTS-CONTINUOUS-SCAN-A.md)。

- **P4-PHOTO-TIMELINE-INITIAL-PAGING-F1 — IMPLEMENTED / VALIDATION PENDING**：修复首屏及滚动续页触发缺口，受影响组合 53 项及测试增量 5 项通过，独立 Sol low 复核问题已修并复看；隔离浏览器启动受工作区规则阻挡，用户打包场景原因及复测待确认。[任务卡](tasks/P4-PHOTO-TIMELINE-INITIAL-PAGING-F1.md) · [报告](reports/P4-PHOTO-TIMELINE-INITIAL-PAGING-F1.md)。

- **P4-PHOTO-EVENTS-DETAIL-READ-OPT-A — IMPLEMENTED / VALIDATION PENDING**：展示快照、单事件读取、时间轴首批和忽略导航已实施；独立复核修复、受影响测试及合成对照见报告；专项验证已补，用户浏览器待验。[任务卡](tasks/P4-PHOTO-EVENTS-DETAIL-READ-OPT-A.md) · [报告](reports/P4-PHOTO-EVENTS-DETAIL-READ-OPT-A.md)。

- **P4-PHOTO-EVENTS-ENRICHMENT-A — IMPLEMENTED / VALIDATION PENDING**：已支持照片及 MP4 事件、分批历史扫描、公共时间轴、封面、已忽略事件独立页与恢复和全事件人物；浏览器历史定向 38 项通过，v7 需重新整理，缓存容量、浏览器及地名包冷校验待验。[任务卡](tasks/P4-PHOTO-EVENTS-ENRICHMENT-A.md) · [报告](reports/P4-PHOTO-EVENTS-ENRICHMENT-A.md)。

- **P4-PHOTO-EVENTS-DEDUP-UI-A — IMPLEMENTED / VALIDATION PENDING**：精确区间去重、分类和时间地点展示已实施；受影响测试及合成性能对照见报告，用户浏览器及地名包冷校验待完成，独立复核与修复见报告。[任务卡](tasks/P4-PHOTO-EVENTS-DEDUP-UI-A.md) · [报告](reports/P4-PHOTO-EVENTS-DEDUP-UI-A.md)。

- **P4-PHOTO-EVENTS-LOCATION-CLOSEOUT-A — IMPLEMENTED / VALIDATION PENDING**：事件精选照片实时地点摘要已接入，30 万合成地点密度测量、246 项受影响组合及 3 项增量通过；独立复核及修复后复看完成；用户浏览器和地名包冷校验性能待验。[任务卡](tasks/P4-PHOTO-EVENTS-LOCATION-CLOSEOUT-A.md) · [报告](reports/P4-PHOTO-EVENTS-LOCATION-CLOSEOUT-A.md)。

- **P4-MEDIA-DISPLAY-ELIGIBILITY-A — IMPLEMENTED / VALIDATION PENDING**：用户取消自动隐藏，照片浏览新增“无法浏览”候选入口，按需读取已有失败记录；受影响测试通过，用户浏览器验收待完成。[任务卡](tasks/P4-MEDIA-DISPLAY-ELIGIBILITY-A.md) · [报告](reports/P4-MEDIA-DISPLAY-ELIGIBILITY-A.md)。

- **P4-PHOTO-EVENTS-A — IMPLEMENTED / VALIDATION PENDING**：事件发现、分批缓存、分页和普通合集保存已接入；新增扫描数量和日期显示，受影响组合 324 项通过，独立复核问题已修复并复看通过，用户浏览器验收待完成。[任务卡](tasks/P4-PHOTO-EVENTS-A.md) · [报告](reports/P4-PHOTO-EVENTS-A.md)。

- **MWS-CLOSEOUT-A — IMPLEMENTED / VALIDATION PENDING**：共享模型路径、安装保护及管理界面已实施；独立复核完成，受影响测试通过；完整回归 15 项失败均在基线复现，最终状态修正已增量复验。用户浏览器、真实模型与冻结包待验。[任务卡](tasks/MWS-CLOSEOUT-A.md) · [报告](reports/MWS-CLOSEOUT-A.md)。

- **P4-PHOTO-BATCH-EXPORT-RESUME-CLOSEOUT-A — IMPLEMENTED / VALIDATION PENDING**：图库改名和目标缺失续导已修复；118 项受影响测试通过（含 ZIP），独立复核及限制见报告；浏览器及真实图库由用户验收。[任务卡](tasks/P4-PHOTO-BATCH-EXPORT-RESUME-CLOSEOUT-A.md) · [报告](reports/P4-PHOTO-BATCH-EXPORT-RESUME-CLOSEOUT-A.md)。

- **MWS — 多图库工作空间 — IMPLEMENTED / VALIDATION PENDING**：启动选择、原库原地登记、新库独立目录、任务退出和基本隔离已接入；选择页已复用相册主题样式，定向 8 项通过。合成双库启动/重启通过，独立复核发现的兼容问题已修复并复看；用户反馈简单浏览器测试可以（覆盖未说明），真实图库、冻结包待验。[任务卡](tasks/MWS-IMPLEMENTATION.md) · [报告](reports/MWS-MULTI-WORKSPACE.md)

- **P4-PHOTO-BATCH-EXPORT-A — IMPLEMENTED / VALIDATION PENDING**：窗口改为可终止的独立进程，目录及 ZIP 按日期命名；148 项受影响测试及增量通过，独立复核完成；用户反馈实测可以（未逐项说明覆盖），冻结包及其他未明确覆盖项待验。[任务卡](tasks/P4-PHOTO-BATCH-EXPORT-A.md) · [报告](reports/P4-PHOTO-BATCH-EXPORT-A.md)。

- **P4-RAW-FOREGROUND-PROMOTION-A — IMPLEMENTED / VALIDATION PENDING**：同任务前台提升媒体等待与 RAW ticket，独立 GPT-6.2-Sol / low 复核问题已修并复看，定向组合 132 项通过；用户浏览器及真实 RAW 体验待验。[任务卡](tasks/P4-RAW-FOREGROUND-PROMOTION-A.md) · [报告](reports/P4-RAW-FOREGROUND-PROMOTION-A.md)。

- **P4-RAW-THUMBNAIL-RESPONSIVENESS-A — IMPLEMENTED / VALIDATION PENDING**：RAW 公平调度、查看器资源保护及发布协调已实施，受影响组合和独立 Sol / low 复核完成；真实 RAW 压力对照、P95、退出和用户浏览器待验，未提交。[任务卡](tasks/P4-RAW-THUMBNAIL-RESPONSIVENESS-A.md) · [报告](reports/P4-RAW-THUMBNAIL-RESPONSIVENESS-A.md)。

- **图库建库选项移除 — USER CHECKED**：页面建库和同步固定原图裁脸，定向 2 项通过；用户反馈简单检查 OK（覆盖未逐项说明）。[报告](reports/P4-UI-PERSONAL-ALBUM-SIMPLIFY-C.md)。

- **P4-UI-GLOBAL-CONSISTENCY — IMPLEMENTED / VALIDATION PENDING**：完成顶部标题、搜索位置和首行对齐，37 项 CLI 通过；人物分类控件已移回目录左上方，8 项定向测试通过，用户自行浏览器验收待反馈；最终布局、两项基线失败、地图 SDK、请求性能及截图文件仍待验。[任务卡](tasks/P4-UI-GLOBAL-CONSISTENCY.md) · [报告](reports/P4-UI-GLOBAL-CONSISTENCY.md)。

- **P4-BUILD-REDUNDANT-WORK-A — IMPLEMENTED / VALIDATION PENDING**：拍摄时间候选按 ID 分批并保持单快照及全部位置，合成对照和 286 项测试通过、独立 Sol / low 复核完成；用户真实图库、暂停继续及浏览器验收待反馈。[任务卡](tasks/P4-BUILD-REDUNDANT-WORK-A.md) · [报告](reports/P4-BUILD-REDUNDANT-WORK-A.md)。

- **P4-PHOTO-EFFECTIVE-TIME-A — IMPLEMENTED / VALIDATION PENDING**：Schema 52、自动回填及主要时间入口已接入；全量失败已对账，独立 Sol / low 复核问题已修并复看，最后受影响组合 313 项通过；用户浏览器、真实图库及规模性能待验。[任务卡](tasks/P4-PHOTO-EFFECTIVE-TIME-A.md) · [报告](reports/P4-PHOTO-EFFECTIVE-TIME-A.md)。

- **P4-PERSON-AVATAR-AFTER-FACE-WRITE-A — IMPLEMENTED / VALIDATION PENDING**：单独人脸整理后以有效相册摘要刷新头像，53 项 CLI 通过、独立复看无阻断，用户浏览器待验。[任务卡](tasks/P4-PERSON-AVATAR-AFTER-FACE-WRITE-A.md) · [报告](reports/P4-PERSON-AVATAR-AFTER-FACE-WRITE-A.md)。

- **P4-PERSON-INBOX-REPLAY-PERF-A — IMPLEMENTED / VALIDATION PENDING**：有界锚点恢复及双向分页已实施，独立 Sol / low 复看无剩余代码阻断；基线静态断言已按现有上下文恢复契约修正，受影响组合 180 项通过并独立复核；用户浏览器及真实图库待验。[任务卡](tasks/P4-PERSON-INBOX-REPLAY-PERF-A.md) · [报告](reports/P4-PERSON-INBOX-REPLAY-PERF-A.md)。

- **P4-PHOTO-CONTEXT-FOLDER-BROWSE-A-F1 — IMPLEMENTED / VALIDATION PENDING**：关联范围、定位重试、重复加载和图库选择器收尾；时间文案和查看器关联区域按用户反馈修正，用户反馈菜单布局测试可以（覆盖未逐项说明），定向组合通过，扩展组合旧失败已在基线复现；独立复核及用户浏览器验收状态见报告。[任务卡](tasks/P4-PHOTO-CONTEXT-FOLDER-BROWSE-A-F1.md) · [报告](reports/P4-PHOTO-CONTEXT-FOLDER-BROWSE-A-F1.md) · [原报告](reports/P4-PHOTO-CONTEXT-FOLDER-BROWSE-A.md)。

- **P4-API-RESPONSIVENESS-A — IMPLEMENTED / VALIDATION PENDING**：扫描及建库轮询、只读取消、详情尺寸和地点候选分阶段读取已实施；201 项受影响组合及独立复核完成，剩余同步路径和超载边界见报告，用户浏览器/实际退出待验。[任务卡](tasks/P4-API-RESPONSIVENESS-A.md) · [报告](reports/P4-API-RESPONSIVENESS-A.md)。

- **P4-MEDIA-READ-PERFORMANCE-A — IMPLEMENTED / VALIDATION PENDING**：公共媒体读取与 Live Photo 无候选探测优化已实施；受影响组合及独立 Sol low 复核完成，用户浏览器、实际退出及真实环境体验待验；部分原有媒体同步操作保留。[任务卡](tasks/P4-MEDIA-READ-PERFORMANCE-A.md) · [报告](reports/P4-MEDIA-READ-PERFORMANCE-A.md)。

- **P4-PERSON-INBOX-ORGANIZE-LATENCY-A — IMPLEMENTED / VALIDATION PENDING**：轻量选组与保存反馈已实施，129 项及复核修复增量通过；最后修复的独立复看因额度受限待完成，单脸偶发卡顿专项按用户要求暂缓，浏览器由用户验收，极端单照片大组资格判断可能额外扫描。[任务卡](tasks/P4-PERSON-INBOX-ORGANIZE-LATENCY-A.md) · [报告](reports/P4-PERSON-INBOX-ORGANIZE-LATENCY-A.md)。

- **P4-CATALOG-IO-PRIORITY-UNIFY-A1-F1 — IMPLEMENTED / VALIDATION PENDING**：分类安全暂停及等待诊断已实施；受影响回归、性能对照和复核详见报告，完整性能证据、用户真实图库/浏览器验收待完成，15 分钟原因未证实。[任务卡](tasks/P4-CATALOG-IO-PRIORITY-UNIFY-A1-F1.md) · [报告](reports/P4-CATALOG-IO-PRIORITY-UNIFY-A1-F1.md)。

- **P4-CATALOG-IO-PRIORITY-UNIFY-A1 — IN PROGRESS / VALIDATION PENDING**：暂停批次与模型槽等待已局部优化，Sol / low 复核问题已修并复看；用户实际测试反馈暂停等待至少 15 分钟后才生效，原因及测试版本未确认；普通 SQLite 写锁等待按用户要求不做大改。[任务卡](tasks/P4-CATALOG-IO-PRIORITY-UNIFY-A1.md) · [报告](reports/P4-CATALOG-IO-PRIORITY-UNIFY-A1.md)。

- **P4-CATALOG-IO-PRIORITY-UNIFY-A — IMPLEMENTED / VALIDATION PENDING**：统计写队列及地点/智能合集写隔离已实施；当前合并 153 项、LanceDB 争用及恢复 3 项通过，独立复核无代码阻断（模型档位未核实），索引维护/搜索共享 BUSY 分类误判 COMMIT 已获授权修复，独立复核发现的恢复错误遮蔽已修，最终受影响组合 72 项通过、独立复看无新增阻断（模型档位未核实）；真实环境争用及用户自行浏览器验收待完成。[任务卡](tasks/P4-CATALOG-IO-PRIORITY-UNIFY-A.md) · [报告](reports/P4-CATALOG-IO-PRIORITY-UNIFY-A.md)。

- **P4-MAP-BAIDU-ONLY-A — IMPLEMENTED / VALIDATION PENDING**：统一百度地图并清理旧运行时；主组合 163 项及受影响增量通过（组合证据），独立复核问题已修并复看；底图正常时的超时误提示已修、19 项通过，用户反馈修复后浏览器测试可以（覆盖未逐项说明），境外真实 SDK 验收待确认，审查模型档位未核实。[任务卡](tasks/P4-MAP-BAIDU-ONLY-A.md) · [报告](reports/P4-MAP-BAIDU-ONLY-A.md)。

- **P4-PHOTO-MEMORIES-QUERY-UNIFY-A — IMPLEMENTED / VALIDATION PENDING**：回忆按分类有界查询，保留缓存并移除独立后台等待；受影响组合 308 项及 3 项增量通过，独立 Sol low 简要复核发现的问题已修并复看，浏览器验收由用户进行。[任务卡](tasks/P4-PHOTO-MEMORIES-QUERY-UNIFY-A.md) · [报告](reports/P4-PHOTO-MEMORIES-QUERY-UNIFY-A.md)。

- **P4-BUILD-PERFORMANCE-PROGRESS-A — IMPLEMENTED / VALIDATION PENDING**：独立 Sol low 复核发现的编码前复选响应及投影标签问题已修复并复审通过；定向增量通过，用户浏览器验收待完成。Windows 离线锁曾间歇失败后复跑通过。[任务卡](tasks/P4-BUILD-PERFORMANCE-PROGRESS-A.md) · [报告](reports/P4-BUILD-PERFORMANCE-PROGRESS-A.md)。

- **P4-PERSON-INBOX-PERF-A — IN PROGRESS / VALIDATION PENDING**：受控读取、索引查询、批量投影和首屏加载优化已实施；独立 Sol low 复核及修复完成；组合 86 项和最终 UI 12 项通过，2 万级合成对照有改善。历史多页重放已由 P4-PERSON-INBOX-REPLAY-PERF-A 实施修复，浏览器待验；用户实际争用/退出待验证。[任务卡](tasks/P4-PERSON-INBOX-PERF-A.md) · [报告](reports/P4-PERSON-INBOX-PERF-A.md)。

- **P4-MAP-REVERSE-GEOCODE-LITE-A — IMPLEMENTED / VALIDATION PENDING**：百度详细位置成功后替换行政区并移除前缀，地图位置文字允许换行；相关 25 项通过，用户反馈浏览器测试没问题（覆盖未逐项说明）。[任务卡](tasks/P4-MAP-REVERSE-GEOCODE-LITE-A.md) · [报告](reports/P4-MAP-REVERSE-GEOCODE-LITE-A.md)。

- **P4-SEARCH-SESSION-RESUME-A — IMPLEMENTED / VALIDATION PENDING**：前进后退中快照保存失败时恢复无关结果的问题已修复，定向 59 项通过；用户反馈浏览器测试没问题（逐项覆盖未说明）；发布准备期间独立只读复核未发现阻断问题，实际使用当前模型。[任务卡](tasks/P4-SEARCH-SESSION-RESUME-A.md) · [报告](reports/P4-SEARCH-SESSION-RESUME-A.md)。

- **P4-VIEWER-MAP-INTERACTION-A — IMPLEMENTED / VALIDATION PENDING**：查看器地图交互和相册定位联动已实施，定向 101 项及后续增量 36 项通过；独立 Sol low 发现问题已修；后续坐标任务补充异步回归和复看，发布准备期间独立只读复核未发现阻断问题；真实 SDK 及浏览器覆盖仍有限。[任务卡](tasks/P4-VIEWER-MAP-INTERACTION-A.md) · [报告](reports/P4-VIEWER-MAP-INTERACTION-A.md)。

- **P4-SOURCE-STATISTICS-PERSISTENCE-A — IMPLEMENTED / VALIDATION PENDING**：后端快照、失效及有限重试已实施，独立 Sol / low 复核问题已修并复看；修复后定向 150 项、71 项通过，其他组合证据及中间失败见报告。浏览器和真实退出验收待完成。[任务卡](tasks/P4-SOURCE-STATISTICS-PERSISTENCE-A.md) · [报告](reports/P4-SOURCE-STATISTICS-PERSISTENCE-A.md)。

- **P4-RELEASE-085 — CONTRACT REVIEW PENDING / RELEASE BLOCKED**：用户确认保留 5000 上限，历史 1000 companion 已保留并验证唯一差异；搜索及冻结契约 282/282、个人纯筛选 keyset 27/27。首轮 102 项失败均有针对性通过证据（含 2 项更名及 2 项契约修订），基线加增量证据需独立审查；已有契约完整受影响面及独立聚焦只读复核，未发现阻断问题；使用当前模型，指定模型审查仍待完成。最新主分支完整回归按用户要求中止，最终验证由用户执行；此前核心验收 149/149。用户反馈脚本可生成 Windows 发布包，具体产物版本及验证范围待确认。[任务卡](tasks/P4-RELEASE-085.md) · [报告](reports/P4-RELEASE-085.md)。

- **P4-SEARCH-UX-SIMPLIFY-A-F1 — IMPLEMENTED / VALIDATION PENDING**：取消独立高级筛选并合并时间、图库和视频选择器；独立 Sol low 受影响面复核发现的三处状态问题已复现、修复并复审，最终 CLI 131 项通过；浏览器验收由用户负责，尚未确认。[任务卡](tasks/P4-SEARCH-UX-SIMPLIFY-A-F1.md) · [原任务报告](reports/P4-SEARCH-UX-SIMPLIFY-A.md)。

- **P4-SEARCH-UX-SIMPLIFY-A — IN PROGRESS**：主要搜索交互及地点路径优化已实施；后续根据截图修复面板间距及越界、统一控件高度与媒体标签；CLI 定向 111 项通过，修复后浏览器验收待用户完成。先前独立 Sol low 已复核原改动，后续 UI 修复未独立复审；不新增自定义地点搜索。[任务卡](tasks/P4-SEARCH-UX-SIMPLIFY-A.md) · [报告](reports/P4-SEARCH-UX-SIMPLIFY-A.md)。

- **P4-UI-FLAT-ICON-THEME-A — IMPLEMENTED / VALIDATION PENDING**：A 方案图标、双主题和三态外观选择已接入；CLI 定向 50 项通过，Sol 有界独立复核 PASS。待用户实际浏览器验收；扩大旧静态契约套件有 16 项失败待基线核对，详见[报告](reports/P4-UI-FLAT-ICON-THEME-A.md)。
## 2. 当前任务
- [建库进度和本地诊断](tasks/P4-BUILD-DIAGNOSTICS.md) · 已实现，待页面验收。细分人脸和画面索引操作，按阶段记录耗时和异常。定向 423 项通过，独立 Sol / low 复看完成。内置浏览器不可用，桌面与窄屏待验。
## 3. 已确认待办
- **P4-AUTO-TAGS-A — 联评暂停**。正式批准 0 项，自动识别关闭。不追加人工题，待其他图库加入后联评。仅暂停「美女」的个性化优化和 A5 旧题。[任务卡](tasks/P4-AUTO-TAGS-A.md) · [报告](reports/P4-AUTO-TAGS-A.md)
- **P4-PHOTO-MEMORIES-TIMELINE-A — 必要验收待确认**：用户反馈浏览器检查可以，但覆盖未逐项说明；真实应用退出检查仍待确认。见[任务卡](tasks/P4-PHOTO-MEMORIES-TIMELINE-A.md)及[报告](reports/P4-PHOTO-MEMORIES-TIMELINE-A.md)。

## 4. 已知问题与验证边界

| 事项 | 当前证据与后续 |
|---|---|
| 大图库建库 | [重复建库](reports/P4-BUILD-FACE-REPLAY.md)和[人脸事件与归组](reports/P4-BUILD-FACE-INCREMENTAL.md)已优化。另一台电脑的实际耗时及真实模型未验证。旧版回退须用升级前备份。 |
| 发布冒烟安全回归 | 两项旧数据安全测试已按现行规则修正并复测通过；完整发布故障注入、独立审查及真实历史边界待完成。[任务卡](tasks/P4-RELEASE-SMOKE-SYNC-A.md) · [报告](reports/P4-RELEASE-SMOKE-SYNC-A.md) |
| 视频产物状态验收 | 更宽组合中 14 项旧前端静态断言待按基线核对；用户确认视频详情与播放正常，不等于全项验收。[报告](reports/P4-VIDEO-ARTIFACT-STATE-A.md) |
| 搜索与自适应页面 | 搜索意图浏览器验收仍待完成；响应式页面极端深滚动及修复后浏览器观察仍待完成。[搜索](reports/P4-SEARCH-INTENT-ROBUSTNESS-A.md) · [布局](reports/P4-UI-RESPONSIVE-LAYOUT-A.md) |
| 图库维护与清理 | 个人相册管理 C 仍有浏览器/触发原因及符号链接权限边界待核实；清理兼容任务中的地点与人物关联范围未完成，人工保护仍优先。[任务卡](tasks/P4-UI-PERSONAL-ALBUM-SIMPLIFY-C.md) · [清理任务卡](tasks/P4-LIBRARY-RETENTION-UX-COMPAT-A.md) |
| 人脸索引与旧历史数据 | 旧人工保留细节脸可能持续待处理；撤销精简后的真实旧撤销数据兼容及历史引用保护仍未证实，浏览器验收待完成。[人脸索引报告](reports/P4-FACE-INDEX-STATUS-RECOVERY-A.md) · [撤销历史报告](reports/P4-UNDO-SIMPLIFY-A.md) |
| 历史回归失败 | [C2 对照报告](reports/P4-AUTO-TAGS-C2.md)中的回忆卡片测试桩已在 [F2](reports/P4-AUTO-TAGS-F2.md) 修复并通过。扫描搜索版本、候选索引恢复 2 项历史失败仍待处理，原发布契约终审待完成。 |
| 发布及容量 | 当前源码不等于已认证 Windows 发布件；30 万、真实 GPU、真实图库及干净主机验证尚无当前统一结论，除非任务明确要求，不作为普通局部任务的隐含门槛。 |
## 5. 最近完成的任务
- [大图库人脸建库](reports/P4-BUILD-FACE-INCREMENTAL.md) · Schema 59 增加两个索引，减少重复建议写入和代表脸全读。定向 325 通过，全仓组合 5,952 通过、51 跳过、2 失败均在旧版复现。
- [识别试用开关](tasks/P4-AUTO-TAGS-TRIAL-SWITCH.md) · 主题管理区按库开启或关闭，关闭暂停整理和停用日常补标。CLI 272 项通过，独立 Sol / low 复核完成，隔离预览待浏览器复验。
- [建库画面索引统计](reports/P4-BUILD-SEMANTIC-COUNT.md) · 改为按任务完整键查询。合成 23,761 项单次统计 125.89 秒降至 0.071 秒。CLI 189 项通过，独立 Sol / low 复核完成，另一台电脑实测与失败原因待验。
- [公共时间筛选与日期导航排版](tasks/P4-PHOTO-TIME-FILTER-LAYOUT.md) · 滑杆贴合照片列表，筛选自适应换行，按钮文字与数字按基线对齐。CLI 201 项通过，用户浏览器复验反馈显示正常。
- [首次整理覆盖修复](tasks/P4-AUTO-TAGS-UNCOVERED.md) · CLI 去重 291 项通过，独立 Sol / low 复核完成。默认图库原批次发布日落、云彩、骑行、美女，4,329 张有覆盖、1 张未覆盖、0 失败。日常补标关闭，用户查看浏览器结果后反馈「差不多了」。
- [主题目录](tasks/P4-AUTO-TAGS-DIRECTORY.md) · 按照片数排序，按网格列数收起为一行，按库记住展开状态。CLI 121 项通过，用户查看隔离预览后反馈「差不多了」。
- 2027-01-02 | [P4-AUTO-TAGS-G3](tasks/P4-AUTO-TAGS-G3.md) | 主题管理支持按库选择 56 项试用主题，保存不启动。隔离 CLI 组合去重 490 项通过，主代理亲自复核。自动识别保持关闭，真实页面待验。
- 2027-01-02 | [P4-AUTO-TAGS-G1-G2](tasks/P4-AUTO-TAGS-G1-G2.md) | Schema 58 内置 66 项含「美女」。[56 项个人试用](plans/P4-AUTO-TAGS-FIRST-BATCH.md)已接入，默认关闭。CLI 受影响组合 627 通过，独立 Sol / low 复核完成。全仓两项历史失败在改动前复现，骑行混排线待校准。
- 2027-01-01 | P4-AUTO-TAGS-UI-A · [M1 管理](reports/P4-AUTO-TAGS-M1.md)及主题流程 | 修正未发布主题的范围提示，隔离 CLI 80 项及串联检查 1 项通过。自动识别关闭，实际页面待验。[任务与报告](tasks/P4-AUTO-TAGS-UI-A.md)
- 2027-01-01 | P4-AUTO-TAGS-A · 第三轮 | 9 项补评、16 项对照已回收。23 项变化全部有回答，含 2 项难判。建议只保留街景和山景旧版命中，演出维持第二版。未上线。[报告](reports/P4-AUTO-TAGS-A.md)
- 2027-01-01 | [F1 人物与地点相册筛选](reports/P4-AUTO-TAGS-F1.md)、[F2 主题回忆](reports/P4-AUTO-TAGS-F2.md)、[E1 主题搜索](reports/P4-AUTO-TAGS-E1.md)、[E2 智能合集](reports/P4-AUTO-TAGS-E2.md) | CLI 分别 752、737、1205、966 项通过，复核完成，页面待验。
## 6. 文档与历史入口
- 入口规则：[AGENTS.md](../AGENTS.md)；新会话按 `AGENTS.md → docs/development-status.md → 当前任务卡` 阅读。
- 规范：[架构 V3.0](../个人图片搜索系统_V3.0_开发主架构.md) · [执行策略 V3.1](../个人图片搜索系统_V3.1_Codex_DeepSeek_开发执行策略.md) · [测试](testing.md) · [性能](performance.md) · [数据库迁移](database-migrations.md)。
- 管理目录：[任务卡](tasks/) · [报告](reports/) · [CHANGELOG](../CHANGELOG.md) · [自动标签设计](plans/P4-AUTO-TAGS.md)。
- 历史状态快照：[2026-12-18 任务前完整归档](development-status-archive-2026-12-18.md)；旧归档和报告仅在相关任务需要时读取，不作为默认接手材料。
