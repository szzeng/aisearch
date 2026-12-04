# P4-LIVE-PHOTO-SUPPORT-A — Live Photo / Motion Photo 支持

**状态：vivo 样本兼容修复完成，用户手测待完成**
**优先级：P2**
**项目：个人相册 PhotoSearch**
**代码基线：** `ba832511e251489e3985c319cb8d01bad90058c1`（MP4 视频支持）
**数据库基线：** Schema 46

## 1. 目标

实现接近 Windows Photos 的 Live Photo 浏览体验。

用户在图库中看到的仍然是一张普通照片，但可以在现有图片查看器中主动播放对应的动态片段。

### 支持范围

只实现两套公开格式体系：

1. **Apple Live Photo**
   - JPG / HEIC 静态照片。
   - 配对 MOV 动态片段。
   - 通过 ContentIdentifier 精确关联。

2. **Google Motion Photo**
   - Motion Photo Format 1.0。
   - 旧版 MicroVideo V1。
   - JPEG / HEIC 按现有解码能力支持。
   - AVIF 仅在静态图片解码能力可用时启用。

小米、vivo、OPPO、Pixel 等设备，只要符合 Google 标准就自动兼容。

不开发任何品牌专用解析器，不逆向厂商私有格式。

## 2. 复用现有视频基础设施

当前最新代码已经支持 MP4 视频播放，因此本任务不重新开发视频系统。

直接复用：

- `media/video.py`
- `media/video_processing.py`
- `media/video_store.py`
- `api/files.py`
- `api/routes.py`
- `web/photo-info.js`
- `web/photo-info.css`

复用：
- FFmpeg / FFprobe。
- 原生 Video 播放器。
- HTTP Range。
- 文件安全检查。
- 播放资源释放机制。
- 现有公共查看器。

不增加新的 FFmpeg 运行时，不建立第二个播放器，不重复生成视频封面。

注意：Apple MOV 使用独立的 Live Photo 播放接口，不改变现有普通视频仅支持 MP4 的资格规则。

## 3. 格式识别

### 3.1 Apple Live Photo

识别依据：

- 静态照片 MakerApple 信息中的 ContentIdentifier（常见 key 17）。
- MOV QuickTime metadata 中的 `com.apple.quicktime.content.identifier`。

两者必须完全一致才能建立配对。

支持：
- JPG + MOV。
- HEIC + MOV。

配对规则：

- 优先在同一来源、同一目录中寻找同名 MOV。
- 文件名只用于缩小候选范围。
- 最终必须验证 ContentIdentifier。
- 同名但 Identifier 不同，拒绝配对。
- 缺少任一文件或 Identifier 时，仍正常显示静态照片。
- 多个候选产生歧义时，不随机选择。

首版不扫描全库寻找任意改名、跨目录的 MOV 文件，避免引入无界视频扫描。

使用现有 FFprobe 读取 MOV 元数据，沿用有界子进程、超时和取消机制。

不引入 ExifTool 等新的大型运行依赖。

### 3.2 Google Motion Photo 1.0

解析 Google 官方 XMP 规范：

- MotionPhoto 标记及版本。
- MotionPhotoPresentationTimestampUs。
- Container Directory。
- Primary 数据段。
- MotionPhoto 数据段。
- MIME、Length、Padding。

支持 JPEG 内嵌视频。

HEIC 按规范验证内部 MPVD 数据结构，复用现有 pillow-heif 能力。

AVIF 不改变当前图片解码契约；当前静态图片无法正常显示时，不宣称该文件已完整支持。

必须验证：
- XMP 信息有效。
- 视频数据真实存在。
- 偏移和长度在文件范围内。
- 视频容器及数据范围有效。
- Padding 与实际布局一致。

不能仅凭 `MotionPhoto=1` 就认定为有效动态照片。

### 3.3 Google 旧版 MicroVideo V1

单独兼容：

- MicroVideo。
- MicroVideoVersion。
- MicroVideoOffset。

按照旧版规则从文件末尾计算视频数据范围。

新版 1.0 与旧版 V1 使用独立解析分支，不混用偏移量规则。

### 3.4 解析安全

