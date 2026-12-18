# Historical snapshot: development status through 2026-12-18

This file preserves the complete status page as it stood before P4-DEV-DOCS-COMPACT-A. Links remain relative to `docs/`. Its task labels and validation claims are historical and do not establish current state; use [the current development status](development-status.md) for active handoff.

---
## 当前任务：P4-PHOTO-MEMORIES-TIMELINE-A（2026-12-18）

**IMPLEMENTED / USER CHECKED**：回忆分类新增共享时间轴和有界跨年双向查询；定向 JUnit 105/105，时间轴窗口 7/7、退出相关 unit 12/12，增量 5/5（有重叠）；扩大组合 6 项未改搜索桩失败。独立子代理轻度复核发现重复模式操作问题已修并复看，增量 6/6；用户反馈测试可以，未逐项说明覆盖；真实应用退出待确认，授权提交推送。[任务卡](tasks/P4-PHOTO-MEMORIES-TIMELINE-A.md) · [报告](reports/P4-PHOTO-MEMORIES-TIMELINE-A.md)。未提交、推送。
## 当前任务：P4-UI-FLAT-ICON-THEME-A（2026-12-18）

**READY / 待实施**：用户确认 A 方案，现有图标与 Logo 原位平替、全站浅暗两套配色及三态手动主题选择为必做；已提交 SVG 源资源、主题色和映射、离线预览及任务卡，未修改运行时前端或业务代码，真实页面与 Windows 图标接入尚未验收。[任务卡](tasks/P4-UI-FLAT-ICON-THEME-A.md) · [设计资源](mockups/aisearch-flat-a/README.md)。

## 当前任务：P4-PERSON-RENAME-LATENCY-A（2026-12-18）

**IMPLEMENTED / USER CHECKED**：人物改名性能及索引状态诊断完成；用户指定独立 Sol 轻度复核发现的迟到响应和旧回执问题已修复复看，头像丢失已修，增量 JUnit 43/43。用户反馈浏览器测试可以（未逐项说明覆盖）；真实图库并发未验，Sol 轻度复核不等同 DS-H 完整审查；旧前端静态断言 14 项未逐项基线复验。[任务卡](tasks/P4-PERSON-RENAME-LATENCY-A.md) · [报告](reports/P4-PERSON-RENAME-LATENCY-A.md)。

## 当前任务：P4-VIDEO-ARTIFACT-STATE-A（2026-12-18）

**IMPLEMENTED / VALIDATION PENDING**：修正视频详情、照片产物目标与统计适用范围，保留历史缓存；受影响组合 185/185，查看器及状态增量 37/37、33/33（重叠）；用户反馈浏览器视频详情和播放正常（其余场景未逐项说明）；扩大组合中 14 项旧前端静态断言待核对。详见[任务卡](tasks/P4-VIDEO-ARTIFACT-STATE-A.md)及[报告](reports/P4-VIDEO-ARTIFACT-STATE-A.md)。

## 当前任务：P4-RELEASE-SMOKE-SYNC-A（2026-12-17）

**IMPLEMENTED / VALIDATION PENDING**：修复打包冒烟契约并增加失败诊断；用户反馈测试可以（未逐项确认），定向 78 passed、PowerShell 分支故障注入通过；首轮 2 项旧数据安全测试失败未闭合，完整发布故障注入及独立复核待完成。验证增量未提交。[任务卡](tasks/P4-RELEASE-SMOKE-SYNC-A.md) · [报告](reports/P4-RELEASE-SMOKE-SYNC-A.md)。
## 当前任务：P4-UI-PERSONAL-ALBUM-SIMPLIFY-C（2026-12-18）

**PENDING / 验收及独立复核未完成**：修复首次说明响应顺序、建库状态过期与路径重试，统一管理文案；隔离 JUnit 127/127、相关安全 61/61，重试增量 21/21（批次有重叠）；先前一项符号链接测试因权限跳过。A/B/C 和 K 项已结合既有报告及入口静态核对，用户指定独立 Sol 轻量复核替代 DS-H，发现问题已修并复看；首次说明收起态已缩小；用户反馈浏览器测试 OK（未逐项说明覆盖）。后续模型卡片对齐、建库/检查关系说明及用户授权的默认折叠已调整，定向 JUnit 55/55（先前 52/52、19/19 有重叠），底色已复用管理面板样式，增量 20/20；刷新后状态仍未知时现列出具体图库和阶段，定向 43/43 加增量 14/14（重叠），用户反馈刷新统计后仍显示过期，现显示当前等待原因，Sol 轻复核发现的状态失败与批量迟到问题已修并复看，增量 44/44；真实触发原因及浏览器待验。用户要求继续建库仅处理检查出的图库，已按最近检查结果指定来源；隔离 73/73 加增量 5/5（重叠），Sol 轻复核提示问题已修并复看；排队期间并发完成仍可能重复扫描；用户反馈测试可以，未逐项说明覆盖。用户确认先检查、再手动继续的两步流程已实现；定向 JUnit 72/72 加末次增量 28/28（重叠），Sol 轻复核修复误显并复看，浏览器待验。用户同步 13/13 来源后任务部分失败；现区分读取中/失败、人物阶段，并显示响应中的失败阶段；修正脚本资源版本，增量 43/43，用户实际失败原因及浏览器待验；符号链接权限跳过仍未验证。前期 `7b43f1d` 已推送，用户授权本轮更新后提交推送。[任务卡](tasks/P4-UI-PERSONAL-ALBUM-SIMPLIFY-C.md) · [报告](reports/P4-UI-PERSONAL-ALBUM-SIMPLIFY-C.md)。

## 当前任务：P4-UI-PERSONAL-ALBUM-SIMPLIFY-B（2026-12-17）

**IMPLEMENTED / USER CHECKED / ACCEPTANCE PARTIAL**：用户反馈搜索可以（未逐项说明覆盖），接受图搜图沿用现有筛选限制并授权提交推送；其他页面及最后文案的浏览器验收待完成。Sol 轻复核发现的历史状态问题已修并复看；搜索增量 CLI 134/134 + 4/4，普通/智能合集保存相关组合 82/82，最近文案增量 88/88（批次有重叠）。[任务卡](tasks/P4-UI-PERSONAL-ALBUM-SIMPLIFY-B.md) · [报告](reports/P4-UI-PERSONAL-ALBUM-SIMPLIFY-B.md)。

## 当前任务：P4-UI-PERSONAL-ALBUM-SIMPLIFY-A（2026-12-17）

**IMPLEMENTED / VALIDATION PENDING**：A01–A16 已实施；受影响组合 185 项及增量 53 项通过（有重叠）；独立 Sol 轻度复核发现的问题已修并复看；用户确认详情 OK；用户反馈自适应缩略图测试可以；查看器内空白边缘误关闭已修，定向 74 项通过，用户反馈测试可以（未逐项覆盖）。[任务卡](tasks/P4-UI-PERSONAL-ALBUM-SIMPLIFY-A.md) · [报告](reports/P4-UI-PERSONAL-ALBUM-SIMPLIFY-A.md)。用户授权提交推送。

## 当前任务：P4-SEARCH-INTENT-ROBUSTNESS-A（2026-12-17）

**IMPLEMENTED / VALIDATION PENDING**：多地点原例及连接词变体现提示不支持；独立 Sol low 复核后修复部分普通场景误判，CLI 180 + 28 通过。其他场景词可能误阻断，短地名或复杂并列可能漏判；用户浏览器待验，不标 PASS。[任务卡](tasks/P4-SEARCH-INTENT-ROBUSTNESS-A.md) · [报告](reports/P4-SEARCH-INTENT-ROBUSTNESS-A.md)。未提交推送。

## 当前任务：P4-UI-RESPONSIVE-LAYOUT-A（2026-12-17）

**IMPLEMENTED PARTIAL / VALIDATION PENDING**：浏览区、搜索网格及查看器自适应已调整，地图范围浏览按用户补充取消宽度上限；地图定向 CLI 72 passed / 1 基线失败；用户反馈整体与地图效果可以，深滚动缩放、视频缩放及查看器返回测试无问题；CLI 主组合 171 passed / 3 基线失败，追加 85 passed / 3 基线失败，查看器增量 15/15；Sol low 独立轻量复核指出 resize 重复计算已修并复看，增量 15/15；极端深滚动占位、修复后浏览器、请求及资源仍待验。[任务卡](tasks/P4-UI-RESPONSIVE-LAYOUT-A.md) · [报告](reports/P4-UI-RESPONSIVE-LAYOUT-A.md)。

## 当前任务：P4-SEARCH-HISTORY-UNIFY-A（2026-12-17）

**IMPLEMENTED / VALIDATION PENDING**：原五项基线失败已修复，并修正日期回显及 Sol low 轻量复核发现的历史边界；原定向组合 JUnit 101/101，额外旧基线失败见报告；用户反馈本轮浏览器测试可以（未逐项说明覆盖）。[任务卡](tasks/P4-SEARCH-HISTORY-UNIFY-A.md) · [报告](reports/P4-SEARCH-HISTORY-UNIFY-A.md)。

## 当前任务：P4-PHOTO-BROWSE-CLOSEOUT-A（2026-12-17）

**IMPLEMENTED / USER CHECKED**：用户反馈其他项目和随机返回定位测试可以（未逐项确认覆盖）；随机返回增加历史恢复后的可见性复核，最后增量版本是否已被测试页面加载未知。受影响组合 JUnit 49/49，独立 Sol 轻复看无确定阻塞。[任务卡](tasks/P4-PHOTO-BROWSE-CLOSEOUT-A.md) · [报告](reports/P4-PHOTO-BROWSE-CLOSEOUT-A.md)。
## 当前任务：P4-SHUTDOWN-STABILITY-A（2026-12-17）

**IMPLEMENTED / USER CHECKED**：修复 Windows 监听器退出等待及媒体流释放；用户实测可以并授权提交推送，接受独立 Sol low 复核替代 DS-H；受影响 JUnit 81 + 5（重叠）通过，未逐项验证的场景保留。[任务卡](tasks/P4-SHUTDOWN-STABILITY-A.md) · [报告](reports/P4-SHUTDOWN-STABILITY-A.md)。
## 当前任务：P4-PHOTO-BROWSE-SIMPLIFY-A（2026-12-17）

**IMPLEMENTED / USER CHECKED**：独立 6.2 Sol 轻审核发现的日期范围缓存与统计接口整数上限问题已修复并经同一审核者复看；受影响 JUnit 55/55。用户接受轻审核替代 DS-H 完整审查，浏览器反馈“测试了下还行”，未逐项说明覆盖；用户授权提交推送。[任务卡](tasks/P4-PHOTO-BROWSE-SIMPLIFY-A.md) · [报告](reports/P4-PHOTO-BROWSE-SIMPLIFY-A.md)。

## 当前任务：P4-UI-BROWSE-CONSISTENCY（2026-12-17）

**IMPLEMENTED / USER VALIDATION PENDING**：浏览缩略图收藏按钮已缩小并改为无外框的空心/红心，定向 JUnit 48/48，缓存及悬停修正复测 20/20，用户确认浏览器效果可以并授权提交推送。此前查看器 Live 标识用户已确认并推送 `1ff9dbd`；原卡未逐项确认的网络与资源边界保留。[任务卡](tasks/P4-UI-BROWSE-CONSISTENCY.md) · [报告](reports/P4-UI-BROWSE-CONSISTENCY.md)。

## 当前任务：P4-FACE-REMATCH-PERF-A（2026-12-17）

**PASS（限定本任务）**：补匹配去除无用途完整索引统计，保留 CLI 完整结果及发布恢复；受影响 JUnit 62/62，真实模型测试缺权重跳过；用户接受独立 Terra High 受影响面复核，无确定问题；未访问真实图库、未提交推送。[任务卡](tasks/P4-FACE-REMATCH-PERF-A.md) · [报告](reports/P4-FACE-REMATCH-PERF-A.md)。

## 当前任务：P4-LIBRARY-RETENTION-FINAL-CLEANUP-A（2026-12-17）

**IMPLEMENTED / VALIDATION PENDING**：关联清理、新版自动授权及旧任务恢复已实现；隔离 CLI 主组合 174/174、受影响消费者 91/91，加索引与暂停增量（有重叠）；Terra High 复核发现的问题已修并复看，用户浏览器待验；搜索反馈仍阻断。详见[任务卡](tasks/P4-LIBRARY-RETENTION-FINAL-CLEANUP-A.md) · [报告](reports/P4-LIBRARY-RETENTION-UX-COMPAT-A.md)。

## 当前任务：P4-FACE-INDEX-STATUS-RECOVERY-A（2026-12-16）

**IMPLEMENTED / VALIDATION PENDING**：等待与失败提示、普通及自动细节/视频索引有界恢复已实现；受影响 JUnit 127/127，用户反馈浏览器已恢复（范围未逐项说明）；队列阻塞和授权竞态已修并经 Terra High 复核；部分旧人工细节资产自身仍可能持续待处理，推荐 DS-H 审查待完成。[任务卡](tasks/P4-FACE-INDEX-STATUS-RECOVERY-A.md) · [报告](reports/P4-FACE-INDEX-STATUS-RECOVERY-A.md)。

## 当前任务：P4-UNDO-SIMPLIFY-A（2026-12-16）

**IMPLEMENTED / VALIDATION PENDING**：已移除用户撤销入口、历史管理及补偿路径，保留幂等和资产保护记录；Terra High 受影响面审核发现的识别更新读取 P1 已修；真实旧撤销数据及历史引用独立保护、用户浏览器仍待验。[任务卡](tasks/P4-UNDO-SIMPLIFY-A.md) · [报告](reports/P4-UNDO-SIMPLIFY-A.md)。

## 当前任务：P4-LIBRARY-RETENTION-UX-COMPAT-A（2026-12-16）

**新需求进行中 / 尚未实现**：用户已授权满足现有 30 天及扫描复核后自动清除该照片关联的人工信息，涉及跨照片批量操作和撤销安全，收藏及普通合集关联支持手动和到期自动清理；地点与人物关联仍未完成；地点双照片及请求重放目标回归当前被人工保护阻断。受影响组合 108/108，自动关联/恢复/回滚增量 6/6，非全仓，详见报告。详见[任务卡](tasks/P4-LIBRARY-RETENTION-UX-COMPAT-A.md)。

此前 **IMPLEMENTED / 浏览器验收 PENDING**：Schema 50 支持在受控清理事务删除失效资产的机器地点候选与解析，人工地点及关联历史继续保护；Schema 49 保留混合授权范围。最新地点清理、迁移、搜索及备份定向 140/140 + 地点读写 29/29 + 迁移并发 18/18，非全仓；用户反馈测试可以删除（未逐项说明范围）；Terra High 有界静态抽查关键路径未发现确定新问题，未覆盖完整 diff。详见[任务卡](tasks/P4-LIBRARY-RETENTION-UX-COMPAT-A.md)与[报告](reports/P4-LIBRARY-RETENTION-UX-COMPAT-A.md)。

## 当前任务：P4-PHOTO-MEMORIES-STABILITY-B（2026-12-16）

**IMPLEMENTED / USER CHECKED**：修复回忆调度恢复、轮询争用与续页游标；日/月独立及跨重启有界缓存。受影响 JUnit 113/113；Terra High 复核发现超过 16 年的非默认窗口缓存上限问题尚未修复；用户反馈浏览器测试可以，未逐项说明覆盖；真实图库和页面性能未量化。用户授权提交推送。[任务卡](tasks/P4-PHOTO-MEMORIES-STABILITY-B.md) · [报告](reports/P4-PHOTO-MEMORIES-STABILITY-B.md)。

## 当前任务：P4-PLACE-REGION-ALBUM-A（2026-12-16）

**IMPLEMENTED / USER CHECKED**：城市目录聚合香港、澳门并沿用 country 身份，保留旧细分深链；定向组合 32 + 9 项通过，Ruff、Node 和 diff-check 通过。用户反馈浏览器测试可以，未逐项说明覆盖；未访问真实图库。[任务卡](tasks/P4-PLACE-REGION-ALBUM-A.md) · [报告](reports/P4-PLACE-REGION-ALBUM-A.md)。

## 缩略图跟随修复（2026-12-16）

**IMPLEMENTED / VALIDATION PENDING**：切换照片时将视野外当前缩略图移回可见范围；定向 74/74、Node 与 diff-check 通过。用户反馈测试可以，未逐项说明覆盖；独立复核待完成。[任务卡](tasks/P4-PHOTO-VIEWER-THUMBNAIL-AXIS-A.md) · [报告](reports/P4-PHOTO-VIEWER-THUMBNAIL-AXIS-A.md)。

## 当前任务：P4-VIDEO-VIEWER-STARTUP-A（2026-12-15）

**IMPLEMENTED / VALIDATION PENDING**：用户反馈自动播放迅速并选择保留，失败回退手动播放；定向 39/39，Node 与 diff-check 通过。用户未逐项确认覆盖，配对时间与独立审查待完成。[任务卡](tasks/P4-VIDEO-VIEWER-STARTUP-A.md) · [报告](reports/P4-VIDEO-VIEWER-STARTUP-A.md)。

## 当前任务：P4-PHOTO-VIEWER-THUMBNAIL-AXIS-A（2026-12-13）

**IMPLEMENTED / VALIDATION PENDING**：独立缩略图轴、滚轮及双向有界续载已接入；定向 92/92（含资源生命周期），扩大组合 126/134，8 项在 HEAD 基线复现。用户接受独立 Terra High 审查，发现问题已修并复看；用户反馈简单浏览器测试 OK，未逐项确认三条路线；用户已授权两项改动一同提交推送。[任务卡](tasks/P4-PHOTO-VIEWER-THUMBNAIL-AXIS-A.md) · [报告](reports/P4-PHOTO-VIEWER-THUMBNAIL-AXIS-A.md)。

