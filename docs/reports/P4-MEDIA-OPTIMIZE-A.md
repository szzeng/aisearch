# P4-MEDIA-OPTIMIZE-A 执行报告

## 当前状态（2026-12-09）

IMPLEMENTATION PARTIAL / VALIDATION PENDING。照片头像复用已存在的 1600px 预览；缺失时从受控原图在内存生成同规格工作图，按原坐标映射裁剪，仅保存最终头像。解码限并发并在后台线程执行，检查原图观察值和受控位置。CR2/ARW 显式建库仅生成 320px 缩略图，原有旧格式失败的缩略图重试和来源约束保留。

详情预览接口仍会生成永久预览；原图优先、3200px 临时转换、状态提示、清理提示及视频 1280px/v2 尚未实施。两阶段均未通过验收，不能宣称存储精简整体完成。

## 验证

定向组合：`python -m pytest -q tests/integration/test_api_files.py tests/integration/test_p3_face_thumbnail.py tests/unit/test_p3_persons_read.py tests/unit/test_p4_cr2_media.py tests/unit/test_media_decode.py tests/unit/test_media_cache.py tests/integration/test_p4_02y_library_refresh.py --junitxml=test-results/P4-MEDIA-OPTIMIZE-A-partial.xml --basetemp=.pytest-tmp/P4-MEDIA-OPTIMIZE-A-partial`：162 passed，0 skipped。首次旧 CR2/ARW 预生成预览预期导致 5 项失败，保留 `test-results/P4-MEDIA-OPTIMIZE-A-raw-initial.xml`；根据新行为调整断言并复跑 28/28，再运行上述组合。相关文件 Ruff 与 `git diff --check` 通过。

用户自行浏览器验收；真实媒体、真实模型、性能体验和独立 DS-H 全受影响面复核均待完成。未访问真实图库。

## RAW 策略修订（2026-12-09）

按用户修订恢复 CR2/ARW 成对生成：单次 RAW 解码输出 320px 缩略图和 `catalog-preview@2` 3200px 预览，缩小但不放大；已存在的 `catalog-preview@1` 1600px 继续复用。详情接口和头像支持新版预览，头像仍使用识别文档的坐标帧。清理预估与删除均默认保护 RAW 预览；旧版按 catalog 内容身份和 CR2/ARW 路径判定，身份查询不可用时保守保留，新版保护不依赖原图在线。清理提示说明 RAW 保留和离线预览风险。以上替代本报告此前“建库不生成 RAW 预览”的状态。

定向 JUnit `test-results/P4-MEDIA-OPTIMIZE-A-raw-policy-r3.xml`：54 passed；相关媒体、建库与进度组合 `test-results/P4-MEDIA-OPTIMIZE-A-raw-policy-related.xml`：145 passed，运行于最后一项非 RAW 伪装文件拒绝修订之前；该边界及其直接消费者包含在 54 项复跑内。存储维护与 UI 定向 `test-results/P4-MEDIA-OPTIMIZE-A-raw-storage-ui.xml`：22 passed，6 条已有依赖弃用警告。初轮 6 项失败源于旧尺寸/缓存预期及缺失 catalog 测试夹具，后续一项失败源于伪装 RAW 的旧预期，均保留 XML 并修正复跑。Ruff 通过。测试为隔离合成样本，不代表真实 RAW 解码或画质通过；未重建或访问真实图库，浏览器由用户自行验证，独立 DS-H 待验。

任务整体仍 IMPLEMENTATION PARTIAL：普通照片原图优先及临时转换、视频高清识别和迁移仍未实施。

日常同步补充：同一已限定来源的 RAW 新资产现也采用单次解码生成两种规格；旧 FORMAT_UNSUPPORTED 自动重试仍仅在显式建库启用。最终 RAW/头像/清理/日常建库受影响组合 `test-results/P4-MEDIA-OPTIMIZE-A-raw-policy-r4.xml` 122 passed、0 skipped，替代此前 54 项定向结果；存储 UI 22/22 为独立组合。Ruff 与 diff-check 通过。

## 照片详情继续实施（2026-12-10）

照片详情接口根据原文件头部真实尺寸与格式返回原图，超过 3200 万像素或最长边 8000px、特殊格式或请求转换时，在有界后台线程内临时解码最长边 3200px；保留 Pillow / RAW 既有安全限制和 JPEG draft。RAW 新旧预览优先复用；原图不可用或转换失败时使用旧预览或缩略图。公共查看器显示原图/缩放图/缓存/缩略图，失败时请求转换，翻图取消请求并释放 Blob；独立详情展示状态并在原图显示失败后尝试转换。图像处理后复核受控来源和文件观察值，不将普通转换结果持久化。

