# P4-LIVE-PHOTO-SUPPORT-A 执行报告

状态：**Terra High 独立复核完成 / 其他验收待完成**（2026-12-04）。原 HEAD `32cb96adeb568fc7fec714da9620e1e8b2461a18` 包含所需视频基线；保留原视频任务的未提交记录。未访问用户真实图库或改动原文件。

## 实现

- Schema 47 新增以静态位置为主键的派生识别记录，照片版本、来源状态、解析器版本与动态片段范围共同约束播放；旧 migration 未改。地点包兼容审查上限同步到 47。
- Google JPEG 新版 XMP、旧版 MicroVideo 分支和 HEIC MPVD；限制 XMP/容器元数据规模、拒绝实体，使用受限 FFprobe 对片段校验视频轨道。Apple 读取照片 MakerNote 和同目录同名 MOV 的 QuickTime 标识，完全相同方配对；MOV 不注册为普通视频资产。刷新按位置分页、每来源独立预算、持久轮转并支持取消后重试；本轮新增或移动的资产按每批 500 个 ID 优先处理。源码 47 增加来源和位置索引，查询计划以 source_id/location_id 查找且无临时排序。Google 官方 HEIC 样本使用 16 字节扩展 MPVD，按实际 box 长度校验，同时支持 8 字节标准头。
- 播放仅接受 asset/location 身份，复用来源路径安全规则；嵌入视频 Range 使用片段自身长度，HEAD/206/416、ETag 和 no-store。每次请求重新做内容身份 SHA-256，防止同大小、同修改时间的替换，Apple 同时核验照片和 MOV；读取工作最多两个并发。代价是每个 Range/HEAD 都要完整读取相关文件，隔离 ASGI 热文件定向测量：真实 Pixel 8a 约 6.06 MB、64 KiB Range 20 次，7.93–20.14 ms、中位数 8.69 ms；合成 128 MiB 热文件 5 次，106.59–122.18 ms、中位数 109.13 ms（不含浏览器、视频解码与冷盘）。每次请求完整校验的工作随文件大小增加，连续拖动和真实磁盘时延尚未测量，不承诺交互时延。现有受控 FFmpeg 规则排除网络路径，网络来源动态片段识别未验证。
- 共享查看器默认静态、主动播放、结束/失败回退及切图/关闭释放；首页、搜索、时间轴、地点、收藏等复用卡片和地图入口批量检查 Live 标识（100 项/批），文件检查在线程执行。

## 已验证