## 当前任务：P4-PHOTO-BROWSE-RESOURCE-LIFECYCLE-A（2026-12-13）

**IMPLEMENTED / USER VALIDATION PENDING**：时间轴暂停恢复、窗口与缩略图释放已实现；Terra High 全受影响面审查及修复复看通过，用户接受该审查；最新定向 JUnit 118/118。两项旧基线失败保留；用户浏览器及内存稳态待验。用户已授权两项改动一同提交推送。[任务卡](tasks/P4-PHOTO-BROWSE-RESOURCE-LIFECYCLE-A.md) · [报告](reports/P4-PHOTO-BROWSE-RESOURCE-LIFECYCLE-A.md)。

## 当前任务：P4-UI-PHOTO-BROWSE-UNIFIED-FOLLOWUP-A（2026-12-12）

**IMPLEMENTED / USER CHECKED / VALIDATION PARTIAL**：用户反馈浏览器检查基本 OK，未逐项说明覆盖；Terra High 审出的三项问题已修并独立复看通过。定向 JUnit 83/83、增量 4/4、独立复跑 51/51（有重叠）；原基线失败及未逐项验证的边界保留。[任务卡](tasks/P4-UI-PHOTO-BROWSE-UNIFIED-FOLLOWUP-A.md) · [报告](reports/P4-UI-PHOTO-BROWSE-UNIFIED-FOLLOWUP-A.md)。

## 当前设计：P4-UI-PHOTO-BROWSE-CAPABILITY-UNIFY-A（2026-12-11）

**IMPLEMENTED / VALIDATION PENDING**：用户确认时间轴及查看器返回场景正常；临时诊断已清理。位置摘要已按页接入时间轴、普通列表、收藏、搜索、普通/智能合集及排除列表、地图、回忆精选和人物可选投影；时间轴、搜索、智能合集、回忆、地图范围、cell 和 cluster 及部分列表已显示相对位置；随机浏览保持原状。定向证据中两项清理预览失败已在 HEAD 基线复现，旧保护逻辑未改；时间轴 100 页合成区间恢复及普通合集、收藏和智能合集有界双向窗口已接线，缩略图时间显示到秒；人物封面、人物内冻结搜索及全局文字搜索冻结候选的相关度/时间窗口及图片搜索排名窗口、纯条件搜索双向窗口、搜索/地图查看器返回及地图范围、cell 和 MapLibre 聚合双向窗口已接线；深区间定位按进度分批继续，单批最多 8 页、同一时刻最多 1 个自动恢复请求；用户授权 Terra High 独立复核，发现两项问题已修并定向复看；静态复核主要路径，未确认完整 diff 覆盖，用户浏览器和全受影响面独立审查仍待完成。最新受影响 JUnit 169/169。[任务卡](tasks/P4-UI-PHOTO-BROWSE-CAPABILITY-UNIFY-A.md) · [设计报告](reports/P4-UI-PHOTO-BROWSE-CAPABILITY-UNIFY-A.md)。

## 当前任务：P4-PHOTO-TIMELINE-AUTO-RESTORE-A（2026-12-11）

**IMPLEMENTED / VALIDATION PENDING**：公共时间轴按窗口或指定容器滚动方向局部恢复回收页，保留资源上限；定向 JUnit 39/39、Node 语法与 diff-check 通过。Terra High 独立复核发现的三项问题已修并复看；用户接受 Terra High 作为独立审查，浏览器验收待完成；用户授权提交并推送。[任务卡](tasks/P4-PHOTO-TIMELINE-AUTO-RESTORE-A.md) · [报告](reports/P4-PHOTO-TIMELINE-AUTO-RESTORE-A.md)。

## 当前任务：P4-PHOTO-TIMELINE-LAST-VIEWED-RETURN-A（2026-12-11）

**IMPLEMENTED / USER ACCEPTED**：用户反馈返回后历史消失，向前翻出已加载范围时改为沿原 cursor 续页而非重置，单次最多 64 页；合成回归及定向 JUnit 47/47、Node 和 diff-check 通过。用户指定 Terra High 复核发现的并发和 Forward 问题已修并复看；扩大检查 4 项旧测试失败在基线复现。用户复测反馈没有问题（未逐项说明覆盖范围）；逆向未知范围仍可能回退重置，未访问真实图库。[任务卡](tasks/P4-PHOTO-TIMELINE-LAST-VIEWED-RETURN-A.md) · [报告](reports/P4-PHOTO-TIMELINE-LAST-VIEWED-RETURN-A.md)。

## 当前任务：P4-PHOTO-TIMELINE-RETURN-OPTIMIZE-A（2026-12-10）

**IMPLEMENTED / USER ACCEPTED**：时间轴保留有界逐页定位描述，支持已回收页面局部恢复和返回补偿；独立 Terra High 发现的恢复/续页并发问题已修并复看，定向及独立复跑 JUnit 47/47，Node 与 diff-check 通过。用户反馈检查没有问题，具体入口及 16px 精度未逐项量化；未跑全仓。[任务卡](tasks/P4-PHOTO-TIMELINE-RETURN-OPTIMIZE-A.md) · [报告](reports/P4-PHOTO-TIMELINE-RETURN-OPTIMIZE-A.md)。

## 短视频封面修复（2026-12-10）

**IMPLEMENTED / USER VALIDATION PENDING**：不足一秒的视频按时长内位置取帧并复用该位置识别人脸，既有补齐可重试；定向 JUnit 63/63 和合成 600ms FFmpeg 解码通过，用户实际 HEVC 待验。[任务卡](tasks/P4-VIDEO-MEDIA-A.md) · [报告](reports/P4-VIDEO-MEDIA-A.md)。

## 地点相册查看后返回（2026-12-10）

**IMPLEMENTED / 独立复核待完成**：查看器关闭的同地点历史事件不再重建时间轴；定向 JUnit 18/18，用户反馈验证可以，具体覆盖未逐项说明；独立有界复核待完成。[任务卡](tasks/P4-PLACE-VIEWER-RETURN-A.md) · [报告](reports/P4-PLACE-VIEWER-RETURN-A.md)。

## 当前任务：P4-MEDIA-OPTIMIZE-A（2026-12-09）

**IMPLEMENTED / VALIDATION PENDING**：照片原图优先、RAW 预览例外与视频 v2 已接通；用户接受的 Terra High 独立复核发现三项问题已修并复看关闭。视频/人物增量 112/112、清理 30/30；MP4 默认播放器修复定向 27/27，Terra High 复核无确定问题；用户反馈浏览器测试 OK；真实媒体/模型效果、连续翻图内存及实际争用未确认。[任务卡](tasks/P4-MEDIA-OPTIMIZE-A.md) · [报告](reports/P4-MEDIA-OPTIMIZE-A.md)。

## 图库管理说明与入口精简（2026-12-09）

**IMPLEMENTED / USER VALIDATION PENDING**：图库来源区域移除说明及“查看全部图库照片”按钮，移除事件绑定并更新缓存版本；用户要求自行验证，未运行测试或浏览器验收。[任务卡](tasks/P4-SOURCE-MANAGEMENT-CLEANUP-A.md) · [报告](reports/P4-SOURCE-MANAGEMENT-CLEANUP-A.md)。

## 当前任务：P4-MAP-TIME-SORT-SQL-PERF-A（2026-12-09）

**IMPLEMENTED / USER VALIDATION PENDING**：时间排序改为候选按主键关联视频/照片事实；10,000 项合成库大范围两方向约 3.3 秒→50 毫秒，默认大致持平，非真实图库或浏览器延迟。定向 JUnit 43/43 和静态检查通过；独立 Terra High 复核无剩余确定问题，用户接受 Terra High 作为本次独立复核；用户自验真实地图及建库争用。[任务卡](tasks/P4-MAP-TIME-SORT-SQL-PERF-A.md) · [报告](reports/P4-MAP-TIME-SORT-SQL-PERF-A.md)。

## 当前任务：P4-MAP-DEFAULT-ORDER-RESTORE-A（2026-12-09）

**IMPLEMENTED / USER VALIDATION PENDING**：默认资产 ID 降序及默认/最新/最早按钮已恢复，重复选择不刷新；版本一致时排序仅刷新列表，失配则完整刷新；最新定向 JUnit 32/32 和静态检查通过。用户自行浏览器验收与真实图库空闲/建库性能对照；独立工程复核待完成。[任务卡](tasks/P4-MAP-DEFAULT-ORDER-RESTORE-A.md) · [报告](reports/P4-MAP-DEFAULT-ORDER-RESTORE-A.md)。

## 当前任务：P4-MAP-READ-PERF-GUARD-A（2026-12-09）

**IMPLEMENTED / USER VALIDATION PENDING**：独立复核的初始化、深链与离线副本问题及返回页面恢复竞态已修；侧栏版本按标签页和认证会话复用，定向测试通过。Schema 48 扫描记录创建时间，地图批量读取并支持视野请求与数据库查询取消；地名包兼容至 48。定向测试与失败复测详见[报告](reports/P4-MAP-READ-PERF-GUARD-A.md)和[任务卡](tasks/P4-MAP-READ-PERF-GUARD-A.md)。用户接受 Terra High 独立复核，自行浏览器验收；未访问真实图库、未跑全仓。

## 当前任务：P4-MAP-LOCATION-COUNT-POSITION-A（2026-12-08）

**IMPLEMENTED / USER VALIDATION PENDING**：位置照片计数显示在地图上方左侧，地图设置按钮与其同一行并靠右紧凑显示；画布填充剩余桌面高度，窄屏高度规则保留。代码已随剩余地图页面改动提交并推送；按用户要求未做本轮浏览器验收或测试，留待用户自验。[任务卡](tasks/P4-MAP-LOCATION-COUNT-POSITION-A.md) · [报告](reports/P4-MAP-LOCATION-COUNT-POSITION-A.md)。

## 当前任务：P4-MAP-REGION-SEARCH-A（2026-12-08）

**IMPLEMENTED / USER VALIDATION PENDING**：国内搜索定位期间临时切为 BD-09 并恢复原模式；最近 20 项搜索历史及清空入口、地图右下角当前位置按钮已实现。照片刷新复用现有地图事件。地图列表标题移除拍摄时间排序回退说明，排序逻辑不变。定向 JUnit 13/13 通过，首次发现缺失坐标误转零点并已修复；Node 语法和 diff-check 在最后文案修改前通过。用户实测已确认搜索定位，历史/清空/定位按钮验收待确认。相关代码已提交并推送；未访问真实图库、未发布。详见[任务卡](tasks/P4-MAP-REGION-SEARCH-A.md)与[报告](reports/P4-MAP-REGION-SEARCH-A.md)。
## 当前任务：P4-MAP-VIDEO-SORT-A（2026-12-08）

**IMPLEMENTED / ACCEPTANCE PARTIAL**：地图列表视频角标/时长和最新/最早完整范围排序已实现；百度与 MapLibre 视频封面标记逻辑及聚合数量层已加入。定向 JUnit 49/49，Ruff、Node 语法、py_compile、diff-check 通过；隔离浏览器确认 25 项列表视频样式和排序切换。地图 SDK 实绘、移动/缩放及窄视口待有服务密钥时验；无数据库变化、无需重建。[任务卡](tasks/P4-MAP-VIDEO-SORT-A.md) · [报告](reports/P4-MAP-VIDEO-SORT-A.md)。未访问真实图库、未提交或推送。

## 地图相册拍摄时间下方留白（2026-12-08）

**IMPLEMENTED / 用户目视验收待完成**：地图卡片时间行高度从 3.4rem 收紧为 2.4rem，垂直内边距同步收紧，固定网格行高仍保留。用户要求自行验收，本次未运行测试或浏览器检查。[任务卡](tasks/P4-MAP-TIME-SPACING-UX-A.md) · [报告](reports/P4-MAP-TIME-SPACING-UX-A.md)。
## 地点相册照片移除更多选项（2026-12-08）

**PASS（限定 UI 范围）**：地点相册照片菜单已移除，缩略图预览与详情保留。定向 JUnit 56/56，Node 语法和 diff-check 通过；隔离浏览器观察地点相册及 390px 布局。合成库无人物记录，人物页现场菜单未验；人物预览和公共时间轴定向测试通过。独立有界复核及修正后复看通过。详见[任务卡](tasks/P4-PLACE-ALBUM-MORE-OPTIONS-UX-A.md)与[报告](reports/P4-PLACE-ALBUM-MORE-OPTIONS-UX-A.md)。未访问真实图库、未提交或推送。
## 相册界面及媒体时间显示优化（2026-12-08）

**PASS（受影响面验收）**：媒体时间统一省略毫秒；侧栏名称、两行版本信息、图库管理来源卡片及地图相册时间/缩略图入口完成调整。受影响 JUnit 52/52，Ruff、Node 语法、`py_compile`、diff-check 通过；隔离内置浏览器确认首页、图库管理和地图列表/预览。文件创建回退不逐图查库；资产页最多100项，地图点集最多5000项，未测延迟且不承诺上限内无等待增加。底图服务未配置，列表降级正常；未访问真实图库或跑全仓测试。详见[任务卡](tasks/P4-ALBUM-MEDIA-TIME-UX-A.md)与[报告](reports/P4-ALBUM-MEDIA-TIME-UX-A.md)。

## 当前任务：P4-VIDEO-PERSON-A（2026-12-08）

**IMPLEMENTED / VALIDATION PENDING**：Terra High 复核问题及后续发现已修，复看无新增确定问题；受影响 JUnit 266/266，回收流程补测 6/6（重叠）。真实模型、用户手测与 DS-H 待验。[任务卡](tasks/P4-VIDEO-PERSON-A.md) · [报告](reports/P4-VIDEO-PERSON-A.md)。未提交或推送。

## 当前任务：P4-OCR-FALLBACK-STATUS-A（2026-12-08）

**PASS（用户接受的保守提示范围）**：当前图库/照片版本 GPU 与 CPU 任务按时间顺序估算，UI 标明“可能”；同时间或复用旧任务提示无法确认。内置浏览器以合成库验证 GPU 正常与兜底卡片，390×844 换行可读；定向 JUnit 8/8、来源统计 JS 1/1、Node/Ruff/diff-check 通过。独立 Luna H 全面审核 PASS、无 P0–P3 blocker。精确因果、建库期间实时计数和真实 GPU/图库未验，且不属于用户接受的保守收口范围。未提交、未推送。[任务卡](tasks/P4-OCR-FALLBACK-STATUS-A.md) · [报告](reports/P4-OCR-FALLBACK-STATUS-A.md)。

## 当前任务：P4-SOURCE-STATISTICS-OVERVIEW-A（2026-12-07）

**IMPLEMENTED / VALIDATION PENDING**：卡片默认显示历史任务状态；缺失或过期时批量更新，建库/同步保守失效与恢复。定向 JUnit 40/40、相关前端 14/14（组合证据），Node 语法通过；用户追加移除重复明细折叠层，保留卡片「更多操作」；移除重复入口并将读取时间显示到秒；首次使用提示仅在无已登记图库时显示，手动刷新更新卡片。最新 JUnit 40/40、相关前端 14/14。建库进度移至列表上方，显示任务范围及扫描当前图库；合成刷新及前端 JUnit 40/40，用户现场原因未知，浏览器和独立复核待完成；先前追加变更经独立 Terra High 复核并修复统计重绘的改名/展开竞态；既有列表重载期间改名输入或失败提示丢失 P2 按用户决定暂缓，实际浏览器待验。详见[任务卡](tasks/P4-SOURCE-STATISTICS-OVERVIEW-A.md)和[报告](reports/P4-SOURCE-STATISTICS-OVERVIEW-A.md)。用户随后授权提交、推送；不发布。

## 人物整理参考头像（2026-12-05）

**IMPLEMENTED / BROWSER PENDING**：参考头像进入对应人物相册，定向 JUnit 4/4；隔离浏览器点击、返回与视觉待验。[任务卡](tasks/P4-PERSON-ORGANIZE-UX-CLEANUP.md) · [报告](reports/P4-PERSON-ORGANIZE-UX-CLEANUP.md)。

## Current task: P4-WINDOWS-RELEASE-OPTIMIZATION-A（2026-12-05）

**IMPLEMENTED / ACCEPTANCE PARTIAL**：staging 安全清理、身份化 PyInstaller 缓存与 CleanBuild、发布耗时/Inventory、Setup-AI-Models 与 FFmpeg 校验已实现；`PlaceDatasetDir` 默认从仓库 pin 定位，无需填写。定向 JUnit 33/33，冷/热构建 203.8/89.4 秒，CleanBuild 构建通过，冻结 API Smoke、FFmpeg 版本、ZIP CRC/SHA 通过。独立 Terra High 有界审查 PASS；正式 Release 入口需干净工作树，故 PowerShell 端到端失败注入未执行。用户随后授权提交、推送及仅源码预发布 0.8.0；没有上传 Windows ZIP。全仓 Ruff 有未改测试文件 F401。详见[任务卡](tasks/P4-WINDOWS-RELEASE-OPTIMIZATION-A.md)与[报告](reports/P4-WINDOWS-RELEASE-OPTIMIZATION-A.md)。

## Current task: P4-LIVE-PHOTO-SUPPORT-A（2026-12-04）

**vivo 样本兼容修复 / 用户手测待完成**：Google JPEG 在声明零 Padding 但存在有限额外间隔时按 JPEG 结构识别，解析器版本升为 2；受影响 CLI 151/151、用户样本隔离链路 1/1。用户自行验界面，本次按其要求不复核；原全量基线失败等边界不变。[任务卡](tasks/P4-LIVE-PHOTO-SUPPORT-A.md) · [报告](reports/P4-LIVE-PHOTO-SUPPORT-A.md)。