- 限制 XMP 读取大小。
- 拒绝 DTD 和外部实体。
- 严格校验 offset、length、padding。
- 不根据文件提供的长度分配巨量内存。
- 损坏文件只标记为普通照片，不影响建库。

## 4. 配对数据设计

新增一张轻量级配对表：

`asset_live_photo_pairs`

迁移：

`0047_live_photo_pairs.sql`

以 `still_location_id` 为主要关联对象，而不是仅以 asset_id 关联。

建议保存：

| 字段 | 用途 |
|---|---|
| still_asset_id | 静态照片资产 |
| still_location_id | 静态照片文件位置 |
| still_revision | 照片内容版本 |
| motion_source_id | 动态片段所在来源 |
| motion_relative_path | 动态片段路径 |
| motion_revision | 动态片段内容版本 |
| motion_size | 文件大小 |
| motion_mtime_ns | 文件修改时间 |
| motion_offset | 动态数据起始位置 |
| motion_length | 动态数据长度 |
| motion_mime | 视频 MIME |
| pair_format | Apple / Google 1.0 / V1 |
| content_identifier | Apple 配对标识 |
| presentation_timestamp_us | 对应照片的时间点 |
| parser_version | 解析器版本 |
| status | 配对状态 |

字段可根据实际实现精简。

两种文件结构统一：

- Google：照片和视频使用同一个文件位置，offset 指向内部视频。
- Apple：照片和 MOV 使用两个文件位置，视频 offset 为 0。

### 特别重要：Apple MOV 不作为普通图库资产

不把 Apple MOV 注册成普通视频资产。

只保存已经验证的受控来源、相对路径和文件版本信息。

读取 MOV 时复用现有文件路径安全规则，必要时在 `api/files.py` 增加一个通用的来源相对路径解析辅助函数，不另写一套较弱的路径校验。

这样可以避免：
- MOV 出现在普通视频图库。
- MOV 被送进 Qwen。
- MOV 被重复生成视频封面。
- MOV 出现在时间轴和搜索结果。
- 同一 Live Photo 被显示两次。

### 版本有效性

以下情况必须使旧配对失效：

- 照片文件变化。
- MOV 文件变化。
- 文件被删除或移动。
- 来源离线。
- 文件路径不再安全。
- ContentIdentifier 不再匹配。
- 解析器版本发生变化。

不允许播放已经失效的旧配对。

## 5. 建库和刷新

在现有 refresh pipeline 增加一个轻量级 Live Photo 识别阶段。

不创建新 Worker，不建立第二套调度器。

处理流程：

`扫描照片 → 识别 Live Photo → 验证配对 → 保存关系`

要求：

1. 首次建库识别现有 Live Photo。
2. 新照片进入时检查是否为 Google Motion Photo。
3. 新照片或修改后的照片检查 Apple MOV 候选。
4. 对已建立配对的 MOV 进行有界版本检查。
5. 文件变化或缺失时更新配对状态。
6. 重复刷新不重复解析。
7. 支持暂停、取消和失败恢复。
8. 使用现有分页及重试机制。

### 性能限制

- 不扫描整个 MOV 视频内容。
- 不对普通 MOV 执行 FFprobe。
- Apple MOV 只检查同目录、同名候选。
- Google 只读取必要的元数据和文件结构。
- 只有确认 Apple 配对候选后，才进行必要的内容身份验证。
- 不生成额外封面。
- 不进行 GPU、Qwen 或 AI 任务。

同一照片在多个图库位置存在时，配对关系必须分别维护，不能互相串用。

## 6. 播放 API

增加专用接口，例如：

`GET /api/v1/assets/{asset_id}/live-photo-video?location_id={still_location_id}`

直接读取原始动态数据，不永久提取视频文件。

### Apple

读取已验证的配对 MOV。

### Google

从原始照片文件读取：

`motion_offset` 到 `motion_offset + motion_length`

### Range 要求

必须支持：

- GET。
- HEAD。
- HTTP Range。
- 206 Partial Content。
- 416 Range Not Satisfiable。
- Content-Length。
- Content-Range。
- ETag。
- Cache-Control no-store。