定向 `test-results/P4-MEDIA-OPTIMIZE-A-display-r6.xml`：58 passed、0 skipped，涵盖 1200 万/2400 万像素原图、两种超限条件、强制转换、旋转、离线预览及缩略图回退、头像、RAW、资源生命周期及共享查看器合成探针。最初测试因旧预览语义和夹具不含浏览器 API 失败；修正受影响断言与夹具并复跑。两项旧 UI 静态期望与仓库现有资源版本及地图排序不一致，按现有行为更新，原 XML 保留。r5 因测试文件路径错误未执行，原 XML 保留。Ruff、Node 语法和 diff-check 通过。未进行真实浏览器、实际连续翻图内存、真实 HEIC/RAW 及真实媒体验收；用户自行浏览器检查。视频高清帧、v2 身份、人工映射/恢复与独立 DS-H 仍未完成，整卡及阶段验收保持 PENDING。

## 视频工作帧准备（2026-12-10）

扩展既有 FFmpeg 封面提取函数，允许仅使用已记录封面时间及同一视频流提取最长边 1280px 的临时工作帧；保留原默认 320px、方向处理、取消、超时和输出限额。该函数尚未接入人物识别或头像，不会触发旧视频重处理。定向 `test-results/P4-MEDIA-OPTIMIZE-A-video-frame-initial.xml` 46 passed；内置 FFmpeg 以隔离合成 1920×1080 H.264 样本在 2 秒分别输出 320×180 封面和 1280×720 工作帧，目录仅有测试视频，没有派生整帧文件。首次尝试使用的 libx264 编码器缺失，改用自带 libopenh264 后成功；不代表真实视频或人脸识别效果。Ruff 和 diff-check 通过。

核对发现旧人工映射仅跨 spec 代际生成候选，且现有坐标归一化限定照片 detail 代际；人物相册与头像也依赖原 spec/封面。因此不能单独切换 v2 任务身份：还须同步处理坐标归一化、人工归属/排除、相册去重、发布事务、任务与头像缓存身份、零脸和故障恢复，并执行完整受影响面定向测试及独立 DS-H。所有这些仍未实施；视频阶段仍 PENDING。

## 视频 v2 准备续作（2026-12-10）

新增受控视频工作帧读取：按资产/内容/封面时间核验，限定登记且允许的本地来源，复用探测的视频流，解码后复核来源和封面事实。新增 HD 人脸文档/任务/产物预留身份、基于同一次帧解码的多头像生成，以及旧/新帧尺寸归一化；内容版本或帧时间不一致、尺寸缺失时拒绝映射并保持未验证新脸的自动归组 hold。现有照片/视频 v1 路径不切换，函数尚未接入调度。

定向 `test-results/P4-MEDIA-OPTIMIZE-A-video-prepare-r6.xml`：42 passed、0 skipped；覆盖来源约束、解码中封面变化、单帧多人头像、不同版本产物身份、坐标缩放/拒绝与缺证据 hold。全部为合成输入，真实模型、真实样本与浏览器未验。Ruff、diff-check 通过。

当前仍未完成：v2 调度、提交/回滚、完成状态与失败重试、零脸、人物索引跨代候选和人工归属继承、相册可见性及头像丢失重建；须作为整体接通并验证后才能启用。特别是现有 ADR-0010 明确禁止自动确认映射，用户要求可靠映射继承需在不冒充人工确认的前提下设计可追溯的安全继承及处理冲突，不能直接变更既有人工决策记录。

## 用户修订（2026-12-10）

用户明确旧视频识别成果数量少，可不保留；视频正常建库/补齐时重新识别即可。本卡取消自动继承旧视频人工归属及旧新人脸映射要求；照片的人工整理成果不受此修订影响。v2 成功归组前保留旧视频显示，成功后隐藏旧视频结果而不主动删除记录。此前自动继承试验已撤回，不更改 ADR-0010 的人工确认规则。

## 视频 v2 接入与验证（2026-12-10）

按用户允许放弃旧视频识别成果的修订，正常建库/日常补齐使用单帧 1280px 视频任务 v2；320px 封面不变。复用受控本地来源、FFmpeg 时间/方向、模型和向量空间，帧仅在内存使用，同一帧生成头像。任务/文档/头像身份独立；旧视频结果在新结果完成归组之前保留，完成后从正常人物视图隐藏，不主动删除原记录。普通照片及人工整理不重识别。失败和离线可重试，成功零脸不重复；取消/暂停、旧封面更改、头像缓存重建均有合成验证。旧视频人工归属不承诺继承。