## 前台搜索 GPU 优先（2026-12-04）

**SCOPED IMPLEMENTATION / SOL HIGH REVIEW COMPLETE**：前台优先与后台逐任务持槽已实现；搜索内部重试复用已验证向量，Profile 身份变化会拒绝并可恢复。最终受影响组合 154/154，Sol High 复看通过；历史死锁专项 102 passed / 6 skipped，真实 GPU 未验。[任务卡](tasks/P4-GPU-FOREGROUND-SEARCH-PRIORITY-A.md) · [报告](reports/P4-GPU-FOREGROUND-SEARCH-PRIORITY-A.md)。

## Current task: P4-VIDEO-MEDIA-A（2026-12-04）

**IMPLEMENTED / ACCEPTANCE PENDING**：MP4 媒体路径、Schema 46、合成视频及真实 Qwen 服务级 smoke 已实现并验证；全量回归复跑后仍有 23 项基线失败，Windows 包启动及视频封面 smoke 通过；播放器等待时展示封面，视频滚轮切换定向 9/9，实际控件待验；媒体响应 no-store 42/42，视频收藏及混合分页 27/27，封面重试轮转及取消恢复 82/82 + 9/9；Terra High 全面复核及 Sol High 聚焦复核发现的问题已修复，最终定向 58/58；用户反馈基本 OK，地点包恢复和来源轮转补验 19/19、Sol 复看关闭；用户确认最终 Windows 包 HTTP Range 播放已验证。[任务卡](tasks/P4-VIDEO-MEDIA-A.md) · [报告](reports/P4-VIDEO-MEDIA-A.md)。
## 源码数据与模型准备（2026-12-04）

源码已加入地名包和外部模型配置说明；Schema 45 验包及新数据根唯一包恢复通过。普通导入在缺历史前驱时失败，已有图库升级、公开分发许可和独立复核仍 PENDING。[任务卡](tasks/P4-SOURCE-RESOURCES-A.md) · [报告](reports/P4-SOURCE-RESOURCES-A.md)。

## 0.7.0 个人源码预发布（2026-12-04）

版本、README 和更新日志已更新；版本/API/打包定向测试 38/38、锁文件检查通过。独立有界审查 PENDING；完整回归、安装包和真实图库未验，不作正式发行 PASS。[任务卡](tasks/P4-RELEASE-070.md) · [报告](reports/P4-RELEASE-070.md)。

## 0.8.0 个人源码预发布（2026-12-05）

包、锁文件本地项目项、应用/API、README 与更新日志统一为 0.8.0；Catalog Schema 46，API v1。提交与 `0.8.0` tag 已推送；GitHub Pre-release 页面待最终确认后创建，不附 Windows ZIP。复用 Windows Release 优化报告中的冷/热构建与 Smoke/ZIP 证据；版本定向测试和发布页面同步结果见[版本更新记录](reports/P4-RELEASE-080.md)。完整回归、真实图库及公开分发许可仍未验。

## Current task: P4-PHOTO-VIEWER-NAV-A 预读跟进（2026-12-04）

**IMPLEMENTED / BROWSER PENDING**：时间轴查看器接近缓存边缘时预读相邻一页，请求中可浏览已缓存照片；定向 JUnit 48/48。内置浏览器不可用，实际体验待观察。[任务卡](tasks/P4-PHOTO-VIEWER-NAV-A.md) · [报告](reports/P4-PHOTO-VIEWER-NAV-A.md)。

## Schema 45 地点包兼容修复（2026-12-03）

**已修改 / 验证待完成**：兼容审核上限升至 45；用户要求不测试，实际打包及独立审查未执行。[任务卡](tasks/P4-MAP-DUAL-ENGINE-COORDINATES-A.md) · [报告](reports/P4-MAP-DUAL-ENGINE-COORDINATES-A.md)。

## Current task: P4-PERSON-GROUP-BATCH-CONFIRM-A（2026-12-03）

**IMPLEMENTED / VALIDATION PENDING**：候选组批量确认已实现；2026-12-04 移除整组选择的重复提示，定向 3/3、Node 和 diff 检查通过；501 张整组拒绝定向通过；用户自行验证界面，独立 DS-H 复核待完成。[任务卡](tasks/P4-PERSON-GROUP-BATCH-CONFIRM-A.md) · [报告](reports/P4-PERSON-GROUP-BATCH-CONFIRM-A.md)。

## Current task: P4-SOURCE-STATISTICS-CACHE-A（2026-12-03）

**IMPLEMENTED / VALIDATION PENDING**：视频提前准备及类型纠正已实现；用户反馈移除 poster 与内存取帧均黑屏；已撤回两次尝试并恢复缩略图封面，恢复效果待复测，高清封面未解决。原受影响定向 106/106，修复定向 39/39，Node 和 diff-check 通过。用户浏览器、实机前后计时及独立审查待完成。[任务卡](tasks/P4-VIDEO-VIEWER-STARTUP-A.md) · [报告](reports/P4-VIDEO-VIEWER-STARTUP-A.md)。

## Current task: P4-PHOTO-VIEWER-NAV-A（2026-12-03）

**CLI 定向补验 / 测试改动独立复核通过**：用户选择个人项目优先 CLI，补测失败后 refresh、时间轴反向跨页和地图模拟范围，JUnit 60/60，本轮测试改动独立复核无覆盖削弱；真实人物 Forward/焦点、回收后滚动和地图 SDK 仍未验证。[任务卡](tasks/P4-PHOTO-VIEWER-NAV-A.md) · [报告](reports/P4-PHOTO-VIEWER-NAV-A.md)。

## Current task: P4-MAP-DUAL-ENGINE-COORDINATES-A（2026-12-03）

**功能已实现，定向验证通过；部分真实 SDK 场景待实际使用验证。** 双地图、百度坐标自动增量准备、直接视野及跨格聚合分页已实现；MapLibre 数据源 maxzoom 20、聚合 19、地图最大 19。定向 CLI 31/31，复用既有独立审查；百度边界/特殊地区及跨浏览器重复转换仍有限制。详见[任务卡](tasks/P4-MAP-DUAL-ENGINE-COORDINATES-A.md)及[报告](reports/P4-MAP-DUAL-ENGINE-COORDINATES-A.md)。

## Current task: P4-PERSON-MATCH-THRESHOLD-047（2026-12-03）

**SCOPED PASS / TERRA HIGH REVIEW PASS**：自动归组 0.47，人工重新分组与同图比较保留 0.50；合成组合 140 passed / 6 skipped、补充 44/44 及 17/17，重叠不相加。用户指定的独立 Terra High 全受影响面复核无 P0–P3，补跑 23/23；真实图库准确率未验。[任务卡](tasks/P4-PERSON-MATCH-THRESHOLD-047.md) · [报告](reports/P4-PERSON-MATCH-THRESHOLD-047.md)。

## Current task: P4-SQL-BOUNDED-RESULTS-A（2026-12-02）

**SCOPED PASS（2026-12-03）**：缺失 reconciliation 和 profile 有界检查已完成；事务异常清理、文件检查分页与并发拒绝已补齐，受影响组合 116/116，独立 Sol High 复核及复看通过。真实磁盘及持续写入下的重试频率未量化。[任务卡](tasks/P4-SQL-BOUNDED-RESULTS-A.md) · [报告](reports/P4-SQL-BOUNDED-RESULTS-A.md)。

## Current task: P4-FACE-ASSOCIATION-HOTPATH-A（2026-12-02）

**SCOPED PASS（合成数据）**：受影响组合 163/163，新增事务异常回滚及重试后定向 12/12（组合证据）；用户接受既有独立 Sol High 复核。合成批次显示已有归属脸可减少候选读取，待决策脸无可证实的快照收益；真实图库、真实模型及规模性能未验。[任务卡](tasks/P4-FACE-ASSOCIATION-HOTPATH-A.md) · [报告](reports/P4-FACE-ASSOCIATION-HOTPATH-A.md)。

## Current task: P4-MEDIA-DECODE-MEMORY-GUARD-A（2026-12-02）

用户要求四项连续实施后集中验收；第二项部分实现，RAW 业务及 ARW unpack 探针共用每进程单槽，解码/媒体组合 74/74，ARW 尺寸会话合并后受影响组合 66/66，等待取消组合 52/52、模拟内存耗尽后组合 84/84，OCR 等待超时修复后 97 passed / 11 skipped，4 个现有公开 ARW 样片尺寸与解码一致；Sol High 复核并复看修复；跨阶段缓存试验发现身份竞态及批次退化已撤回，最终受影响组合 183/183；跨进程上限、跨阶段重复 unpack、降采样质量及真实模型待完成。[任务卡](tasks/P4-MEDIA-DECODE-MEMORY-GUARD-A.md) · [报告](reports/P4-MEDIA-DECODE-MEMORY-GUARD-A.md)。

## Current task: P4-FRONTEND-RESOURCE-LIFECYCLE-A（2026-12-02）

**IMPLEMENTED / VALIDATION PENDING**。节点 Blob URL 及迟到请求管理、人物选中快照清理已实现；修正两项基线测试问题后受影响组合 37/37。隔离浏览器覆盖 2520 项列表、详情返回、搜索预览重搜及人物跨页选择；窄屏列表与搜索收藏及预览翻页已观察；迟到详情问题已修复并经 Sol High 复看；精确页数、Heap 和键盘全流程待验。[任务卡](tasks/P4-FRONTEND-RESOURCE-LIFECYCLE-A.md) · [报告](reports/P4-FRONTEND-RESOURCE-LIFECYCLE-A.md)。

## Current task: P4-MAP-PERF-MEMORY-GUARD-B（2026-12-01）

**IMPLEMENTED / VALIDATION PENDING**。2026-12-02 简短定向复测 14/14；跨虚拟窗口键盘与 681–850px 页面滚动候选已修；隔离浏览器 10/25/50 页各 328 个 DOM、4 次往返 8 次收藏读取，日期与收藏部分验证；JUnit 65/65。隔离百度 SDK 底图、键盘标记和收藏/预览 smoke 通过；Terra High 发现反向导航 P2，修复后复审无新增 P0–P3、定向 26/26。用户接受 Terra High 代替 DS-H；JS Heap、离屏解码资源、聚合仍待完成。[任务卡](tasks/P4-MAP-PERF-MEMORY-GUARD-B.md) · [报告](reports/P4-MAP-PERF-MEMORY-GUARD-B.md)。

## Current task: P4-MAP-PERF-MEMORY-GUARD-A（2026-12-01）

**LUNA HIGH FOLLOW-UP / VALIDATION PENDING**。虚拟网格回收丢失焦点的 P2 已修复，9/9 定向测试及隔离窄屏观察后经 Luna High 跟进复核关闭；该复核非 DS-H。地图有界网格、收藏清理及悬停候选已实现；定向 JUnit 65/65，10/25/50 页仅 Node 模拟，隔离浏览器 16 项基础流程部分验证。真实 DOM/heap、地图聚合与共享收藏完整浏览器验收、独立审查待完成；旧地图 review/focus 夹具 7 例在基线亦失败。[任务卡](tasks/P4-MAP-PERF-MEMORY-GUARD-A.md) · [报告](reports/P4-MAP-PERF-MEMORY-GUARD-A.md)。

## Current task: P4-BAIDU-CONVERTOR-QPS-GUARD（2026-12-01）

**IMPLEMENTED / USER SMOKE OK / VALIDATION PENDING**。原限流、去重及旧图层保护基础上新增有界队列、过期清理和无回调拒绝；新增受影响组合 27/27，初次网格测试因 C 盘满失败，改用项目内临时目录复跑通过。Sol High 复核发现等待量低估并复看修复；真实 SDK 故障、聚合及缓存实际内存待验。[任务卡](tasks/P4-BAIDU-CONVERTOR-QPS-GUARD.md) · [报告](reports/P4-BAIDU-CONVERTOR-QPS-GUARD.md)。

## Current task: P4-SOURCE-BUILD-PAUSE-A（2026-12-01）

**IMPLEMENTED / SOL HIGH REVIEW PASS / VALIDATION PENDING**。独立 GPT-6.2 Sol High 全受影响面复核指出快速恢复、关闭、Face 发布及轮询问题，修复并复审通过；隔离浏览器复验暂停/继续和窄屏。真实权重相关测试因缺件跳过，实机模型与 GPU 未验；不标整卡 PASS。[任务卡](tasks/P4-SOURCE-BUILD-PAUSE-A.md) · [报告](reports/P4-SOURCE-BUILD-PAUSE-A.md)。
## Current task: P4-SCAN-REGISTRATION-SAFETY-A（2026-11-29）

**STOPPED / DESIGN REVIEW**。统一 Runner 执行 FULL/FAST 需要模式冲突、共享 outcome/delta、取消与关闭协议，改动不局部；建议暂缓，保留独立扫描的低频阻塞及双入口竞争风险。未改产品代码。[任务卡](tasks/P4-SCAN-REGISTRATION-SAFETY-A.md) · [报告](reports/P4-SCAN-REGISTRATION-SAFETY-A.md)。

## Current task: P4-FOREGROUND-SOURCE-REGISTRATION-A（2026-11-29）

**SOURCE SCOPED PASS / INDEPENDENT REVIEW PASS / USER ACCEPTED**。来源登记完整受影响面只读审查无具体 P0–P3；同一合成 JUnit 组合独立复跑 54/54、退出 0。用户确认接受既有审查结果，不再要求 DS-H；扫描登记仍为独立 STOPPED 任务。[任务卡](tasks/P4-FOREGROUND-SOURCE-REGISTRATION-A.md) · [报告](reports/P4-FOREGROUND-SOURCE-REGISTRATION-A.md)。

## Current task: P4-PLACE-MAP-BAIDU-A（2026-11-28）

**IMPLEMENTED / VALIDATION PENDING**。百度 SDK 合成错误响应复现状态码丢失；页面内有界缓存减少重复转换，定向 JUnit 20 passed。现场原因、最终浏览器验收和独立 DS-H 审查仍待验证。[任务卡](tasks/P4-PLACE-MAP-BAIDU-A.md) · [报告](reports/P4-PLACE-MAP-BAIDU-A.md)。

## Current task: P4-FOREGROUND-CATALOG-WRITE-LANE-A（2026-11-27）

**SCOPED PASS / SOL HIGH REVIEW PASS**。15 条前台写路由复用 B1 单 Worker；受影响组合 94 + 56 + 14 passed，正常/延迟关闭、混合队列及完整 lifespan 后持锁读取通过。未运行 lifespan 的初次测试暴露服务未初始化时读取等待锁；独立 Sol High 复现：启动恢复延迟且写队列满、SQLite 持锁时，503 脱敏会同步重试恢复并阻塞事件循环；B1 补跑 181/181，已修复脱敏恢复重试；修复后受影响 94/94、补充 2/2，独立 Sol High 复审通过。普通读取在启动恢复延迟时仍可能同步等待。未访问真实图库、未提交。[任务卡](tasks/P4-FOREGROUND-CATALOG-WRITE-LANE-A.md) · [报告](reports/P4-FOREGROUND-CATALOG-WRITE-LANE-A.md)

## Current task: P4-FOREGROUND-API-WRITE-ISOLATION-A（2026-11-27）

**STOPPED / SOL REVIEW CHANGES REQUIRED**。独立 Sol 发现扫描登记与执行共用线程违反 202/同源复用，以及扫描身份交接、关闭与 lease、登记删除竞态等问题；原候选未通过，删除来源等路径暂缓。未改产品代码、未运行产品测试；[任务卡](tasks/P4-FOREGROUND-API-WRITE-ISOLATION-A.md) · [设计报告](reports/P4-FOREGROUND-API-WRITE-ISOLATION-A.md) · [较小设计卡](tasks/P4-SCAN-RUNNER-REGISTRATION-DESIGN.md)。

## Current task: P4-BUILD-STATUS-ACCURACY-A（2026-11-27）

**IMPLEMENTED / SOL REVIEW PASS / VALIDATION PENDING**。独立 Sol 全影响面复核发现的统计查询性能、候选状态与交互竞态已修复并复审通过；最终受影响组合 160 passed / 1 skipped。原组合 3 个失败在原始 HEAD 同样复现，未在最终组合重跑；原卡 DS-H 审查及实际任务状态浏览器验收仍待完成。未访问真实图库、未提交或发布。[任务卡](tasks/P4-BUILD-STATUS-ACCURACY-A.md) · [执行报告](reports/P4-BUILD-STATUS-ACCURACY-A.md)

## Previous task: P4-CATALOG-CONCURRENCY-B1（2026-11-27）

**SCOPED PASS / TERRA HIGH REVIEW PASS**。12 个人物写路由迁入专用单写 Worker。合成库验证持锁时健康与人物详情仍响应、改名重放、满队列 503 和关闭清理。独立首轮 P2 已修复为 5 秒宽限后延迟清理，独立复跑 34/34，复审通过。定向 JUnit 225/225，Ruff、compileall、diff-check 通过。B2 仍以实测持续写锁饥饿为启动条件。[任务卡](tasks/P4-CATALOG-CONCURRENCY-B1.md) · [执行报告](reports/P4-CATALOG-CONCURRENCY-B1.md)

## Current task: P4-CATALOG-CONCURRENCY-A1（2026-11-27）