特别注意：

Google 的 Range 必须以视频片段自身为逻辑文件。

例如：

底层视频位于 JPEG 的第 100000 字节开始，客户端请求视频的前 1000 字节，则实际读取位置应从 100000 开始。

返回的 Content-Range 总长度必须是视频长度，而不是整个 JPEG 长度。

ETag 应绑定照片版本、动态视频版本、偏移量、长度及解析器版本。

保留现有鉴权、来源路径安全检查、文件变化检查和受控读取能力。

不允许客户端自行传入任意文件路径和 offset。

## 7. 查看器和图库 UI

继续复用现有：

`AIPhotoInfo.open()`

不创建新的图片查看器。

### 缩略图

- Live Photo 增加小型 Live 标识。
- 使用现有静态照片缩略图。
- 不增加第二张视频卡片。
- 覆盖首页、搜索、时间轴、地点、收藏等共用照片卡片入口。

### 图片查看器

默认显示静态照片。

有有效配对时：
- 显示 Live 标识。
- 提供主动播放操作。
- 播放时复用现有 Video 播放组件。
- 保留音频。
- 播放结束回到静态照片。

不自动播放。

### 资源释放

以下操作必须停止当前动态片段：

- 关闭弹框。
- 上一张、下一张。
- 鼠标滚轮切图。
- 切换到普通照片。
- 切换到普通视频。

沿用现有暂停、移除 src、load() 的释放方式。

不能破坏现有照片缩放、缩略图导航轴和普通 MP4 播放。

浏览器不支持动态片段时，静态照片仍然正常显示，并提示播放不可用。

## 8. 明确不做

- 不开发小米、vivo、OPPO 专用解析器。
- 不逆向私有厂商格式。
- 不把 MOV 加入普通视频白名单。
- 不增加 Live Photo 的 AI 视频搜索。
- 不做动态视频人物识别。
- 不做视频编辑、转码或 GIF 导出。
- 不修改原始照片和视频。
- 不重构现有视频系统。
- 不扩展 AVIF 解码器，除非后续单独立项。

## 9. 定向验收

以个人项目必要测试为主。

### 格式

- Apple JPG + MOV 正确配对。
- Apple HEIC + MOV 在解码能力可用时正常配对。
- ContentIdentifier 不匹配时拒绝配对。
- 同名但 Identifier 不一致时拒绝配对。
- Google Motion Photo 1.0 正确提取视频。
- Google MicroVideo V1 正确提取视频。
- 越界 offset、错误 length、缺失视频数据安全拒绝。
- 损坏 XMP 不影响静态照片显示。

### 数据

- Google 不创建第二个图库资产。
- Apple MOV 不出现在普通视频图库。
- 同一照片不同来源的配对关系互不影响。
- 修改、删除、移动任一端后，配对正确失效。
- 重复刷新不重复处理。
- 不影响普通照片、视频、人物、收藏、地点和搜索。

### 播放

- Apple MOV 正常播放。
- Google 内嵌视频正常播放。
- Range、HEAD、206、416 正确。
- 拖动播放进度正常。
- 播放结束返回静态照片。
- 播放失败仍能浏览静态照片。
- 关闭和翻图后没有旧视频继续播放。

### 真实样本

至少使用：
- 一份真实 Apple Live Photo。
- 一份符合 Google Motion Photo 标准的真实文件。

如果暂时没有真实样本，只能报告合成测试通过，不能宣称真实设备兼容性已经全部验证。

## 10. 交付与停止条件

新增：

- `docs/tasks/P4-LIVE-PHOTO-SUPPORT-A.md`
- `docs/reports/P4-LIVE-PHOTO-SUPPORT-A.md`

更新：

- `docs/development-status.md`

必要测试：
- 格式解析。
- 配对和版本失效。
- Range 播放。
- 查看器交互。
- 普通视频回归。

执行 Ruff、Node 语法检查、必要 pytest 和 Windows 本地播放 smoke。

不访问真实图库，不修改用户原始文件。

完成本卡后停止，不自动扩展视频智能理解。

最终验收状态：

`SCOPED PASS / LIVE PHOTO PLAYBACK`