- 新库、旧库升级及 47 故障回滚：`test-results/live-photo-schema-r3.xml` 41/41，含迁移最小三项；其中旧库升级另使用修改前生成的隔离 Schema 46 数据库，保留收藏记录。
- 定向功能与回归：`live-photo-final-target-r1.xml` 44/44；后续身份/离线/取消恢复、跨来源公平性、HEIC 插件及批量标识修改各自复跑，最新 `live-photo-recovery-r1.xml` 19/19、`live-photo-heic-real-runtime-r1.xml` 12/12、`live-photo-badges-r1.xml` 6/6；组合有重叠，不相加。界面资源版本更新覆盖 `live-photo-ui-r2.xml` 36/36。初次运行 `live-photo-affected-r1.xml` 有一项旧资源版本断言失败，更新受影响预期后在上述界面组合复跑通过。
- 公开 [osxphotos iPhone Live Photo HEIC/MOV](https://github.com/RhetTbull/osxphotos/tree/main/tests/Test-Live-15.7.2.photoslibrary/originals/C) 样本的标识一致，合并到相同测试文件名后由应用配对；[Google 官方 libmotionphoto 测试 JPEG](https://github.com/google/libmotionphoto/tree/main/lib/core/motion_photo/testdata) 解析与受限 FFprobe 通过。Google 官方额外 HEIC 测试样本也通过 MPVD 和 FFprobe 检查；Windows FFmpeg 分别对 iPhone MOV 与 Google JPEG 视频段解出视频及音频帧（均 exit 0）。Google 官方参考文件的真实设备来源未核实。另从 [Immich 公开测试库](https://github.com/immich-app/test-assets/blob/main/formats/motionphoto/pixel-8a.jpg) 获取 Pixel 8a 实拍 JPEG，EXIF 的 Make/Model 为 Google/Pixel 8a：此前因视频项携带零 Padding 被拒绝，修复后识别、刷新配对及 Windows FFmpeg 视频帧解码通过。该样本没有音轨，尝试按音轨解码退出 -22；上述带 AAC 音轨的 Google 官方参考文件音频解码通过。该 Pixel 的 HEVC 在目标浏览器中的播放未观察。
- 内置浏览器曾通过一次性会话进入隔离合成库，首页时间轴 Live 标识、Google 和 Apple 合成片段播放、切换普通照片、结束恢复静态照片及窄窗口已观察。Apple 合成 MOV 起初被 `canPlayType(video/quicktime)` 预判拒绝，去除预判并让播放器实际尝试后复测可播放。此后本会话浏览器访问不可用，公开样本的浏览器播放未观察；不把命令行解码等同浏览器验收。
- 受影响组合 `live-photo-final-affected-r1.xml` 323/323；其后新照片优先识别及刷新/暂停增量 `live-photo-priority-r1.xml` 99/99，Pixel 零 Padding 修复及格式/配对增量 `live-photo-pixel-r1.xml` 28/28。这是组合证据，各组有重叠。全仓 Ruff 发现 `tests/unit/test_person_group_batch_confirm_ui.py` 的既有未使用 `re` 导入（HEAD 已存在），本任务修改的 Python 文件 Ruff、Node 语法及 `git diff --check` 通过。未新增规模性能结论。

## 未完成

全量 unit/integration 因 Schema 迁移变更触发：`live-photo-full-r1.xml` 4244 项，4139 passed、53 failed、52 skipped，实际 exit 1。期间发现新配对表未登记到 retention 的已知派生表而误拦截清理；修复后清理、迁移、恢复、备份及相关调用者组合 `live-photo-retention-r1.xml` 160 passed / 1 failed，剩余版本号断言修正后 `live-photo-migration-final-r1.xml` 40/40，最终受影响组合 323/323。全量失败节点中 31 项经增量复跑通过；余下 22 项再次复跑（`live-photo-open-nodes-r1.xml`）1 passed / 21 failed。相同 22 节点在当前 HEAD `32cb96a` 的独立隔离工作树运行（`live-photo-head-baseline-nodes.xml`），结果同为 1 passed / 21 failed；其中 OCR 构建状态夹具缺索引也单独在 HEAD 复现。它们保持未闭合，不能称为全量通过。全量运行后还修改了未提交的 47 索引和刷新优先队列，因此这些是组合证据，不称当前代码单次完整回归 PASS。

用户任务卡要求的公开样本真实浏览器播放、进度拖动、普通视频与多入口的完整真实交互和性能体验仍待完成。必需项未闭合，不标 `SCOPED PASS / LIVE PHOTO PLAYBACK`。原始 JUnit、下载样本和运行日志保留于忽略目录 `test-results/`、`.tmp/`。

2026-12-04 补验：`live-photo-range-perf.xml` 与 `live-photo-large-range-perf.xml` 均 1/1，范围、样本及测量口径如上；原始测量 JSON 在 `test-results/`。当前会话再次检查时内置浏览器不可用，不能补做公开样本浏览器播放和拖动。未使用仅依赖大小/mtime 的缓存替代内容校验。

## Terra High 独立受影响面复核

按用户指定由独立 Terra High 简洁复核，覆盖格式识别、配对状态、受控路径、Range、刷新恢复、retention 与共享查看器。首轮发现三项：Apple MOV 同大小/mtime 替换后缓存无法恢复、Google 临时 probe 失败被 Apple 负缓存吞掉、多个位置时卡片标识与查看器选择不一致。已分别加入 Apple 候选内容身份、独立 Google 探测完成状态，以及按实际可读位置选择标识；定向 JUnit `live-photo-terra-fix-r2.xml` 31/31，受影响组合 `live-photo-terra-affected-r1.xml` 304/304，Ruff 和 diff-check 通过。修改前生成的隔离 Schema 46 旧库升级到最终 Schema 47 后收藏保留、外键检查无异常；迁移新库/旧库/失败回滚包含在受影响组合。Terra High 复看三项修复及新增测试，未发现新的确定性问题；复核者未独立执行测试或浏览器验收。

性能边界：已有 Apple 标识且存在同名 MOV 候选时，轮转检查会重新计算候选 MOV 的完整 SHA-256，以发现内容变化而不反复调用 FFprobe；这增加了随候选文件大小增长的磁盘读取，未量化真实大文件和后台竞争。普通无 Apple 标识文件不进行此候选内容读取。复核不替代上述待完成的真实浏览器、拖动或体验验证，也不改变 21 项基线失败状态；不标整卡 PASS。

## 2026-12-05 vivo 样本兼容修复

用户提供的 vivo X300 Pro 照片带 Google Motion Photo 1.0 XMP，标记 Padding=0，但编码 JPEG 的 EOI 与视频段之间存在 273 字节附加数据。此前解析器要求 EOI 紧邻声明边界，因此保存 ABSENT。现只在 JPEG 1.0、声明 Padding=0 且常规边界检查不通过时，按 JPEG 标记及熵数据转义、重启标记、多扫描段寻找真实 EOI，允许其后最多 4096 字节不解析的额外数据；兼容路径最多顺序读取 64 MiB 主图、每次 64 KiB，不解析品牌私有字段。明确声明的非零 Padding、V1、HEIC 原规则不变；视频范围仍以 XMP 定位并由 BMFF/FFprobe 验证。兼容是一项针对错误声明的有界容忍，不声称这些额外数据满足标准 Padding。

解析器版本 1→2，使之前已识别或负缓存记录在后续刷新时重新检查；已有 pair 在完成重检前不提供播放。大型来源的例行刷新使用原有游标与每来源额度，未发生扫描变更的旧记录可能需要多次刷新或建库轮转，不保证一次全库完成。

验证：`live-photo-vivo-affected-r1.xml` 151/151，覆盖正常/异常 Padding、伪 EOI、转义与多扫描、超限、视频容器拒绝、旧版负缓存重新识别、逻辑 Range、普通视频和刷新/暂停；`live-photo-vivo-real-r1.xml` 1/1，复制用户单独指定的文件到隔离测试库，实际 FFprobe 通过，旧版 ABSENT 在重新识别后为 READY，Range 0–31 以视频片段长度返回，原文件大小与修改时间未变。Ruff 和 diff-check 通过。此前完整回归的 21 项基线失败及真实浏览器播放限制不变。用户明确表示自行测试界面，并要求不再独立复核；本次未运行浏览器、未做独立复核或完整回归。请在加载本次源码后刷新含该文件的来源，再在静态照片上尝试 Live 播放；HEVC 在用户浏览器中的实际播放仍需用户验证。