**A1 IMPLEMENTED / VALIDATION PENDING**。共享照片跨来源明细失效和摘要失败后旧统计残留两项 P2 已修复。Terra High 最终独立复核 `REVIEW PASS`，定向重跑 9/9，退出码 0。续修受影响组合 161 通过、11 个既有前端断言失败，失败节点与基线一致。A1 浏览器失败与重试已有自动回归，仍待现场验收。 [任务卡](tasks/P4-SOURCE-DETAIL-STABILITY.md#a1--图库明细读取与前台响应) · [执行报告](reports/P4-CATALOG-CONCURRENCY-A1.md)

## Previous task: P4-CATALOG-CONCURRENCY-A0（2026-11-26）

**A0 SCOPED PASS / TERRA HIGH REVIEW PASS**。合成子进程复现 `_lock` 与 `_activity` 双向互等，修改为锁外注册 Future 完成回调。复现前 1 个目标失败、4 个阴性对照通过，修复后 7 个新增场景及最终受影响 JUnit 328/328 通过。取消/关闭、Memories 和数据根 lease 回归通过。 Ruff、compileall 和 diff-check 通过。用户指定的独立 Terra High 完整受影响面审核通过，独立重跑 7/7，无 P0/P1/P2 发现。提交 `3d6ad4f` 已推送至 `origin/master`。详见[工作包 A 任务卡](tasks/P4-SOURCE-DETAIL-STABILITY.md#a0--查询池锁序p0)和[诊断报告](reports/P4-CATALOG-CONCURRENCY-DIAGNOSTIC.md#a0-后续验证--查询池锁序死锁)。

## Current task: P4-MEDIA-ARW-WEBP-A（2026-11-26）

**IMPLEMENTED / VALIDATION PENDING**：ARW 接入共享 RAW、人脸/OCR、语义输入、原始 EXIF/GPS 和限定历史恢复；三张公开横拍样片源码通过，隔离建库复建零解码。最终受影响 JUnit **319 passed / 4 skipped**（缺 OCR 权重）；本机冻结程序隔离 ARW/WebP JPEG smoke 通过。真实竖拍/GPS、真实模型、完整故障矩阵和独立 DS-H 审查 PENDING。媒体一次性限制仅在失败缓存保留期间有效。详见[任务卡](tasks/P4-MEDIA-ARW-WEBP-A.md)和[报告](reports/P4-MEDIA-ARW-WEBP-A.md)。未访问真实图库。

## Current task: P4-PLACE-CN-AUTO（2026-11-26）

**IMPLEMENTED / VALIDATION PENDING**：refresh 在 GPS 后自动推进 CN 全量或增量处理，复用现有表和版本标记；合成 5,101 条跨批次及 5,000 条续做通过。受影响 JUnit 91/91，最后并发初始化修正后 CN/UI 定向 18/18；为组合证据。用户接受已有 Terra High 简要独立复核作为本任务审查，两项状态展示问题修复并复看通过，修复后 CN/UI JUnit 19/19。内置浏览器不可用，任务卡完整故障矩阵仍 PENDING，未访问真实图库。详见[任务卡](tasks/P4-PLACE-CN-AUTO.md)和[报告](reports/P4-PLACE-CN-AUTO.md)。

## Previous task: P4-PHOTO-RANDOM-BROWSE-TIME（2026-11-26）

**SCOPED PASS / USER ACCEPTED**。随机页按可信拍摄时间、受控文件创建时间、未知的顺序显示，普通列表保留加入时间；每页批量读取时间，仅对缺失者查受控位置。定向 JUnit 22/22，用户确认实测通过并豁免独立只读复核。未记录用户实测设备或截图。详见[任务卡](tasks/P4-PHOTO-RANDOM-BROWSE-TIME.md)和[报告](reports/P4-PHOTO-RANDOM-BROWSE-TIME.md)。

## 父专项 P4-CATALOG-CONCURRENCY-STABILITY（2026-11-27）

**A0、B1 已通过各自限定范围验收，A1 简单验收待收口，B2 条件实施**。数据库并发与前台响应稳定性专项，统一诊断、分开实施、联合验收。工作包 A [P4-SOURCE-DETAIL-STABILITY](tasks/P4-SOURCE-DETAIL-STABILITY.md)：图库明细请求去重/缓存、未建库空 scope 快速路径、只读 Worker 与 SQL 诊断。工作包 B [P4-FOREGROUND-WRITE-FAIRNESS-A](tasks/P4-FOREGROUND-WRITE-FAIRNESS-A.md)：人物写操作线程隔离、前台写意图、后台安全批次让步及任务恢复。父任务：[P4-CATALOG-CONCURRENCY-STABILITY](tasks/P4-CATALOG-CONCURRENCY-STABILITY.md)。执行顺序为共享诊断 → A → B → 联合并发回归；两工作包不并行修改共享调度基础设施。A1 的启动门槛已由用户确认收口。


## Previous task: P4-ORPHAN-ASSET-CLEANUP-FIX（2026-11-19）

**SCOPED PASS / SOL REVIEW PASS / USER ACCEPTED**。搜索默认 PRESENT；零位置资产经明确预览和确认后分批复核清理，复用持久 scope、屏障和向量删除协议。最终定向 169 项通过，增强 catalog 重开后的清理及索引组合 65 项通过；最终产品全量 3,879 项，23 个历史失败、52 skipped、无新增失败。按用户指定独立 Sol 完整影响面复核无剩余代码阻断项；用户确认实测通过，未记录用户实测设备或截图。实现验收未清理真实图库。详见[任务卡](tasks/P4-ORPHAN-ASSET-CLEANUP-FIX.md)和[报告](reports/P4-ORPHAN-ASSET-CLEANUP-FIX.md)。

## Previous task: P4-SEMANTIC-FAILED-JOBS-RECOVERY（2026-11-19）

**IMPLEMENTED / SOL REVIEW PASS / ACCEPTANCE PENDING**。候选按当前版本、PRESENT 位置和向量确认情况区分有效失败与历史失效。独立 Sol 发现的待确认向量续接、退避及上限、复扫恢复、并发范围判定问题已修复，修复后 **9 项定向测试全通过**，复审无阻塞项。浏览器连接超时，页面验收待完成。详见[任务卡](tasks/P4-SEMANTIC-FAILED-JOBS-RECOVERY.md)和[报告及升级恢复步骤](reports/P4-SEMANTIC-FAILED-JOBS-RECOVERY.md)。未访问用户图库。

## Previous task: P4-BUILD-STABILITY-A2（2026-11-12）

**CODE_VALIDATED / HARDWARE_PENDING**：最终代码完成 D 阶段 Worker 清理、跨重启时钟安全与 B/C/D/E 回归，独立 DS-H 高推理只读终审 **REVIEW PASS**，无 P0/P1/P2。八类后台 Worker 在关闭成功后才清引用，线程自有 SQLite/catalog 在创建线程内重试；单 Worker 失败不阻断其他安全关闭，线程/Future/cleanup failure 存在时保留数据目录租约。`Catalog.close()` 首次失败可重试且不重复释放已成功资源。时钟按数据根维护不透明应用 owner 与进程高水位，覆盖“前跳→重启且仍在未来→回拨→下一次写事务恢复”；只回收先前应用 owner 的未来 RUNNING lease，不改当前进程、无前缀 CLI lease 或批量任务状态。升级前无 `app:` 前缀的旧 lease 不自动回收，作为避免误伤 CLI 的一次性兼容边界。最新证据：Worker 10/10、时钟 4/4、D 受影响 196/196、scope 缓存 118/118、OCR 串扰修复 96/96、B/C/D 扩展 336 passed/33 skipped/0 failed。最终完整 `final-full-r5.xml` **3853 项：3777 passed / 24 failed / 52 skipped / 0 errors，退出码 1**；24 个失败全部属于历史 26 项集合，新增失败 0、新增 skip 0，两项历史失败消失。Ruff、compileall、Node 语法和 diff-check 通过。本机仅 RTX 4060 Laptop 8188 MiB + NVMe SSD，不是 GTX 1660 6GB + 机械硬盘，且无目标真实模型权重，因此真实 Qwen/Face/OCR、显存切换、HDD 长时恢复全部 PENDING，A2 不得标 `FINAL_ACCEPTED`。详见[任务卡](tasks/P4-BUILD-STABILITY-A2.md)和[最终报告](reports/P4-BUILD-STABILITY-A2.md#2026-11-14-a2-最终收尾worker-清理跨重启时钟与-e-回归)。未提交、未推送。

## Previous task: P4-BUILD-STABILITY-A（2026-11-12）

**IMPLEMENTED / VALIDATION PENDING**：视频提前准备及类型纠正已实现；用户反馈移除 poster 与内存取帧均黑屏；已撤回两次尝试并恢复缩略图封面，恢复效果待复测，高清封面未解决。原受影响定向 106/106，修复定向 39/39，Node 和 diff-check 通过。用户浏览器、实机前后计时及独立审查待完成。[任务卡](tasks/P4-VIDEO-VIEWER-STARTUP-A.md) · [报告](reports/P4-VIDEO-VIEWER-STARTUP-A.md)。

## Previous task: P4-LOCK-CONTENTION-RECOVERY-D（2026-11-11）

D 已补充真正发生在 `BACKGROUND_MODEL_SLOT` 等待过程中的异步取消测试，并完成锁范围调用链审查。C 的提交状态已核实：本地 HEAD、`origin/master` 与 GitHub `master` 均为 `7a24a338c416067252a058d9cc3b79e60e3f2e7d`。新增测试等待中取消后返回 `CANCELLED` 原因，保留单条原 revision 待办且不进入 detect；释放锁后同一 job 可续做。最终受影响 JUnit **226 项：203 passed / 23 skipped / 0 failed / 0 errors**；`uv run ruff check .`、`python -m compileall -q src/photo_search tests`、`git diff --check` 通过。真实 GPU/人脸权重及 Windows EXE 未验证；完整 suite 的历史 24 项范围外失败未重跑。D 当前仅本地修改，未提交/推送。详见 [D 收尾记录](tasks/P4-LOCK-CONTENTION-RECOVERY-A.md) 与 [执行报告](reports/P4-LOCK-CONTENTION-RECOVERY-A.md)。

## Previous task: P4-LOCK-CONTENTION-RECOVERY-C（2026-11-10）

C 已修复：刷新人脸识别复用有界/可取消的 60 秒 `BACKGROUND_MODEL_SLOT` 等待；忙/取消时将本轮新 delta 优先、余量补旧 backlog，幂等持久化后续工作；runner 的 30 秒恢复预算按 `_run_one()` 累计，最多3次并核验有效、过期与缺失 job/lease。受影响 JUnit **225 项：202 passed / 23 skipped / 0 failed / 0 errors**，含 A/B/P4-02V 相关回归；Ruff、编译、diff-check 通过。Luna H 独立只读复核 **REVIEW PASS**，无未关闭 P1/P2。C 已由用户授权提交并推送，提交 `7a24a33`；本轮重新核对本地 HEAD、`origin/master` 和 GitHub master 均指向完整 SHA `7a24a338c416067252a058d9cc3b79e60e3f2e7d`。历史完整套件的 24 项范围外失败、真实 GPU 和 Windows EXE 状态继续按下方记录。详见 [C 续修记录](tasks/P4-LOCK-CONTENTION-RECOVERY-A.md) 与 [执行报告](reports/P4-LOCK-CONTENTION-RECOVERY-A.md)。

## Previous task: P4-LOCK-CONTENTION-RECOVERY-B（2026-11-10）

已补齐图库刷新模型锁范围、扫描 BEGIN 写锁争用恢复及来源删除的失效租约核对：普通 SCANNING 不持有模型槽，语义模型阶段有界等待并支持取消；仅 BEGIN 前 SQLITE_BUSY 进入现有 RETRY_WAIT 并由 runner 有界恢复；来源删除在事务内验证任务状态和有效租约。受影响与新增回归 **合并 217 项：194 passed / 23 skipped / 0 failed / 0 errors**，含 P4-02V 与上一卡 140 项集合；`ruff check .`、编译及 `git diff --check` 通过。Luna H 独立复核 **REVIEW PASS**。完整套件历史范围外 24 项失败未重跑。用户随后授权简单提交并推送，B 由 `6ee95b3` 推送至 `origin/master`；远端 hash 已核对。详见[续修记录](tasks/P4-LOCK-CONTENTION-RECOVERY-A.md)与[报告](reports/P4-LOCK-CONTENTION-RECOVERY-A.md)。

## Previous task: P4-LOCK-CONTENTION-RECOVERY-A（2026-11-10）

SQLite `Catalog.write()` 仅在 `BEGIN IMMEDIATE` 前对 `SQLITE_BUSY` 有界重试两次，保留原 5 秒 busy timeout 与事务/回滚语义；候选模型任务区分人脸槽位和语义查询占用，等待可取消，encoder 在 gate 内关闭并可靠释放锁。Luna High 首轮指出的两项测试缺口已补齐：合成隔离库中扫描线程在 drain apply 事务持锁时进入写边界；候选管理器真实运行 `semantic.build_index`，100 条后暂停并恢复至 101 条已确认、唯一向量。补测后受影响 JUnit **140 项、0 failures、0 errors、23 skipped**；Ruff 与 diff-check 通过；Luna High 跟进只读复核 **REVIEW PASS**。完整 unit/integration 首轮 **3,586 passed / 52 skipped / 26 failed**；24 项范围外失败未复跑全量。原始事故进程/线程日志缺失，真实 512D GPU 与权重依赖的人脸推理未验证。状态 **IMPLEMENTED / AFFECTED VALIDATION PASS / REVIEW PASS**；本次补测与文档已按用户要求提交并推送。详见[任务卡](tasks/P4-LOCK-CONTENTION-RECOVERY-A.md)与[报告](reports/P4-LOCK-CONTENTION-RECOVERY-A.md)。

## Previous task: P4-PLACE-BUNDLED-DATA-A（2026-11-04）

Windows 内置地名包与首次安装实现、`lunah` 工程复核 PASS；合成定向 JUnit 54/54。现从用户给出的 PhotoSearchData 包通过 `load_content()` 校验并锁定 dataset `geonames-asia-cities500-v1-cn-c3c03b41ffe4cbe3` 的数据及 Manifest SHA。用户选择自行执行发行验证；真实 ZIP/增量、区县/海外查询、许可签核和跨电脑测试仍 PENDING，未经许可核准不得公开分发。未下载/构建地名数据，未推送/发布。详见[任务卡](tasks/P4-PLACE-BUNDLED-DATA-A.md)与[报告](reports/P4-PLACE-BUNDLED-DATA-A.md)。

## Previous task: P4-WINDOWS-AI-MODEL-FIRST-RUN-SETUP（2026-10-24）

便携版首次 AI 模型准备入口、轻量状态、OCR 离线安装、Face 安全导入、Qwen 既有下载器集成与首用页已实现。便携 ZIP 归档仅放行与仓库源清单匹配的四项固定 OCR 资源并排除本机路径/validation 清单；真实 ZIP CRC/SHA 通过，16,040 项。续修官方 Face ZIP 成员布局：现支持根目录平铺或 `buffalo_l/` 目录两种一致布局，混合布局及原有安全检查仍拒绝。Face 首次准备定向 JUnit **22/22**；Ruff、Python 编译、diff-check 通过；Luna High 无 blocker。新 onedir validator `valid=true`，冻结隔离 API smoke `ok`、`problems=[]`。未重新下载模型，尚未用用户实际官方 ZIP 复测；需在更新便携包中重试 Face 准备。首次准备原定 JUnit **105 passed / 4 skipped / 0 failed（109 cases）**，冻结 OCR 安装/合成图识别与 API smoke 通过。真实进程强停阶段恢复仍未直接注入验证，状态 **IMPLEMENTED / VALIDATION PENDING**。用户授权本地提交，不推送或发布。详见[任务卡](tasks/P4-WINDOWS-AI-MODEL-FIRST-RUN-SETUP.md)与[执行报告](reports/P4-WINDOWS-AI-MODEL-FIRST-RUN-SETUP.md)。

## Previous task: P4-WINDOWS-EXE-STARTUP-CRASH-FIX（2026-10-23）

冻结 EXE 启动崩溃定位为 PATH 先命中 VanDyke 14.32 VC runtime；新构建仅为 PyInstaller 子进程优先 Windows System32。单次冻结构建后，bundle 校验通过，in-place API smoke `ok`，新包 `--help` exit 0。归档器曾将依赖 `tokenizers/models` 误报，窄修后复用同一 bundle 生成并全量校验 ZIP（16039 项），SHA-256 `B31AB115D02698CE5493C36C3C8D05D9144CCCC02C74DA80EBECC399C7D5E366`。JUnit 7/7 + 9/9、Ruff、py_compile、diff-check 通过。状态 **LOCAL PACKAGE PASS / GPU NOT TESTED**；GPU推理、第二台干净 Windows 未验证，报告 `suitable_for_sharing=false`。应用源提交 `e7becd6`，归档修复 `a221f79`；不推送、不发布。未访问真实图库/模型、未读 dump、未改系统环境。详见[任务卡](tasks/P4-WINDOWS-EXE-STARTUP-CRASH-FIX.md)、[报告](reports/P4-WINDOWS-EXE-STARTUP-CRASH-FIX.md)与[ZIP](../releases/PhotoSearch-v0.6.0-win-x64.zip)。

## P4-WINDOWS-RELEASE-ONE-CLICK（2026-10-23）

2026-10-23 发行脚本修复与完整复验：根因为 PowerShell `Move-Item` 不支持 `-NoClobber`。改用同卷 `IO.File.Move` 后，提交 `64a9353` 上完整构建、冻结 API smoke、ZIP CRC/SHA 与最终文件落盘通过；JUnit 11/11。个人候选 ZIP 为 16,041 项、5,966,987,843 bytes，SHA-256 `B69E9F42265F307AD16B274CFEFC9359E9E7B5BEADA7FB566523F19F9C741E35`，`Get-FileHash` 一致。仍未验证 GPU/第二台干净 Windows，未上传 Release；详情见同一卡与报告。

新增 tools/packaging/release_windows.ps1 一键个人便携 ZIP 编排。历史首轮空间预检停止及后续发布错误已在同一卡续验关闭；当前本机包验证通过，GPU 与跨电脑仍 pending。详见[任务卡](tasks/P4-WINDOWS-RELEASE-ONE-CLICK.md)与[报告](reports/P4-WINDOWS-RELEASE-ONE-CLICK.md)。

## P4-WINDOWS-NEW-PC-READY 续验（2026-10-23，冻结包收尾）

本机新电脑首次使用闭环 **SCOPED PASS**：按当前工作树重建 onedir/ZIP（PyInstaller exit 0；ZIP SHA-256 118614121DF2FD5BB4EA33F502A9EC822A786DB53DD552FFFD799E018B6BE8B7），冻结 API smoke exit 0；隔离空根 UI、固定权重导入、Qwen CUDA、3 张合成照片建库/浏览/文字和图片搜索、正常关闭/重启后持久化与再次搜索通过。N1–N7 本机范围 PASS；N6 为源码合成 OCR 实际推理 1/1，便携包不含 OCR 资源；N8 CLEAN_HOST_PENDING 按任务卡不阻挡本机交付。安全模拟 8/8，未下载官方 4GB 模型（OFFICIAL_4GB_DOWNLOAD_PENDING）。仅清可重建 .uv-cache 和 packaged smoke 创建的临时 onedir 副本，保留旧包、证据、`.tmp`、`test-results` 与 .venv；最终 D: 余约 1.78GB。未触碰真实照片/catalog、未修改授权模型目录，未提交/推送/发布或开始下一卡。详见[任务卡](tasks/P4-WINDOWS-NEW-PC-READY.md)与[执行报告](reports/P4-WINDOWS-NEW-PC-READY.md)。

## P4-PHOTO-MEMORIES-UX-A（2026-10-23）

回忆页已调整为“往年今日 / 那年这个月”两个独立分类路由；修复分类详情跳转时旧缩略图残留，切换目标后立即清空旧图并显示目标月份/年份加载态；回忆浏览器 Back 会使待完成预览请求失效。隔离合成图库浏览器已验证 2025→2024 月份切换、加载期间旧图清空、正确精选展示、月份详情直接冷加载及 Back/Forward；Luna High 定向复核通过。未改查询/API。“往年今日”详情直接冷加载等未测范围仍 PENDING，状态 IMPLEMENTED / VALIDATION PENDING。已本地提交，未推送；详见[任务卡](tasks/P4-PHOTO-MEMORIES-UX-A.md)与[报告](reports/P4-PHOTO-MEMORIES-UX-A.md)。

## P4-PHOTO-MEMORIES-A（2026-10-23）

智能回忆第一版已实现：首次进入后启动单只读后台线程，按年渐进发现；日查询按4时段限240候选，月查询按日/来源采样，单SQL 75ms预算，精选最多24，卡片缓存最多32。最终受影响 JUnit **48/48**（回忆、普通合集、拍摄日期提取集成），Ruff/py_compile/Node/diff-check 通过；日期补提取会递增共享图库修订且同结果重放幂等。Luna High 最终只读复核 **PASS，无代码 blocker**。隔离内置浏览器验证主要卡片、月份精选/全部日期、Viewer/详情 Back/Forward、保存合集、1440×900及约450px面板；30万合成元数据检查索引计划及前后台浏览延迟，另对30万全失效路径候选验证75ms预算的未完成状态、手动重试和活动 SQLite 取消。无整库扫描/无界队列；均为定向样本，不是容量认证。本卡功能与资源边界验收 **SCOPED PASS**；所有日期抽取错误/重试组合、原生200%缩放及冷缓存/其他硬件仍未验证，不构成正式容量认证。未访问真实图库/原图/模型，已本地提交，未推送。详见[任务卡](tasks/P4-PHOTO-MEMORIES-A.md)与[执行报告](reports/P4-PHOTO-MEMORIES-A.md)。

2026-10-23 状态恢复续修：修复离开页面取消覆盖目录终态、以及 MORE/CANCELLED/STALE 被误报为空结果；回忆单元/API **16/16**，内置浏览器隔离合成数据验证离开/返回恢复轮询、MORE 提示与月份卡片，Luna High 子代理独立复核 PASS。无真实图库/额外规模测试；未提交或推送。详见同一执行报告。

## P4-WINDOWS-NEW-PC-READY 续验（2026-10-23，主流程范围）

用户选择先验主流程。本轮内置浏览器从当前源码图库管理 UI 登记 3 张隔离合成 JPEG，点击建库至 Qwen 512D EXIF v2 语义索引 3/3，浏览三张照片并完成文字搜索 3/3；重启同一隔离数据根后来源仍为 1 个，再次搜索仍返回 3/3。A 冻结 EXE 已有 GPU 建库、图文搜索与重启证据，组合证据不等于冻结包包含本轮 UI。N1/N2/N4 既有结果复用。N3 下载保护、N6 OCR、N7 窄屏和 frozen-UI 完整复验、N8 干净主机继续 PENDING；不作为本轮主流程已执行项。另在图库管理首次使用页发现并修正暗色主题下的低对比卡片底色，浏览器当前宽视口复看通过。D: 本轮可用约 14.2 GB。未触碰真实照片/catalog，Qwen 指定目录只读；主流程服务与 Worker 已停止，隔离数据/日志保留。总体 **IN PROGRESS / ACCEPTANCE PARTIAL**。详见[续验报告](reports/P4-WINDOWS-NEW-PC-READY.md)与[任务卡](tasks/P4-WINDOWS-NEW-PC-READY.md)。

## P4-PHOTO-RANDOM-BROWSE（2026-10-23）

随机照片模式、只读抽样/摘要 API 已实现：默认每批 300 张，可调 1–1000，50 张滚动页和显式下一批；12 个环形索引窗口、最多 12,000 候选，近期 1,200 ID 尽量避重，图库较小允许重复。sessionStorage 恢复当前批及滚动位置；pending 摘要失败可恢复当前批并重试相同 ID。定向 JUnit **18/18**、Ruff、py_compile、Node 语法和 diff-check 通过；Luna High 跟进无 blocker。隔离 65 张图库内置浏览器验证窄屏/主要流程并且控制台无错误；桌面宽视口未能在面板中确认，故 **IMPLEMENTED / VALIDATION PENDING**。30 万 fixture 不可用，未访问真实图库/模型，已本地提交、未推送。详见[任务卡](tasks/P4-PHOTO-RANDOM-BROWSE.md)与[执行报告](reports/P4-PHOTO-RANDOM-BROWSE.md)。

## P4-WINDOWS-PORTABLE-RELEASE-A 执行状态（2026-10-23 续验）

既有 onedir/ZIP 为 15,869 项、11,499,324,195 / 6,258,093,080 bytes，SHA-256 c84c9605…；冻结 Qwen spawn Worker CUDA 512D/1024D、隔离合成建库/图文搜索/重启查询：V4 PASS。V1 PASS、V2 LOCAL_ISOLATION_PASS、V3/V5 PARTIAL、V6 CLEAN_HOST_PENDING；全量回归 3,544 项有 21 项范围外失败、52 跳过，受影响 Provider/Worker/Manifest 68/68 通过。续修将 PersonService facade 改为惰性导入以避免 API 查询导入循环，补 frozen manifest root 与导入顺序测试，并修正 random-browse 测试导入拼写；两项新增检查已包含在 68/68 结果中。状态仍为 IMPLEMENTED / VALIDATION PENDING。按用户要求本地提交，未推送/发布。未访问真实照片/catalog。详见[任务卡](tasks/P4-WINDOWS-PORTABLE-RELEASE-A.md)与[报告](reports/P4-WINDOWS-PORTABLE-RELEASE-A.md)。

## Current task: P4-UI2-COPY-DAILY-UX（2026-10-23）

已修正空图库入口、浏览状态区分、照片节点回收提示、搜索筛选/候选摘要、地点操作反馈和地图底图降级说明；用户文案原则已加入视觉规范。Luna High 完整及增量只读复核均通过、无 blocker，并促成地点友好错误、路径脱敏覆盖、地点空状态和读取失败/无结果的正确区分。定向 JUnit **56 passed**，5 个相关 JS 语法检查与 `git diff --check` 通过。内置浏览器用隔离合成图库及独立空图库检查照片筛选、搜索、地点只读状态、地图无 Key 降级和图库来源入口；没有执行写入。模型、人物维护、OCR故障及维护触发状态未逐项浏览器验证，故状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。未访问真实图库，未提交/推送/发布。详见[任务卡](tasks/P4-UI2-COPY-DAILY-UX.md)与[报告](reports/P4-UI2-COPY-DAILY-UX.md)。

## P4-UI2 版本信息文案统一（2026-10-23）

人物页此前未填充 `#app-meta`，现已补上 capabilities 版本探测；并按本轮反馈将首页、搜索、人物、地点页统一为“版本 · 图库格式”，移除容易误解的访问/整理说明。隔离内置浏览器四页复核通过；前端文案定向断言 **2/2**、四个受影响 JS 的 `node --check` 与 `git diff --check` 通过。合成服务已停止，未访问真实图库；原全站任务仍 **IMPLEMENTED / ACCEPTANCE PARTIAL**。详见[主报告](reports/P4-UI2-OVERALL-UX-POLISH.md)。

## P4-UI2 三阶段最终验收对齐（2026-10-23）

使用新建隔离合成数据根 `.tmp/P4-UI2-final-acceptance-20261023/PhotoSearchData` 实际浏览器验证固定人物范围（2 项）和固定合集范围（4 项）取消后旧结果清空；页面提示需显式重搜，点击“全库搜索”后才呈现无范围的 12 项结果。另验证照片列表滚至底部→照片 2→完整详情；Back 依次回查看器和保留底部滚动视口的列表，Forward 依次恢复查看器和详情。无范围/结果错配、静默扩大或重复压入历史，无本轮复现的实际 blocker。

阶段结论：全站基础导航/历史中已验路径 **SCOPED PASS**、整体仍 **IMPLEMENTED / ACCEPTANCE PARTIAL**；搜索与图库管理展示阶段 **SCOPED PASS（UI）**；照片/相册 PH3-01～03 文案/CSS 范围 **SCOPED PASS（限定 UI）**、阶段整体仍 **IMPLEMENTED / ACCEPTANCE PARTIAL**。工具限制：浏览器不能注入/枚举 sessionStorage、不能验证原生 200% 缩放；环境限制：无智能排名模型/缓存和地图瓦片 Key；覆盖限制：中间 CSS 断点、所有滚动采样时机/来源组合仍待验。未验证项不是本轮实际阻断或通过证据。更新：[主任务卡](tasks/P4-UI2-OVERALL-UX-POLISH.md)、[主报告](reports/P4-UI2-OVERALL-UX-POLISH.md)、[PHASE3卡](tasks/P4-UI2-UX-PHASE3.md)和[PHASE3报告](reports/P4-UI2-UX-PHASE3.md)。本轮仅更新文档，未重跑自动化/Node；`git diff --check` **通过**。未触碰真实图库/原图，未提交、推送或发布。

## Current task: P4-UI2-UX-PHASE3（2026-10-23）

照片/合集相关页面完成局部视觉收口：缩短照片时间说明与智能合集引导，保留完整时间字段政策和 5,000 候选上限；修复人物页窄屏刷新控件拉伸。追加搜索页头工具行：模型入口移至搜索框下方，索引状态/性能诊断归入右侧浮层；1265px 与约 320px 隔离浏览器观察通过，4 项定向 UI JUnit 通过。中等宽度 Codex 面板曾见横向滚动，CSS 断点浏览器测量仍 PENDING。此前基于隔离合成图库检查照片、人物、普通/智能合集、地点、地图和 viewer 的桌面/470×740 页面与关键返回流；未导出截图。定向 JUnit **75/75**、Node 语法、`git diff --check` 通过。已追加验证合集分页（20→22 项并耗尽）、人物批量模式进入/选择/清空/退出、viewer 放大至 125%/重置 100%/适窗/信息栏折叠展开，以及地图聚类后开关 viewer 并保留 8 张范围。Luna High 独立只读复核未发现实现 blocker。已补入 1600×900 横图与 900×1600 竖图的桌面/470×740 fit、100% 与信息栏观察；智能排名缓存/排序结果（合成规则为 FILTER 且无模型缓存）及地图底图仍 PENDING，故不标 PASS。状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**，未提交/推送；未访问真实图库，未启动模型或后台刷新。详见[任务卡](tasks/P4-UI2-UX-PHASE3.md)与[报告](reports/P4-UI2-UX-PHASE3.md)。
## Current task: P4-SEARCH-AUTHORITY-LIMIT-FIX（2026-10-23）

旧 session-backed 纯筛选搜索的权威候选列表与 `MAX_SESSION_IDS` 共用 5000 上限；4319 项隔离合成数据按页完整遍历无重复/遗漏/错序，5005 项正确截断并报告真实总数。文字、语义、图片通道与会话/契约定向回归 **114 passed / 0 failed / 0 errors / 0 skipped**；Ruff、Python 编译与 `git diff --check` 通过。未修改 JS，未访问真实图库，未运行全仓/规模测试，未推送。详见[任务卡](tasks/P4-SEARCH-AUTHORITY-LIMIT-FIX.md)与[报告](reports/P4-SEARCH-AUTHORITY-LIMIT-FIX.md)。

## Current task: P4-UI2-OVERALL-UX-POLISH（续做至 2026-10-23）

状态校正（2026-10-23）：本节下方先前记录的“固定范围重提交待验”已由本页顶部最新最终收尾记录关闭；人物与合集范围取消后均须显式点击全库搜索。原生 200%、浏览器直接注入损坏快照、地图瓦片及其它未覆盖项仍待验证。

P4-UI2-OVERALL-UX-POLISH 已完成共享查看器 Back/Forward、人物/地点/合集导航、搜索历史与快照修复，以及前述定向浏览器验收。任务二按已确认映射完成搜索高频条件/高级筛选重排和图库管理“概况→来源→搜索模型→空间与维护”分区；窄屏 header 复核发现的定位问题已修正。根 AGENTS.md 浏览器验收章节已并入长期 UI 2.0 规则，视觉 tokens 文档补充精简验收与控件选择规则。任务二 Codex 内置浏览器实测桌面 1280×900、窄屏 450×900，检查搜索筛选/12 项网格/错误状态、图库来源/模型/维护，以及照片查看器 Back 返回和相邻地点页；**UI 视觉 SCOPED PASS**。真实模型检查/切换与有效地点数据筛选因隔离图库无模型/地点样本未验证，截图工具不能导出到项目目录。定向 JUnit **11/11**（`task2-focused-final.xml`），`node --check`（app.js、search.js）及 `git diff --check` 通过。原全站任务仍 **IMPLEMENTED / ACCEPTANCE PARTIAL**，原有地图瓦片、损坏快照浏览器注入、精确滚动采样、固定范围重提交及原生 200% 缩放等边界保留。未访问真实图库/原图，未运行全仓、GPU 或规模性能验证；未提交、未推送、未发布。详见[任务卡](tasks/P4-UI2-OVERALL-UX-POLISH.md)与[报告](reports/P4-UI2-OVERALL-UX-POLISH.md)。

## Current task: P4-RELEASE-060 — 0.6.0 版本标记更新（2026-10-22）

**0.6.0 个人源码测试版已发布为 GitHub Pre-release**：[Photo Search 0.6.0 — Personal Beta](https://github.com/szzeng/aisearch/releases/tag/0.6.0)。应用、API/OpenAPI、包、uv.lock 本地项目项、直接版本断言、README 与 CHANGELOG 已更新；Catalog Schema 43、API v1。Annotated tag `0.6.0` 指向候选 `e9a3892`；master/tag 已推送。按用户要求，本次未重新运行验证；真实图库、Qwen 1024D 建库/切换、Windows 安装包与容量/性能认证未包含在本次验证范围。详见[任务卡](tasks/P4-RELEASE-060.md)与[更新记录](reports/P4-RELEASE-060.md)。

## Current task: P4-OCR-EVERYDAY-QUALITY (2026-10-22)

OCR @4 uses RapidOCR text_score 0.5 with existing PP-OCRv4 Mobile weights; @3 config stays frozen at 0.0. Active CPU/GPU profiles have separate hashes. Historical OCR remains readable, v4 enqueue is idempotent, offline sources are skipped without removing text, and progress counts actual active-version task states. Affected OCR JUnit 183 passed / 19 skipped / 0 failed; Ruff, py_compile, diff-check and synthetic CPU model smoke passed. Actual read-only weights check verified all pinned files. Real-library processing and GPU smoke were not run. Luna H follow-up review PASS; the default-hash finding was fixed. Locally committed on user request; not pushed. See [task card](tasks/P4-OCR-EVERYDAY-QUALITY.md) and [report](reports/P4-OCR-EVERYDAY-QUALITY.md).

## Current task: P4-UI2-SHELL-COLLECTION-NAV-A（2026-10-21）

修复人物、地点、搜索、地图等独立页面侧栏漏掉“照片合集”入口的问题；五个 shell 页面现共用同一 `/?view=photo-collections` 入口。定向 JUnit **4/4** 通过；隔离内置浏览器及用户实测均确认人物和地点页可进入合集目录。Luna H 有界独立复核 **PASS**。状态 **IMPLEMENTED / SCOPED PASS**。未访问真实图库，未提交、未推送。详见[任务卡](tasks/P4-UI2-SHELL-COLLECTION-NAV-A.md)与[报告](reports/P4-UI2-SHELL-COLLECTION-NAV-A.md)。

## Current task: P4-PHOTO-SMART-STRONG-MATCH（2026-10-21）

COMBINED 智能合集按同一搜索 Session 的向量距离与绑定阈值收录，并保留融合排名顺序；schema 0043 为缓存增加策略身份，旧策略结果在刷新完成前不浏览、不另存。打开合集目录错误已修复：显式 SQL 投影补入 `cache_policy_identity`，缺列旧投影安全进入重建状态；跟进定向 JUnit **6/6**、Ruff、py_compile、diff-check 通过，重启本地应用加载修复。原任务受影响组合 JUnit **256/256**，合成浏览器完成关键流程，Luna H 跟进复核 PASS、无 blocker 或缓存泄露风险。完整 unit/integration 初始 3493 项有 30 失败/52 跳过，复验相关模块后剩余一项工作树既有的 Qwen 页面资源版本断言不一致；不称单次全量通过。状态 **IMPLEMENTED / SCOPED PASS**。未访问真实图库或模型/GPU，未提交、未推送。详见[任务卡](tasks/P4-PHOTO-SMART-STRONG-MATCH.md)与[报告](reports/P4-PHOTO-SMART-STRONG-MATCH.md)。
## Current task: P4-QWEN-1024D-TRIAL（2026-10-21）

新增独立 Qwen 1024D EXIF v2 Provider，共享标准 512D 权重；Registry 拒绝同 ID 本地清单的 revision/hash/dimension/config 偏差，只允许自定义展示名。默认仍为 Qwen 512D；按用户要求将 1024D 高度匹配计数恢复为初始阈值 squared-L2 ≤1.50（归一化向量 cosine ≥0.25），仅计已召回候选，不改变排序/召回。回退定向 JUnit 59/59 通过，Ruff 与 diff-check 通过；该值尚未用真实图库相关性标签单独校准。真实图库建库/切换仍未验证，状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。详见[任务卡](tasks/P4-QWEN-1024D-TRIAL.md)与[报告](reports/P4-QWEN-1024D-TRIAL.md)。

## Current task: P4-WEMM-QUALITY-PILOT（2026-10-20）

A 阶段合成 BF16 GPU smoke 已通过：固定 revision WeMM 在 RTX 4060 Laptop `cuda:0` 全模型驻留；中文与严格 image-only 合成 JPEG 均产生有限2048D输出，并成功派生512D归一化前缀，重复输出一致。R3 首次图像调用峰值约5.49GB allocated / 5.61GB reserved；该合成输入不代表质量或真实图库性能。任务已按用户指示暂停：A 合成 BF16 GPU smoke 已完成；B 真实图片对照未开始，C 未启动。只读 preflight 合成安全测试8/8、Ruff与此前diff-check通过；GPU smoke R3 exit 0。未运行真实图片、Qwen对照、排名或HTML报告，未启动Provider。详见[报告](reports/P4-WEMM-QUALITY-PILOT.md)与[任务卡](tasks/P4-WEMM-QUALITY-PILOT.md)。
## Current task: P4-RELEASE-050 — 0.5.0 个人源码测试版（2026-10-20）

**已发布 [0.5.0 个人源码测试版](https://github.com/szzeng/aisearch/releases/tag/0.5.0)**（GitHub Pre-release），Tag 精确指向 `a669340c89df63d136a827f61f7b6ac9f6bc9556`；版本0.5.0 / Schema42 / API v1。当前 Schema 备份恢复、人工事实、清理保护/重试和关键合集浏览器流程通过，Luna High 完整独审无代码 blocker；修复旧地点包在40–42误拒绝。原始全仓3330通过/76失败/52跳过，增量复测关闭75项失败，剩余范围外30万场景未重跑，不称单次全仓全绿。确认取消的工具限制、容量/最低设备/安装包等仍未认证。未访问真实图库；后续进入个人试用反馈。详见[任务卡](tasks/P4-RELEASE-050.md)与[发布报告](reports/P4-RELEASE-050.md)。
## Current task: P4-PHOTO-OCR-DISPLAY-A（2026-10-20）

共享照片查看弹窗与完整详情已接入同一 OCR 原文区；新增同源只读 API，短 SQL 快照/复核与最多 2 路独立文件读取，Artifact 元数据先拒绝超过 16 MiB，正文最多返回 128 KiB。定向 API/UI JUnit **13/13** 通过；Ruff、py_compile、Node 语法及 diff-check 通过。隔离合成浏览器验证首页查看器与完整详情显示保存的历史 OCR 文本。Luna High 首轮发现的 Artifact 读取上限已修复并经跟进复核关闭。任务卡其余失效元数据矩阵、真实读取期间指针竞态、并发池隔离实测、长文本布局与完整回归闭环尚未全覆盖，状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。未访问真实图库或运行 OCR/GPU，未提交、未推送。详见[任务卡](tasks/P4-PHOTO-OCR-DISPLAY-A.md)与[执行报告](reports/P4-PHOTO-OCR-DISPLAY-A.md)。

## Current task: P4-SEARCH-PLACE-LEXICON-FAST-PATH（2026-10-20）

文本地点查询先在 SQLite 按活动 GeoNames 包预筛主名/别名，再构造命中地点；完整目录和来源身份/回退语义保持一致。四种合成命中形状（含完整 45,217 ID 有效 INDEX）与 814ffa1 基线结果签名一致，Python 返回行数 123,255→6,848–7,048；热 P50 约 83–88ms（五样本本机微基准）。定向 JUnit 86/86、Ruff、py_compile、diff-check 通过；Luna High 跟进无代码 blocker。SQLite 子串查询仍扫描活动包范围，诊断额外开销约 11–18ms；真实 EXIF v2 1+2+20 复测 PENDING，状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。未访问真实图库，未提交、未推送。详见[任务卡](tasks/P4-SEARCH-PLACE-LEXICON-FAST-PATH.md)与[报告](reports/P4-SEARCH-PLACE-LEXICON-FAST-PATH.md)。

## Current task: P4-PHOTO-SMART-COLLECTION-UX-FIX（2026-10-20）

智能合集目录/详情 UI、缩略图、分页、异步身份和搜索关键词命名默认值已实现。最终补修清除标签/排序切换时不匹配的卡片并释放旧请求锁；同视图、同排序、同快照首屏失败保留原卡片及操作，已知新快照加载失败清空旧卡并提供重试。刷新状态 GET 增加 8 秒局部超时/AbortController，超时计入 60 次预算；退出、超限或终态释放观察器及按钮，不将未知状态误报为成功。最终增量定向 JUnit 6/6、Ruff、`node --check src/photo_search/web/app.js`、`git diff --check` 通过；内置隔离浏览器验证 FILTER 结果/排除切换和照片列表更新。Luna High 最终有界复核无 blocker/non-blocker finding。CR2/离线缩略图及真实 TEXT/COMBINED 浏览器刷新流程仍待验，状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。只用合成数据，未访问真实图库；未运行全仓、模型/GPU 或大图库认证；已按用户要求本地提交，不推送。详见[任务卡](tasks/P4-PHOTO-SMART-COLLECTION-UX-FIX.md)与[执行报告](reports/P4-PHOTO-SMART-COLLECTION-UX-FIX.md)。

## Current task: P4-SEARCH-PLACE-CHOICES-PERF-FIX（2026-10-20）

地点关联查找由重复线性扫描改为保留首条记录的 `place_id` 映射；文本查询改为用已存正规化 GeoNames 名称/别名先筛，再构造命中候选，`text=None` 完整目录保持不变。新增 opt-in 地点子阶段计时和对象/正规化计数已接入既有诊断 JSON 与 preparation 明细。合成 3,013 OSM、45,217 GeoNames、274 links 验证完整候选及无命中结果一致；无命中构造 0 个 GeoNames 对象。FIX-1 单样本执行 1,159.912→854.046 ms；FIX-2 单样本端到端没有证明改善，SQL 保持 126 次且未进一步改写。定向 JUnit 80/80、Ruff、py_compile、diff-check 通过；7 项地点 integration 在旧 manifest schema 兼容检查阶段受阻。Luna High 跟进复核无新 blocker。真实图库 1+2+20 及性能显著性仍 PENDING，状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**；未访问真实图库，未提交、未推送。详见[任务卡](tasks/P4-SEARCH-PLACE-CHOICES-PERF-FIX.md)和[执行报告](reports/P4-SEARCH-PLACE-CHOICES-PERF-FIX.md)。

## Current task: P4-SEARCH-PIPELINE-PERF-A（2026-10-20）

搜索请求新增 opt-in 阶段树、Worker/SQLite/地点候选统计和未拆分耗时；地点别名及 OSM 映射查询根据合成 400+5000 候选基线做 400 项分批，查询数 5,404→18，候选构造中位数 529.861→24.265ms。受影响 JUnit 127 passed、1 skipped，Ruff、py_compile、Node 语法、diff-check 通过。合成阶段树烟测通过；真实图库原始阶段 JSON 未取得，无法归因真实 1,396ms 或宣称实机提速，需用户复测 1+2+20；DS-H 独立受影响面审查 PENDING，故状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。未访问真实图库；本地提交不推送。详见[任务卡](tasks/P4-SEARCH-PIPELINE-PERF-A.md)与[报告](reports/P4-SEARCH-PIPELINE-PERF-A.md)。
## Current task: P4-SEARCH-PERF-UX-FIX2（2026-10-20）

性能诊断现通过新增只读身份端点查询活动 Profile 明确绑定的 Generation；诊断开关开启后异步确认，开始测速前再次核对，测试不触发 query encoder/capabilities 模型解析。用户搜索条件与服务端语义状态分离，编码/LanceDB 统计改为读取 `sample.server` 并保留有效样本数；跨轮样本不补数。定向诊断/UI JUnit 21 passed，相关认证断言 1 passed，Ruff、py_compile、Node 语法和 diff-check 通过。Luna H 发现的跨轮摘要/导出混样问题已修复并经跟进复核关闭；真实模型 23 轮与图库图片就绪数据 PENDING。状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。详见[任务卡](tasks/P4-SEARCH-PERF-UX-FIX.md)与[FIX2 报告](reports/P4-SEARCH-PERF-UX-FIX2.md)。

## Current task: P4-SEARCH-STATE-UX-FIX（2026-10-20）

搜索状态与结果操作区已完成：首次成功响应的保存 token、规则身份、模型/生成绑定、高度匹配统计及候选信息独立保留；分页和时间排序不再覆盖确认元数据。按当前模式生成相关度/时间状态栏和分页入口，连续时间页失败保留真实重试 cursor。智能合集独立于照片多选工具栏；每次异步保存 POST 前核验原搜索身份与条件指纹，token TTL、应用 Session 及模型绑定由服务端裁决。P1 阻断续修覆盖快照筛选搜索凭据恢复、智能依赖版本失效及搜索 Session 失效后的时间/相关度游标清理。前端 JUnit **100/100**（`test-results/p4-search-state-p1-fix-final4.xml`），保存 API 合约 **7/7**（`test-results/p4-search-state-p1-api-final2.xml`），Node、Ruff 与 diff-check 通过。Luna High 跟进确认前 4 项 P2 已关闭，并确认新增游标 P2 关闭。真实浏览器检查 PENDING，状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**；未访问真实图库、未做 GPU/大规模测试；按用户后续授权本地提交，不推送。详见[任务卡](tasks/P4-SEARCH-STATE-UX-FIX.md)与[报告](reports/P4-SEARCH-STATE-UX-FIX.md)。

## Previous task: P4-SEARCH-PERF-UX-FIX（2026-10-20）

搜索页新增当前标签页默认关闭的性能诊断入口；诊断请求不再依赖环境变量。实现串行 1+2+20 标准测试、请求 ID 图片回调隔离、活动 Profile/Generation 核对、第一页实际照片数、有限数值百分位和正确耗时命名。标准测试只在本轮 20 个有效 hot 样本时报告完成；跨轮样本不能补数。定向诊断/文字搜索 UI JUnit 13 passed，相关 API 前端选集修正断言后 8 passed；Ruff、py_compile、Node 语法与 diff-check 通过。隔离内置浏览器确认默认关闭、即时显示和无模型时阻止测速。Luna High 复核两项 P2 均已关闭。真实模型 23 轮、重复运行浏览器路径、图片错误矩阵及图库实测 PENDING，状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。初始前端失败是将既有可选参数函数签名写死为无参数的断言，已调整匹配并复跑通过。详见[任务卡](tasks/P4-SEARCH-PERF-UX-FIX.md)与[报告](reports/P4-SEARCH-PERF-UX-FIX.md)。
## Previous task: P4-LIBRARY-RETENTION-C2-FINAL-FIX（2026-10-20）

父目标 `P4-LIBRARY-RETENTION-C2` 按 C2-A 至 C2-F 分阶段执行，整体仍 **IMPLEMENTED / ACCEPTANCE PARTIAL**。C2-A 完成可信失效观察、30 天来源复核与批量异常 hold（受影响 JUnit 119/119、隔离内置浏览器和 Luna High 复核通过）；C2-B 完成 schema 39 持久屏障及 job、outbox、FTS、候选发布拦截（最终受影响 JUnit 241/241、Luna High 复核无 blocker）；C2-C 完成 DELETE_VECTOR 原子生产 helper、真实 Lance 多 space/generation 删除和崩溃重放（受影响 JUnit 56/56、Lance JUnit 2/2、Luna High 复核无 blocker）；C2-D 完成单资产清理资格复查、向量回执屏障、机器派生 SQLite 清理及恢复重试（受影响 JUnit 124 项、0 failed/errors、16 skipped，Luna H 复核无 blocker）。C2-E 已实现 schema 40 身份留存、停机受管缓存和 Artifact/Job 回收 CLI；最终受影响 JUnit 170 项、0 failed/errors、16 skipped，Luna H 跟进关闭未知 job 引用 blocker。媒体 unlink 与数据库记账间的崩溃窗口可能使累计字节保守低估，故 E 为 **IMPLEMENTED / ACCEPTANCE PARTIAL**。C2-F 实现 schema 41 持久清理批次、默认关闭的自动调度、手动确认与进度 UI、逐资产复核和重启续做；其浏览器交互由后续 FINAL-FIX 卡完成。FINAL-FIX 修正耗尽尝试崩溃恢复和 runner 退出竞态，受影响 JUnit 42/42，Ruff、py_compile、Node 语法及 diff-check 通过，Luna H 复核无 blocker；隔离浏览器完成取消、跨批次确认、刷新/离页返回及失败后重试。详见[C2-A 报告](reports/P4-LIBRARY-RETENTION-C2-A.md)、[C2-B 报告](reports/P4-LIBRARY-RETENTION-C2-B.md)、[C2-C 报告](reports/P4-LIBRARY-RETENTION-C2-C.md)、[C2-D 报告](reports/P4-LIBRARY-RETENTION-C2-D.md)、[C2-E 报告](reports/P4-LIBRARY-RETENTION-C2-E.md)、[C2-F 报告](reports/P4-LIBRARY-RETENTION-C2-F.md)、[FINAL-FIX 报告](reports/P4-LIBRARY-RETENTION-C2-FINAL-FIX.md)；当前卡为[C2-FINAL-FIX](tasks/P4-LIBRARY-RETENTION-C2-FINAL-FIX.md)。全量 unit/integration 最新 C2-B 基线 3372 项中 31 failed、52 skipped；未将其标为全量 PASS。

## Previous task: P4-EMBEDDING-OFFLINE-SELECTION-FIX（2026-10-20）

修正离线历史资产阻止语义模型切换的问题：只要求在线可索引照片全覆盖，离线资产保留为独立诊断及风险提示；在线缺向量、PRESENT 文件不可读及原有 generation/outbox/repair/artifact/Lance 门禁仍拒绝。检查与停机 CLI 复核共享选择快照，恢复图片并重扫后仍拒绝不完整候选。API 同时核对 profile 与 provider generation 的 space/processor 绑定，错配时 `switch_eligible=false`，安排返回 `PROFILE_GENERATION_MISMATCH` 且不写 pending 请求。定向 JUnit **30 项（29 passed、0 failed、0 errors、1 skipped）**；Ruff、Python 编译、Node 语法、diff-check 通过。Luna High 跟进复核两项 finding 已关闭、无新增。内置浏览器中显式点击检查/确认安排仍 PENDING，故任务状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。未访问真实图库、未加载模型、未执行真实停机切换或大库测试。详见[任务卡](tasks/P4-EMBEDDING-OFFLINE-SELECTION-FIX.md)与[执行报告](reports/P4-EMBEDDING-OFFLINE-SELECTION-FIX.md)。

## Previous task: P4-EMBEDDING-CHECK-UX-FIX（2026-10-20）

搜索模型「检查」现在在卡片内即时显示 busy/通过/阻塞/失败结果；只使用显式检查响应和匹配的 provider/profile/generation 身份决定切换按钮。任务/身份变化会使结论失效，在途请求保留 busy 锁后丢弃过期响应。受影响 pytest 12 passed、1 skipped（symlink WinError 1314），Node 语法、diff-check 通过。隔离内置浏览器真实验证 `NO_GENERATION` 提示与无切换按钮；Luna High 跟进复核无遗留 finding。未加载模型、未访问真实图库、未验真实索引或重启切换。状态 **PASS（限定 UX 范围）**；已本地提交，未推送。详见[任务卡](tasks/P4-EMBEDDING-CHECK-UX-FIX.md)与[报告](reports/P4-EMBEDDING-CHECK-UX-FIX.md)。

## Previous task: P4-EMBEDDING-DEFAULT-QWEN-A（2026-10-20）

新图库在没有活动 SearchProfile 时默认 EXIF v2 `qwen3-vl-embedding-2b-exif-v2`；既有活动 Profile 继续权威，普通版与 EXIF v2 共用 `models/qwen3_vl_embedding` 权重目录。普通首次建库在分类、入队及 source-built 标记前拒绝孤儿 Lance 表，并在同一阶段确认模型可用；缺权重/CUDA/encoder 时明确失败且无状态写入；补齐资源门禁包装器的单图编码接口。原定向组合 58 passed、Qwen/严格 CUDA 单测 1 passed；EXIF v2 默认选择/wiring 定向测试 4 passed。Luna High 指出的孤儿/模型预检顺序问题均已修复并确认闭合。真实 Qwen/CUDA 建库与真实 PhotoSearchData 均未触及；未做大图库测试。原实现提交 `176d189`，EXIF v2 默认调整现位于 HEAD 的提交 `18631f7`。详见[任务卡](tasks/P4-EMBEDDING-DEFAULT-QWEN-A.md)和[执行报告](reports/P4-EMBEDDING-DEFAULT-QWEN-A.md)。

## Previous task: P4-EMBEDDING-MANAGEMENT-UI-FIX（2026-10-19）

完成搜索模型管理最小安全与性能修复：孤儿 Lance 隔离/恢复统一身份与引用预检；深度覆盖检查改为线程内独立只读连接并合并重复请求；候选资源释放后 query encoder 可重建；能力状态区分 BUSY、缺失与加载失败；高频进度轮询不再聚合 SQLite 统计，并在离页/隐藏时停止。受影响定向 pytest 16 通过、1 项原生 symlink 测试因 WinError 1314 跳过；Ruff、Node、diff-check 通过。隔离内置浏览器确认空图库模型状态与搜索页入口。额外前端检查 100 项中有 2 个基线已有失败，报告列明。Luna High 复核的两项问题已修复并确认。真实 Qwen/CUDA 与 NTFS junction 仍 PENDING；未访问真实 PhotoSearchData。已按用户要求本地提交，不推送。详见[执行报告](reports/P4-EMBEDDING-MANAGEMENT-UI-FIX.md)。

## Previous task: P4-EMBEDDING-MANAGEMENT-UI-A（2026-10-19）

按用户指示实现搜索模型展示、候选分批建库、孤儿表隔离申请及停机切换。定向 pytest 66/66、Ruff、Node、diff-check 通过；Luna High 复核问题已修复。浏览器只验了隔离空库状态展示；模型缺失，建库/检查/切换动作、重启闭环、孤儿故障恢复矩阵和真实 Qwen/CUDA smoke 仍 PENDING。基线 7842b34；保留 api/models.py 用户修改；未触碰真实 PhotoSearchData。用户随后要求简单提交；实现提交 `885fde1e3b832f84e6bea3532ba444677d419a7e`，不推送。状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。详见[任务卡](tasks/P4-EMBEDDING-MANAGEMENT-UI-A.md)和[报告](reports/P4-EMBEDDING-MANAGEMENT-UI-A.md)。

# Development status

## P4-PHOTO-SIMILAR-SEARCH（2026-10-19）

查看器按钮桌面恢复 SVG+文字、窄屏紧凑显示；相似搜索 A→B→Back 现在验证并恢复快照，零候选使用只读会话验证，普通游标越界规则未放宽。原始功能受影响测试 138/138；本次修复定向 JUnit 10/10，Ruff、Node 与 diff-check 通过。内置隔离浏览器通过 1280×900 桌面、390×844 窄屏、相似搜索返回和普通照片返回检查；Luna High 限定复核无 blocker。状态 **PASS（限定合成验收范围）**；修复提交 `def7e3026f4a67507890e5d49388b37de1ada141`。真实模型/图库、bfcache 专项与大库容量不在已验证范围；未访问真实照片库。详见[任务卡](tasks/P4-PHOTO-SIMILAR-SEARCH.md)与[执行报告](reports/P4-PHOTO-SIMILAR-SEARCH.md)。

2026-10-19 模式切换残留续修：文字搜索提交同步清理参考栏/缩略图/文件名和相似 URL，普通结果渲染复用清理逻辑；CSS 显式尊重 `hidden` 并更新缓存版本。定向 JUnit 3/3（含请求挂起及 503 失败行为）、Node 语法、diff-check 通过；隔离内置浏览器确认普通页初始隐藏及相似→文字切换立即移除摘要。仅默认桌面视口，未做真实浏览器端 API 故障注入。实现提交 `762ce4c803475dce126acd0ca537195cbe497c63`；详情见原[执行报告](reports/P4-PHOTO-SIMILAR-SEARCH.md)。

## P4-UI2-SEARCH-TOOLS-PLACEMENT-A — 搜索辅助入口布局优化（2026-10-19）

固定搜索栏右侧提供「以图搜图」，页面标题右上角提供按需「索引状态」对话框，结果区底部的旧面板已移除。图片上传成功前不替换旧结果，上传会话支持续页并受搜索世代保护；覆盖率只在显式读取/刷新时请求。受影响前端 JUnit 103/103，Node 语法与 diff-check 通过。隔离内置浏览器验证窄屏、上传成功/失败及续页、覆盖率读取/刷新、收藏范围拒绝和过期响应保护。后续补上索引状态弹窗点击遮罩关闭（内容区不关闭）；该跟进定向前端测试 99/99 通过，本次未重跑浏览器。状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**：真实模型质量、合集/人物/拍摄时间逐项浏览器范围和实际合集保存未验；不涉及真实图库、全仓或规模测试。详见[任务卡](tasks/P4-UI2-SEARCH-TOOLS-PLACEMENT-A.md)与[执行报告](reports/P4-UI2-SEARCH-TOOLS-PLACEMENT-A.md)。
## Search result card information simplification: P4-SEARCH-RESULT-INFO-SIMPLIFY-A (2026-10-19)

结果卡片移除“语义就绪”、通道名次和独立详情按钮，保留总体排名、缩略图预览与预览详情入口；不改搜索数据映射或请求逻辑。原定向单测 99/99、收藏 UI 单测 4/4；续改后搜索/前端单测 99/99，Node 语法检查通过；按卡未执行浏览器/真实图库/规模性能。状态 PASS（限定范围），报告：[P4-SEARCH-RESULT-INFO-SIMPLIFY-A](reports/P4-SEARCH-RESULT-INFO-SIMPLIFY-A.md)。

## Current joint audit: P4-PHOTO-COLLECTION-A + P4-PHOTO-SMART-COLLECTION-A (2026-10-19)

普通合集受影响测试与浏览器保存/查看/移出闭环通过；智能合集补测模型不可用状态、热缓存免重检索和人工状态隔离。智能/普通合集核心组合 **59 项**，迁移/备份恢复/性能计数组 **52 项**通过；独立 100/1000/5000 候选合成计时未显示有界路径异常。首次并行运行的临时目录错误经项目内目录预建后串行重跑通过。两卡继续保留 **IMPLEMENTED / ACCEPTANCE PARTIAL**：COMBINED 真实模型、刷新中进程退出后的租约自动恢复、不同 smart_id 无界排队及 DS-H 完整独审未验。具体证据与 pending 见两份任务卡和[执行报告](reports/P4-PHOTO-SMART-COLLECTION-A.md)、[普通合集执行报告](reports/P4-PHOTO-COLLECTION-A.md)。只使用隔离合成数据。

## Implementation baseline: P4-PHOTO-SMART-COLLECTION-A — 动态智能照片合集与有界语义结果缓存

2026-10-19 第一轮、地点范围修复及 stale/save-static 恢复续交付已落地。FILTER/place_album 排除、可信 EXIF `capture_desc` Keyset、规则冻结及租约发布 CAS 已覆盖；过期 ranked 缓存现以 SQL 按当前冻结范围/资格/排除复核后标记“上次结果·待更新”浏览，刷新后旧 build 游标失效；save-static 通过普通合集事务另存，FILTER 超 5000 明确拒绝，缓存 stale/truncated/indexing 需要确认。最新受影响 JUnit **56/56** 通过；Ruff、py_compile、Node 语法、diff-check 通过。隔离内置浏览器实测过期→刷新、另存、排除/恢复及应用进程重启状态保持。当前整卡仍 **IMPLEMENTED / ACCEPTANCE PARTIAL**：真实 COMBINED 向量模型和 DS-H 独立全受影响面审查尚未完成。详情见[任务卡](tasks/P4-PHOTO-SMART-COLLECTION-A.md)与[执行报告](reports/P4-PHOTO-SMART-COLLECTION-A.md)。未访问真实图库。

## Earlier status record: P4-PHOTO-COLLECTION-A — 普通照片合集与搜索结果保存

2026-10-19，按用户指令实施并续验。schema 0036、合集 CRUD/成员 API、搜索结果新建/追加保存、照片合集限定搜索与时间轴、导航/详情/viewer 入口及 retention/恢复识别已落地。Luna High 复核修复了排名来源 freshness、combined intent plan、追加 API、地点 scope 最终事务校验、封面物化及准确到期判断；追加事务有持久幂等回执。最终剩余关键验收组 **40/40**（`test-results/P4-PHOTO-COLLECTION-A-remainder-final-r7.xml`）通过，涵盖 FILTER/TEXT/COMBINED、捕获时间范围、source-token 身份/篡改/过期、profile/revision 拒绝、0036 故障回滚/旧版拒绝、备份恢复后成员读回、retention、500/501、创建与追加 5000/5001、追加锁失败同键恢复和封面 EXPLAIN。完整 unit/integration 原始基线 3235 项为 3179 passed、5 failed、51 skipped、0 errors；其中本任务 timeline 资源版本断言已同步更新并通过，另 4 个既有资源版本/digest 失败单独复跑仍在，组合证据不称单次最终全量 PASS。隔离内置浏览器验证导航、空合集创建和详情；搜索结果保存受 `prompt()` 工具限制未完成。UI 刷新/真实进程重启恢复、同 profile 身份下 generation 变化、超大无界稀疏合集容量仍待验；封面 EXPLAIN 仅证明索引查询而无 catalog 全表扫描，不作规模承诺。状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。智能合集前置后端来源/范围/revision/追加接口具备可复用合同；本任务收口，不自动启动下一卡。未访问真实图库。性能续验随后确认 FILTER_ONLY 多页 COUNT 从每次保存 100/99 次降至 1/0；300k 合成 capture 时间轴对 100/1000 成员用成员索引、对 5000/150000 成员用时间索引且首续页无临时全局排序。20 合集/92,200 离线成员封面页实测约 17.71ms，仍为成员线性检查。受影响性能组合 25/25，详见同一执行报告；整卡仍 ACCEPTANCE PARTIAL，不自动启动智能合集。详见[任务卡](tasks/P4-PHOTO-COLLECTION-A.md)与[执行报告](reports/P4-PHOTO-COLLECTION-A.md)。

2026-10-20 搜索选择保存命名跟进：搜索页保存已选照片为新普通合集时，以当前已确认搜索关键字预填名称，空关键字留空，长度最多 80 个 Unicode 字符。Node 定向 JUnit 1/1，Ruff、search.js 语法和 diff-check 通过；内置隔离浏览器搜索合成文件名 `p520` 并确认命名框预填，取消未创建合集。只增加对话框初值，不改搜索/合集后端合同、数据库或选中数据。未重跑全仓、未访问真实图库。详见[普通合集任务卡](tasks/P4-PHOTO-COLLECTION-A.md)与[执行报告](reports/P4-PHOTO-COLLECTION-A.md)。

## Earlier status record: P4-FAVORITES-SEARCH-A — 收藏范围搜索（组合过滤与独立版本保护）

2026-10-19，按用户指定实施收藏范围搜索。服务端以 `asset_favorites` 在 FTS/向量 TopK 前限定，并以独立 favorites revision 保护排名会话、FILTER/地点游标与候选时间浏览；搜索 UI 提供收藏页一次性交接、checkbox/chip 和过期结果清理。受影响组合 160/160 通过；Ruff、py_compile、Node 语法和 diff-check 通过。用户指定 Luna High 子代理首轮 P2 已修复，跟进无新增 finding。内置浏览器覆盖收藏页交接、FILTER_ONLY/文字搜索、viewer 取消收藏后的旧结果失效及预览返回；高级地点筛选折叠区受浏览器交互工具限制未能展开，收藏与人物/地点控件组合闭环仍 PENDING，故状态为 **IMPLEMENTED / ACCEPTANCE PARTIAL**，不标 PASS。SQL 计划仅合成验证，未测 30 万容量/延迟；语义模型未就绪，未访问真实图库。详见[任务卡](tasks/P4-FAVORITES-SEARCH-A.md)与[执行报告](reports/P4-FAVORITES-SEARCH-A.md)。

## Earlier status record: P4-MEDIA-CR2-A — 历史 CR2 人脸/OCR 补建查漏

2026-10-19，按用户要求续做更新后的 [P4-MEDIA-CR2-A](tasks/P4-MEDIA-CR2-A.md)，报告：[执行报告](reports/P4-MEDIA-CR2-A.md)。新增显式 build 限定的一次性旧 `FORMAT_UNSUPPORTED` 人脸/OCR job 恢复、schema 0035 持久 marker、当前 SHA/来源/profile/CR2 头校验、有效发布产物跳过与 OCR active profile 页范围 drain。`DECODE_FAILED` 因缺乏旧故障证据暂保守保留。Luna High 首轮复核指出 payload profile 和 CAS 当前 SHA 两项 P2，均已修复并经跟进复核，无新增 finding；CR2 定向合成测试 2/2 通过。完整 unit/integration 原始运行 3212 项为 3152 passed、9 failed、51 skipped。迁移恢复 fixture 漏列新表，已补后定向复跑 1 passed；其余 8 项含并行 UI/favorites 的失败，原完整运行不记 PASS。Ruff、相关 `py_compile`、本任务涉及文件 diff-check 通过。D4 状态矩阵、内置浏览器、真实模型端到端及独立 DS-H 受影响面审查仍 PENDING；因此不标 `CR2 RECOVERY VERIFIED` / `SCOPED PASS`。未访问真实 `PhotoSearchData`。

2026-10-19 CR2 artifact identity 复核：修复恢复 SQL 将候选 job_id 误作 artifact 逻辑唯一身份的问题。手动/自动 source-detail 可共享同一 `(processor,input SHA,type,revision)` published artifact；当前页批量候选按该逻辑键查找，并由既有复合唯一索引 SEARCH。隔离回归 2/2 通过，真实图库/模型、完整恢复矩阵及独立 DS-H 仍待验；整卡状态仍 IMPLEMENTATION PARTIAL / VALIDATION PENDING，详见[执行报告](reports/P4-MEDIA-CR2-A.md#2026-10-19-artifact-identity-recovery-sql-follow-up)。

2026-10-19 第一阶段继续：修复 face/OCR 目标选择在传入 `asset_ids` 时扫描全库，以及 face job identity 逐资产查询；受影响组合 44 passed、14 skipped（均缺 pinned face/OCR 权重）、0 failed。合成零脸 build 重复执行不增加 executor 调用。独立只读审查指出真实人物 CR2 从显式 build 到实际结果及同一 CR2 第二次零推理仍未验证；本机模型权重缺失，且未获真实 `PhotoSearchData` 授权，缓存/job/profile 实库对照未进行。Ruff、py_compile、diff-check 通过；阶段结果和范围限制见原[任务卡](tasks/P4-MEDIA-CR2-A.md)与[报告](reports/P4-MEDIA-CR2-A.md)。仍为 IMPLEMENTATION PARTIAL / VALIDATION PENDING，不标阶段恢复验证或整卡 PASS。

2026-10-19 第二阶段继续：显式 build 的来源分页按页批量识别 CR2 并补建缺失 `catalog-preview@1`，复用已有 thumbnail/preview 内容寻址缓存；旧 `FORMAT_UNSUPPORTED` 缓存仅对真 CR2 且无产物进行一次重试，失败留下可审计 marker 并跳过后续重复重试。隔离 synthetic CR2 header + 假 decoder 的受影响组合 19/19 通过：首次 build stage 生成两种缓存、第二次零生成/零新增解码，首次 preview GET 无 RAW 解码。未验真实 CR2/LibRaw 解码、完整 build API 链和独立 DS-H；未访问 `PhotoSearchData`。详细报告见[任务卡](tasks/P4-MEDIA-CR2-A.md)及[执行报告](reports/P4-MEDIA-CR2-A.md)。整卡继续 IMPLEMENTATION PARTIAL / VALIDATION PENDING。

2026-10-19 专项性能审查：修复 CR2 thumbnail/preview 缺失时两次完整 RAW decode，当前配对生成冷缓存解码 1 次、暖跑 0 次；缓存输出与既有 renderer 字节相同。历史恢复 SQL 从 profile/state job 扫描改为当前页 subject 索引探测，artifact lookup 走 job_id 索引。隔离 3k asset/15k job 对照中 100×8-ID 查询 230.26ms→4.14ms；synthetic 6000×4000 冷生成 253.62ms→217.03–227.70ms，非容量承诺。受影响组合 52 passed；OCR 权重缺件使重复 drain 测试 skipped。Luna High 首轮发现配对 fallback 的来源越界 P2，已修复并跟进复核关闭。真实 RAW/模型、浏览器和完整恢复面 DS-H 仍待验，整卡仍 IMPLEMENTATION PARTIAL / VALIDATION PENDING。详见[专项执行报告](reports/P4-MEDIA-CR2-A.md#2026-10-19-专项性能审查与最小优化)。

## Earlier status record: P4-FAVORITES-UX-B — 收藏星标、批量收藏与拍摄时间排序

2026-10-19，本任务状态：PASS（受影响面验收），详见[执行报告](reports/P4-FAVORITES-UX-B.md)与[任务卡](tasks/P4-FAVORITES-UX-B.md)。最终受影响组合 JUnit 40/40 通过（0 failures、0 errors、0 skipped）；Ruff、Node 语法、py_compile、diff-check 通过。Luna High 对完整变更面及最新探针独立复核无剩余 finding。隔离内置浏览器实测首页、搜索、收藏排序、viewer 回写、地图、人物照片页和地点相册星标；注入一次性 revision 写故障确认浏览器保留选择，并验证 Escape 优先关闭 viewer、否则退出选择。Node 行为探针确认选择集精确保留 500 项并拒绝第 501 项、DOM 回收后迟到响应不污染缓存、201 个 ID 按 100/100/1 无重无漏分批且全部按钮状态正确。未访问真实图库、未跑全仓/30万性能测试；并行 CR2 保持当前状态。

2026-10-19 收藏拍摄排序专项复核：确认原 `capture_desc` 在 2k/10k/50k 收藏及 100%/10% 密度均出现 `USE TEMP B-TREE FOR ORDER BY`；无 hint 也未改变，50k/500k 第二页约 59.251ms。改为两个现有 EXIF 索引流有界 keyset + merge，并按 asset_id 补未知时间尾部；不新增索引/migration。六种条件第一页/第二页/深页均与 oracle 一致，最近首屏 0.080–0.109ms，50k/500k 第二页拍摄排序 59.251ms → 0.343ms。定向 JUnit 8/8 通过；未访问真实图库或宣称 30 万保证。详细证据见 [B 专项报告](reports/P4-FAVORITES-UX-B.md#2026-10-19-专项复核收藏拍摄时间分页性能)。本轮未提交。

2026-10-19 缩略图收藏图标视觉跟进：未收藏为深色圆底白描边星；已收藏为琥珀圆底实心星并带绿色勾选角标。受影响 UI 单测 4/4、Node 行为探针、JS 语法和 diff-check 通过。内置浏览器复用 fixture 因 schema_version 36 不一致未完成视觉检查，标记 PENDING；启动器更新了隔离 fixture 的 `runtime/session.json`，未访问真实图库。详见 [B 专项报告](reports/P4-FAVORITES-UX-B.md#2026-10-19-缩略图收藏图标视觉跟进)。

## Earlier status record: P4-UI2-VIEWER-PAN-AVATAR-FIX — 查看器平移与人物头像修复

2026-10-19，当前卡：[P4-UI2-VIEWER-PAN-AVATAR-FIX](tasks/P4-UI2-VIEWER-PAN-AVATAR-FIX.md)，报告：[执行报告](reports/P4-UI2-VIEWER-PAN-AVATAR-FIX.md)。状态：IMPLEMENTED / ACCEPTANCE PARTIAL。定向单测最终 28/28 通过；此前完整受影响组合 64/64 通过。最后重跑遇并行工作树新增 migration 0035 与 schema 支持版本 34 不一致，38 个 integration 在 fixture setup 报错；不把该次运行称为产品失败或 PASS。JS 语法、Ruff、diff-check 通过。按用户要求跳过浏览器，V01/V04 实际页面与图像边缘验证仍 PENDING。新增 V08 后发现 pointerdown 立即捕获舞台会重定向浏览器 click/dblclick target；现改为超过 4px 拖动阈值后才捕获，dblclick 仍限定图片目标，并抑制实际拖动形成的双击。原生事件序列模拟定向单测 1/1 通过，JS 语法与 diff-check 通过。按用户要求不跑浏览器，真实 V08 由用户手测，仍 PENDING。前一轮提交为 `2df5fe8`；本轮 V08 修正尚未提交。

上一任务 P4-FAVORITES-CORE-A 的组合证据及原报告保留如下；不改变其既有状态。
## Earlier status record: P4-FAVORITES-CORE-A — 照片收藏核心

2026-10-19，当前卡：[P4-FAVORITES-CORE-A](tasks/P4-FAVORITES-CORE-A.md)，报告：[执行报告](reports/P4-FAVORITES-CORE-A.md)。状态：PASS（组合证据）。已新增 schema 0034、收藏服务/API、共享 viewer 操作及 `/?view=favorites` 收藏网格；收藏状态与 revision 幂等事务更新，游标 revision 失效、retention 保护和备份恢复均有覆盖。完整 unit/integration 执行 3204 项，3151 passed、51 skipped、2 failed；两条人物相册深链 Node harness 用例未改代码单独复跑 2 passed，因此如实标记组合验证，不将原整套运行写作全量 PASS。Ruff、JS 语法、diff-check 通过；内置浏览器隔离合成照片覆盖收藏、详情往返和取消后空态。无截图导出；未访问真实图库，未做收藏规模延迟结论。Luna High 独立复核无阻塞项。

后续任务卡 `P4-FAVORITES-UX-B` 在本记录形成后开始实施；当时的验收进度以其最新报告和上方状态摘要为准。本记录保留 A 完成时的历史状态。

## Previous: 性能设计规范落地

2026-10-18，当前卡为 [PERF-DESIGN-GUIDANCE](tasks/PERF-DESIGN-GUIDANCE.md)，报告见[性能设计规范落地](reports/PERF-DESIGN-GUIDANCE.md)。状态：PASS — 仅文档规范及一致性核对，无产品性能实测。新增[性能规范](performance.md)及[任务模板](tasks/TASK-TEMPLATE.md)，接入 AGENTS、V3.0 §12.5、V3.1 §4.2 与测试指南。个人库默认由执行者补三行：链路与风险、做法与边界、验证与停止；用户直接安排需求，无需手动改任务卡。八项仅按需展开，改查询不自动触发30万，未承诺的容量/发行资格不阻塞局部功能。用户已授权当前目录并修正 AGENTS 旧路径。

验证：9份文档本地链接、28项入口/字段、旧路径、变更范围与diff-check通过，实际exit0；仅文档不运行pytest/浏览器/性能基准。原始命令、JSON和文件身份留在忽略的 `test-results/perf-design-guidance/`。下一产品任务未选；旧卡下次激活时补齐性能段，不自动启动性能专项。用户已授权本次本地提交，不推送、不创建PR。

引用对话最后回答未能读取（仅占位符），本次依据仓库实际优化报告，不声称已逐条核对原建议；补充正文时在同一规范/报告内对照修订。

2026-10-19 补充复核：已修正任务卡生成器旧版 B/D 全量测试规则，接入三行性能模板；高频 SQL 在编码前检查工作量和索引，并补充 `808c4f5` 时间轴、向量及统计/并发经验。仅文档收口，无产品性能新结论。详见同一[报告](reports/PERF-DESIGN-GUIDANCE.md)。

## 产品基线与未关闭边界

当前产品HEAD为 `4690bc8`（PR #7合入），源码仍为已验证的搜索质量与本地产品完善成果；既有实现、组合验证、模型实验、30万局部对照及未验边界详见[搜索质量报告](reports/P4-SEARCH-QUALITY.md)和[原任务卡](tasks/P4-SEARCH-QUALITY.md)。不把历史组合证据称为本轮全仓回归，不追认正式发行或真实图库资格。

[人物整理卡](tasks/P4-PERSON-ORGANIZE-UX-CLEANUP.md)、[合流余项卡](tasks/P4-UPSTREAM-REVIEW-REMAINDER.md)中的既有双页面版本冲突及未单独浏览器检查的合集管理等范围仍PENDING，不因本次规范落地关闭。未访问真实图库，未启动这些任务。

## P4-UI2-MAP-MINOR-FIX-A — 地图相册悬停标记与收藏按钮修复（2026-10-19）

地图悬停 Marker 恢复绝对定位并提高局部层级；卡片操作按钮使用专用样式，避免覆盖共享收藏星标。定向悬停与收藏 UI JUnit 8/8 通过，Node 语法与 diff-check 通过。浏览器视觉与完整点击路线因一次性会话链接流程无法通过当前内置浏览器安全打开，保持 PENDING；状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。详见[任务卡](tasks/P4-UI2-MAP-MINOR-FIX-A.md)与[执行报告](reports/P4-UI2-MAP-MINOR-FIX-A.md)。未访问真实图库。

## P4-PHOTO-SMART-COLLECTION-REFRESH-CLOSEOUT — 刷新可靠性与真实 COMBINED 收口（2026-10-19）

本轮收口范围 PASS：刷新队列为 1 执行 + 2 等待，重复请求去重，队列满可重试；活动 lease 可续租，取得数据根独占锁后能恢复上一进程遗留任务；真实 Chinese-CLIP COMBINED 查询、智能合集创建/刷新/缓存命中和隔离浏览器失败重试均验证。受影响 JUnit 171/171，Ruff、py_compile、Node 语法和 diff-check 通过。模型执行 CUDA / CUDAExecutionProvider，完整身份及候选、缓存、耗时和 FTS LAGGING 限制见[执行报告](reports/P4-PHOTO-SMART-COLLECTION-A.md)。原卡历史整卡 ACCEPTANCE PARTIAL 标记保留，不冒称真实 FTS 追赶、30 万、GTX 1660 或正式 SLA 通过。仅使用独立合成数据与开发机既有模型；未创建后续任务卡。

**智能合集刷新中模型切换补测（2026-10-19）**：修复 `MODEL_REBIND_REQUIRED` 在运行任务期间改写失败状态却遗留旧 owner lease 的边界；按 owner/request 状态 CAS 清 lease，QUEUED 请求保持不变。Chinese-CLIP→模拟 Qwen→恢复、迟到 worker/新 owner、旧版分裂租约、旧缓存与排除保留及立即重试测试 49/49；Luna High 独立复核 PASS。详见同一[执行报告](reports/P4-PHOTO-SMART-COLLECTION-A.md)。

## P4-SEARCH-STRONG-MATCH-EXIF-FIX（2026-10-20）

补充 Chinese-CLIP / Qwen EXIF v2 高度匹配统计身份映射，复用现有阈值，普通版身份、候选、排名、分页及 5000 边界保持原语义。定向 pytest 39 passed；Ruff、Python 编译、Node 语法和 diff-check 通过。测试文件扩展组合中发现的既有前端静态断言与 Node harness 限制见[执行报告](reports/P4-SEARCH-STRONG-MATCH-EXIF-FIX.md)。未加载 EXIF v2 真实模型、未访问真实图库、未做真实浏览器验收；状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。任务卡：[P4-SEARCH-STRONG-MATCH-EXIF-FIX](tasks/P4-SEARCH-STRONG-MATCH-EXIF-FIX.md)。

## P4-QWEN-SEARCH-PERF-DIAG-A（2026-10-20）

只读检查定位到 8000 端口服务绑定 4727 条 assets，catalog 有 1941 条可行动 FTS projection queue（每次搜索追赶最多 800 条）、Qwen EXIF v2 512D READY generation，GPU 单次快照 0% 利用率/4306 MiB 显存；活动 profile、runtime health、搜索各阶段、20 次热搜索和浏览器 Network 均未确认。内置浏览器用当前启动凭据得到 `SESSION_INVALID`；未重启服务、未绕过认证、未发搜索请求。静态调用链显示 UI 默认走 `/api/v1/search/place-aware`，encoder/Worker/adapter 按进程复用，EXIF v2 方向修正只在图片路径。无已确认性能缺陷，暂不建修复任务；状态 **IMPLEMENTED / VALIDATION PENDING**。报告：[P4-QWEN-SEARCH-PERF-DIAG-A](reports/P4-QWEN-SEARCH-PERF-DIAG-A.md)，任务卡：[P4-QWEN-SEARCH-PERF-DIAG-A](tasks/P4-QWEN-SEARCH-PERF-DIAG-A.md)。原始脱敏材料：`test-results/p4-qwen-search-perf-diag-a.json`。本记录不替换上方仍在进行的 C2-F。

2026-10-20 续测复核：再次检查时 8000/8117 均无监听服务，内置浏览器无已认证会话；未启动指向不明数据根的服务，未发搜索请求。实测仍待目标应用按正常方式启动并生成新会话后继续。报告和 JSON 已记录本次阻塞事实；不替换仍进行中的 C2-F。

2026-10-20 最新复核（本地 09:32）：8000 无监听；8117 有服务但只读确认绑定旧空 catalog（指纹 `23BE562F5E`、0 assets），未向其发搜索请求。内置浏览器无标签页/认证会话。目标图库实测仍待正常服务与新会话；详情见同一报告及 JSON `latest_recheck`。 Luna 子代理复核确认静态结论有源码支持，并已澄清初次服务与 FTS 队列快照时间；实机验收继续 PENDING。

2026-10-20 09:47 续测：8000 无监听；8117 仍绑定空 catalog（指纹 `23BE562F5E`、0 assets），不是目标图库。未发搜索请求、未启动服务或访问照片；实机验收继续 PENDING。 Luna High 本轮只读复核无 blocker；确认材料和静态源码判断一致，未补足实机测量。

2026-10-20 诊断能力实现跟进：新增显式启用的多模型搜索性能诊断面板、搜索执行阶段与内部阶段计时与隐私受限 JSON 导出。定向诊断测试 11/11、文字分页检查 2/2；Ruff、Python 编译、Node 语法、diff-check 通过。隔离空合成库浏览器验证面板开关和搜索执行阶段计时，缺少活动模型的样本按绑定不匹配拒绝计入。额外旧回归 5 项失败（4 项地点 fixture manifest 版本不兼容，1 项 UI Node harness 缺既有 `window.addEventListener`），均保留记录。真实图库及四模型运行时、Worker/GPU、足量热样本仍待正常会话验收；当前为 **IMPLEMENTED / ACCEPTANCE PARTIAL**。详见同一[任务卡](tasks/P4-QWEN-SEARCH-PERF-DIAG-A.md)与[报告](reports/P4-QWEN-SEARCH-PERF-DIAG-A.md)。不访问真实照片，不覆盖并行 C2-F 当前记录。


## P4-LIBRARY-RETENTION-C2-FIX（2026-10-20）

一键清理现按点击事务持久化候选身份快照，按 20 张 keyset 批次执行实时复核；旧 schema 41 活动 run 可以从既有批次恢复并重建计数。目标 DELETE_VECTOR 走 IndexCoordinator 定向协议，单资产最多 100 个事件、最多 5 次 drain；手动/自动授权冲突明确拒绝。定向 pytest 51/51、Ruff、py_compile、Node 语法与 diff-check 通过；Luna H 两轮复核关闭了候选静默漏检 blocker。内置浏览器确认失效照片面板及合成统计可见，但原生确认框无法由当前浏览器控制完成，确认后的 T10 跨批/刷新/返回仍 PENDING，状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。报告：[P4-LIBRARY-RETENTION-C2-FIX](reports/P4-LIBRARY-RETENTION-C2-FIX.md)，任务卡：[P4-LIBRARY-RETENTION-C2-FIX](tasks/P4-LIBRARY-RETENTION-C2-FIX.md)。未访问真实照片库、未做全仓/30万/GPU 验收。

## P4-LIBRARY-RETENTION-C2-RETRY-FIX（2026-10-20）

共享未结算谓词收口 PARTIAL 创建互斥、启动恢复、worker 与进度显示；终结 run 保留历史统计并允许新点击创建新 run。ACTIVE barrier 重试重新校验当前 MANUAL/AUTOMATIC 授权、来源、扫描、副本和人工保护；人工保护变化会按既有协议撤销 barrier、清理旧 DELETE_VECTOR 并排入 UPSERT 修复，来源/证据阻断则保留待复核 barrier。受影响 retention + storage UI JUnit **40/40** 通过（`test-results/P4-LIBRARY-RETENTION-C2-RETRY-FIX-final-r4.xml`），Ruff、Python 编译、Node 语法、查询计划与 diff-check 通过。Luna H 独立复核确认人工保护 blocker 已关闭。隔离浏览器使用新会话确认 retention 页面/API 可用，但原生确认交互触发 CUA 焦点控制超时；catalog 复核为 65 assets、0 runs、0 ACTIVE barriers，确认未执行清理。T10 操作仍 PENDING，状态 **IMPLEMENTED / ACCEPTANCE PARTIAL**。未访问真实图库，未提交。报告：[P4-LIBRARY-RETENTION-C2-RETRY-FIX](reports/P4-LIBRARY-RETENTION-C2-RETRY-FIX.md)，任务卡：[P4-LIBRARY-RETENTION-C2-RETRY-FIX](tasks/P4-LIBRARY-RETENTION-C2-RETRY-FIX.md)。
## P4-PHOTO-MEMORIES-SPEED-FIX（2026-10-23）

回忆发现改为单低优先级 worker 自主推进最多10年；状态轮询只读进度。进程内缓存按日期/相关修订/算法版本有效，修复旧待办身份阻塞、LRU窗口结果和重进/409核验。定向回忆 unit/API **25/25**，Ruff、Python 编译、Node 语法、`git diff --check` 通过；Luna High 最终只读复核无代码 blocker。30万合成目录的模拟轮询对照：首卡状态约 900→251ms，窗口状态约 9.15s→251ms，请求数11→2；不是实际 HTTP/DOM/封面时延。隔离内置浏览器主要流程通过；点击到 API/首卡/封面定量、SQL逐条计时、前台并发响应及真实 DEFERRED 仍未量化，故 **IMPLEMENTED / ACCEPTANCE PARTIAL**。未访问真实图库，未提交/推送。详见[任务卡](tasks/P4-PHOTO-MEMORIES-SPEED-FIX.md)与[报告](reports/P4-PHOTO-MEMORIES-SPEED-FIX.md)。
