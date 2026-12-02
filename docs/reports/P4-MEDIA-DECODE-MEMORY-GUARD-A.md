# P4-MEDIA-DECODE-MEMORY-GUARD-A 执行报告

IMPLEMENTATION PARTIAL / VALIDATION PENDING，基线 `4666720`。普通媒体生成、人脸与 OCR 在成功及失败时关闭解码图像；渲染关闭格式转换临时对象；RAW RGB 输出不再复制一次且转换受 LibRaw 锁保护。合成成功、源变化、引擎及推理异常均检查关闭。`pytest -q tests/unit/test_decode_resource_lifecycle.py tests/unit/test_media_decode.py tests/unit/test_p4_cr2_media.py tests/unit/test_p4_arw_media.py --junitxml=test-results/decode-guard-r3.xml --basetemp=.pytest-tmp/decode-guard-r3`：51 passed，退出 0。另一次更宽组合 92 passed、27 skipped（`decode-guard-r2.xml`，缺模型相关条件），不能计为全部通过；该次运行早于最后渲染修订。

ARW 结构识别当前仍执行 unpack：既有资格、GPS 和时间路径依赖它拒绝损坏或不受支持的 RAW，直接换结构探针会改变状态；解码预算、降采样质量和整个完整图像生命周期的并发上限仍未解决。用户要求连续实施后集中验收；完整受影响测试、图像质量及坐标、错误和独立审查均未完成，不能 PASS。未访问真实图库或修改依赖。

后续对方向转换后加载失败补充关闭，并在当前合并工作区运行解码、人脸及 SQL 局部组合 77/77（`test-results/memory-plan-current-r1.xml`）；这不是完整验收。

2026-12-02 进程内 RAW 处理槽：媒体单图/配对、人脸、OCR 和语义路径的 RAW 解码到图像关闭由一个进程内槽串行；JPEG 等非 RAW 不占槽。人脸等待持续检查取消与截止时间，OCR/媒体等待检查取消，语义临时转换当前无取消参数；配对格式恢复标记在取得槽后才消耗。`decode-guard-slot-r3.xml` 解码、RAW 和媒体集成 72/72；`decode-guard-slot-r4.xml` 生命周期、并发、等待取消及未消耗重试 11/11，均退出 0。`decode-guard-slot-r2.xml` 更宽组合 101 passed、27 skipped，跳过不计通过且早于配对顺序调整。

限制：槽为进程内且仅覆盖上述业务入口，低层直接 decode 及多个进程可并发，不能宣称全局单张 RAW 或全生命周期峰值已完全解决；仍需对锁顺序/共享连接、异常及取消恢复做独立审查和多进程 RSS 测量。ARW 识别仍完整 unpack，输出降采样与真实 RAW 质量未变更且未验证。

一次性合成诊断以两个线程、各 3000×3000 RGB 假 RAW，独立进程各跑一次；无业务槽时最多同时持有两张、进程峰值工作集约 130.0 MiB，使用槽时最多一张、峰值约 95.8 MiB。无错误，原始值在 `test-results/raw-slot-memory-{unguarded,guarded}.json`，探针 `.tmp/raw-slot-memory-probe.py`；假 decoder、不含真实模型或多进程，不能推断真实图库峰值或稳定加速。

补充：ARW 的完整 unpack 识别探针也使用同一进程内槽，避免它与正在使用的 RAW 图像重叠；探针仍不支持取消且仍执行完整 unpack。合成并发测试确认探针等待活动 RAW 槽；最新解码/RAW/媒体组合 74/74（`decode-guard-slot-r5.xml`），退出 0。跨进程约束及锁顺序仍需审查。

2026-12-02 补充：ARW 原图尺寸探测将格式校验和方向尺寸读取合并到同一个 LibRaw 打开会话，避免原来每次探测重复打开文件；仍执行一次 unpack 以拒绝损坏文件，并在该会话读取方向。两个尺寸消费者复用该路径。合成测试核对每次仅一次 open/unpack/close、损坏拒绝和各旋转值；解码、CR2/ARW、资源生命周期与人脸图像坐标组合 66/66（`test-results/arw-dimensions-r2.xml`），退出 0；Ruff 通过。跨时间/GPS/语义阶段重复 unpack 仍未消除，真实 RAW 与独立审查仍待完成；该变化不构成全部 ARW 优化完成。

2026-12-02 补充等待取消：新增真实线程竞争的合成人脸/OCR 测试，RAW 槽被占用时取消任务，确认不开始解码、退出后槽可再次取得。与 CR2/ARW、媒体集成组合 `test-results/raw-cancellation-r2.xml` 52/52，退出 0；Ruff 通过。首次命令误写测试文件路径，退出 1、未执行测试（`raw-cancellation-r1.xml`），更正后复跑。此结果不覆盖多进程、真实模型或 OCR 等待时截止时间。