**核心原则：Live Photo 是现有照片的附属动态媒体，复用已经完成的 MP4 视频播放基础设施。只增加识别、配对和播放入口，不建立第三套媒体系统。**
## 激活记录：性能与验证

- 链路与风险：刷新照片位置时识别和校验动态媒体；避免每次刷新重复解析、全库扫描 MOV、逐卡无界查询及播放读取整文件。
- 做法与边界：沿用现有刷新分页、取消和媒体资源预算；以位置为身份，同目录同名候选、有界元数据读取与受控子进程；列表按页批量读取，片段流式读取；每次请求完整身份校验受两并发限制，新/移动资产按 500 项一批优先识别。沿用 V3.0 §12 预算，不新增延迟承诺。
- 验证与停止：格式、状态失效、隔离迁移三项、恢复与访问控制、逻辑 Range、共享 UI/视频回归、真实浏览器和 Windows 播放 smoke；迁移语义变更触发完整 unit/integration，记录已有基线失败；用户指定的独立 Terra High 全受影响面复核已完成，所有必需项完成方可 PASS。未验证规模性能不作容量结论。

必读：V3.0 §3–6、10–12；V3.1 §2.2、2.4、3.2、3.4、4.2；`docs/database-migrations.md`、`docs/testing.md`及现有视频任务卡与直接相关代码。真实 Apple/Google 样本缺失时仅可报告合成范围。

## 当前进度

位置级配对、Schema 47、增量发现、受控播放及共享 UI 已接入，完成多来源公平、失效与取消恢复定向测试。隔离浏览器验证合成 Google/Apple 播放及窄屏；公开 iPhone、Pixel 8a 样本和 Google 官方测试文件完成识别及视频帧解码；Pixel 样本无音轨，音频由另两份样本解码验证。全量回归原始 53 项失败，32 项复跑通过、21 项未闭合且在当前 HEAD 隔离副本复现；公开样本浏览器播放、拖动进度、其余受影响交互待完成，不标 PASS；详见[报告](../reports/P4-LIVE-PHOTO-SUPPORT-A.md)。

### Range 性能补验

隔离 ASGI 中，6.06 MB Pixel 样本的 20 次 64 KiB Range 中位数 8.69 ms；128 MiB 合成热文件 5 次中位数 109.13 ms。每次完整身份校验的成本随文件大小增长；不把小样本或热文件的 API 时延当作真实浏览器、冷盘、容量或拖动表现。详见报告。

### 独立复核闭合

用户指定 Terra High 简洁受影响面复核，三项恢复/标识缺陷修复并经同一复核者复看；最新受影响 JUnit 304/304。Apple 有标识同名候选在轮转审核时需要完整内容哈希以捕获同元数据替换，大文件与并发磁盘成本未量化。真实浏览器及其他原有必测缺口仍按报告保持 PENDING。

### 2026-12-05 vivo 样本兼容修复：性能与验证

- 链路与风险：Google JPEG 识别在 XMP 声明零间隔但照片结束后存在附加字节时误判；兼容搜索不能扩大到整张图片或扫描视频，也不能把伪结束标记当成视频验证。
- 做法与边界：只在新版 Google JPEG 的零 Padding 分支允许最多 4 KiB 的额外间隔；仅在边界不匹配时按 JPEG 标记结构顺序读取主图（最多 64 MiB，64 KiB 块），确认真正 EOI；不解析品牌内容；视频范围仍按目录长度、现有 BMFF 和 FFprobe 验证。解析器版本递增，旧记录刷新时按现有分页重新检查。
- 验证与停止：合成样本检查精确边界、超限、错误长度及非零 Padding；隔离复制用户指定文件验证重新识别和逻辑 Range，不改原件；复跑受影响 CLI/JUnit；按用户要求不再做独立复核。用户自行测试实际 UI，未观察前保留 PENDING；不新增规模延迟承诺。

结果：受影响 JUnit 151/151，用户样本隔离检测、旧负缓存重识别及视频 Range 1/1；Ruff、diff-check 通过。用户自行测试界面，本次按其要求不做独立复核；原有整卡待验边界不变。详见报告。