验证：照片组合 `test-results/P4-MEDIA-OPTIMIZE-A-photo-final.xml` 87/87；视频/人物/刷新组合 `test-results/P4-MEDIA-OPTIMIZE-A-video-final.xml` 174/174；随后的 RAW 预览状态投影和头像重建补测 `test-results/P4-MEDIA-OPTIMIZE-A-final-incremental-r1.xml` 4/4，存在重叠，属组合证据。`test-results/P4-MEDIA-OPTIMIZE-A-raw-summary-r1.xml` 1/1 检查 RAW 预览状态。历史测试失败及修正记录见同目录 XML，未称单次全量通过。Ruff、Node 语法和 diff-check 通过。

隔离 FFmpeg H.264 合成样本的 2 秒帧：普通方向封面 320×180、工作帧 1280×720；带 90° 显示矩阵的样本工作帧 720×1280。最初 `rotate` 元数据写入未产生旋转矩阵，断言失败；经 ffprobe 确认输入未旋转，使用明确的 display_rotation 创建并验证矩阵后通过。没有真实视频人物、模型准确率、实际前后台争用或真实 RAW/HEIC 证据；不作识别质量或延迟提升结论。没有访问真实图库或全库重建。

状态 IMPLEMENTED / VALIDATION PENDING：浏览器由用户自验（普通原图/超限与离线回退、RAW 与 Live Photo、连续翻图和人物/视频），少量真实素材效果对比及内存仍未验，独立 DS-H 全受影响面复核未完成。任务两阶段都不标 PASS。

## Terra High 独立复核与修复（2026-12-10）

用户接受 Terra High 替代本任务 DS-H。独立只读完整受影响面复核指出：未知来源旧 RAW 预览可能被清理；HD 视频更换封面时旧结果在归组前可能丢失或归组后重复；复看又发现旧 v1 头像在封面变化或缺失时可能无法复用。现已修复：无法确定来源的旧预览保守保留；旧 HD 人脸行保留至新帧归组完成、仅当前帧参与归组且完成后旧帧隐藏；已缓存视频头像按已验证文档帧复用，帧不一致且无缓存时拒绝错误裁剪。用户已允许旧视频识别成果在成功重识别后替换，旧照片人工成果不受影响。

Terra High 复看确认三项关闭、无新增确定问题；复核者只读核查，未自行跑测试。执行者定向修复 6/6、索引节点 1/1；受影响视频/人物组合 `test-results/P4-MEDIA-OPTIMIZE-A-review-video-r2.xml` 112/112，清理组合 `test-results/P4-MEDIA-OPTIMIZE-A-review-storage-r1.xml` 30/30，静态检查和 diff-check 通过。视频组合初跑 1 项因旧索引测试夹具缺少现在必需的视频元数据/产物身份失败，改为真实 v2 文档和持久化路径后重跑通过；零脸中断探针首次夹具没有真正中断归组，注入中断后重跑通过，原 XML 保留。以上与既有照片 87/87、视频 174/174 是基线加增量组合证据，存在重叠，不称单次全量通过。

当前仍为 IMPLEMENTED / VALIDATION PENDING：真实媒体/模型效果、连续翻图内存、实际前后台争用和用户自行浏览器验收未完成；独立复核不能替代这些验收。未访问真实图库。

## Windows 默认播放器打开 MP4 修复（2026-12-10）

本地打开操作原仅允许图片扩展名，导致注册的 MP4 被拒绝；现复用受支持视频类型判断，同时保留受控位置、文件状态、认证和本机限制。未更改浏览器播放能力或系统文件关联。

定向命令：`.venv\Scripts\python.exe -m pytest -q tests/integration/test_p4_photo_local_open.py tests/integration/test_p4_video_media.py --junitxml=test-results/P4-MEDIA-OPTIMIZE-A-video-open.xml --basetemp=.pytest-tmp/P4-MEDIA-OPTIMIZE-A-video-open`；JUnit 27/27，Ruff 通过。合成测试模拟系统打开，并覆盖 MP4 扩展名大小写及既有安全边界；Terra High 定向只读复核无确定问题，复核者未重跑测试。实际 Windows 播放器及用户界面待用户验证。

用户于 2026-12-10 反馈浏览器测试 OK；具体覆盖范围未逐项说明，不据此推定真实素材、模型效果、内存或争用测试通过。