2026-12-02 现存公开样片验证：项目内既有 Sony a7s、a7III、a330、a6700 四个 ARW，旧流程尺寸、新单会话尺寸和实际解码图尺寸逐一一致；使用 `.tmp/test_raw_sample_dimensions.py` 运行，JUnit `test-results/raw-public-sample-dimensions-r1.xml` 4/4、退出 0。样片为已有公开文件，非用户图库；不代表竖拍、GPS、全部机型、OCR/人脸真实模型或大图降采样质量均已验证。

2026-12-02 补充模拟内存耗尽：分别在 RAW unpack、postprocess 抛出 MemoryError，确认映射为解码失败、解码器上下文退出且处理槽释放，随后可再次成功解码。解码、资源生命周期、CR2/ARW、媒体集成组合 84/84（`test-results/raw-fault-recovery-r1.xml`），退出 0；Ruff 通过。测试以模拟 decoder 验证故障控制，不代表真实进程耗尽内存后的操作系统表现。

2026-12-02 修复 OCR RAW 槽等待可能超出识别截止时间：RAW 等待期间检查原有截止时间并从识别预算中扣除等待耗时；超时沿用 OCR_DEADLINE_EXCEEDED，取消沿用 OcrCancelled，非 RAW 不改变截止时间参数。新增竞争超时及剩余预算测试；受影响 OCR 几何、方向、生命周期和升级组合 `test-results/ocr-raw-deadline-r2.xml` 共 108 项，97 passed / 11 skipped / 0 failed，退出 0；跳过项不计通过。首轮通过后修正亚毫秒舍入并完整复跑。真实 OCR 权重、完整 DS-H 和 RAW 进程间界限仍待验证。

2026-12-02 RAW 半尺寸诊断：既有四张公开 ARW，LibRaw half_size 与既有全尺寸路径各缩到 300 像素长边后比较；三张有不同像素（平均绝对误差约 0.59–0.98/255），一张相同。脚本 `.tmp/raw-half-size-diagnostic.py`，原始 `test-results/raw-half-size-diagnostic.jsonl`；单尺寸颜色误差不能证明视觉质量、人脸坐标或 OCR 不变。因此未直接切换 half_size；需要有代表性的方向、坐标与识别质量证据，当前仍 PENDING。

2026-12-02 用户指定独立 GPT-6.2 Sol High 对四项优化及百度队列做受影响面复核，代替原路由；本次不是 DS-H。发现人物归组索引并发检查、详情迟到响应、地图真实等待量三项问题，修复后同一审查者复看无剩余已确认阻塞；RAW 释放顺序建议亦修复。 LibRaw 会话先退出，再在同一解码锁内构造 PIL 图像；加故障及顺序测试。媒体/OCR 组合 140 passed / 11 skipped（`test-results/sol-media-final-r1.xml`），真实权重跳过不计通过。半尺寸、跨阶段重复 unpack、多进程和真实竖拍/GPS 仍未完成。

2026-12-02 跨阶段缓存试验已撤回：曾尝试有界内容哈希复用成功 unpack；独立 Sol High 复现路径替换后恢复可使解包与哈希对应不同文件，造成错误成功缓存；同顺序超过缓存容量的多阶段扫描还会零命中并增加整文件读取。该缓存不保留。回退后时间、GPS、语义和媒体等组合 `test-results/arw-no-cache-r4.xml` 183/183，退出 0；时间/GPS/语义各自仍进行完整验证。试验中 `arw-cache-r3.xml` 有 2 项夹具/上限断言失败，连同缓存方案一起撤回；早前试验通过结果不代表最终代码。现有单会话尺寸探测和相同资产缩略图/预览共享解码仍保留，跨阶段重复 unpack 仍待解决；不以试验结果宣称优化完成。

用户同意优先共用 ARW 格式验证、尺寸和时间/GPS 元数据。实现分析发现 BUILD 按全库分阶段 drain，时间任务使用内容哈希加全部位置观察，允许文件时间回退；GPS 按单位置完整哈希并以不可解码阻断，两个任务独立发布与恢复。不能用此前已否决的短 LRU 或无条件复用时间结果；需设计同一可信输入快照与分别发布协议。当前未修改产品代码，尚未实现跨阶段合并。

实现核对：当前 rawpy 0.27.1 的 `RawPy.open_buffer` 调用 `fileobj.read()` 并保留全部字节；不能无界使用它实现共享快照，否则与本专项的内存目标冲突。两个阶段的独立 scheduler/lease、不同输入身份和大于缓存容量的批量行为仍需方案及验证；未将研究当作实现完成。

## 2026-12-03 审查要求确认

独立 Sol High 原复核及复看按用户 2026-12-03 授权满足原 DS-H 模型要求；原未实现工作及必需验证保持未完成。
