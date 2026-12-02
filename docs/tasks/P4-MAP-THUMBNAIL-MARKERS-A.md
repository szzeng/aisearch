# P4-MAP-THUMBNAIL-MARKERS-A — 地图相册照片缩略图与聚合封面

- **状态**：IMPLEMENTED / ACCEPTANCE PARTIAL（2026-12-02）
- **优先级**：P2
- **项目性质**：个人项目，优先简单、可靠、易维护
- **仓库**：`szzeng/aisearch`
- **基线**：执行时最新 master
- **推荐模型**：GPT-6.2 Medium（用户手动选择）
- **实施原则**：复用现有地图引擎、缩略图接口和缓存，不重构地图架构。

## 用户后续调整（2026-12-02）

用户要求取消每次更新 48 个封面请求上限，并让缩略图覆盖地图道路和地名。下文原 48 限额及其相关测试作为历史方案，以本段为准：每次视野最多处理现有 1000 个 Feature 的不同封面，加载并发 4，图片 LRU 128；Canvas 图标随视野最多 1000 项，重绘以 250ms 合并，失效视野停止队列。使用 PointLayer `renderStage: poi` 覆盖底图和 POI，仍低于 SDK Marker。冷缓存可能触发较多按需生成，真实网络并发、长时资源及用户图库体验未测；明显卡顿或持续增长时停止并评估。无 30 万容量承诺。

## 一、目标

将地图相册目前的普通圆点、数字聚合点升级为照片缩略图标记。

最终效果：

1. 单张照片：地图直接显示该照片的缩略图。
2. 多张照片聚合：显示一张代表性照片缩略图，并在角落显示照片数量。
3. 地图放大：聚合逐渐拆分，最终显示单张照片缩略图。
4. 地图缩小：重新聚合，显示代表性照片及数量。
5. 图片加载失败：自动退回原有圆点样式，不影响地图功能。

视觉要求：

- 单张及聚合标记约 48×48 CSS px。
- 图片圆角、白色描边。
- 聚合数量使用独立数字角标，不能被图片遮挡。
- 保留地图道路、地名的可辨识度。
- 不因照片数量改变标记大小。

## 二、现有实现与复用原则

执行前核对：

- `src/photo_search/api/map_api.py`
- `src/photo_search/web/baidu-map-engine.js`
- `src/photo_search/web/map.js`
- `src/photo_search/web/map.html`
- `src/photo_search/web/map.css`

### 1. 后端已有聚合能力

`map_api.py` 的 `_map_points()` 已经计算：

- `asset_count`
- `cell_id`
- `grid_zoom`
- `cell_bounds`
- `member_version`

现有聚合 SQL 已计算 `MIN(a.asset_id)`，`_bounded_grid()` 也会在网格合并时保留最小 asset_id。

因此直接复用这个值作为代表照片，不增加额外 SQL 查询。

### 2. 缩略图复用

统一使用现有接口：

`GET /api/v1/assets/{asset_id}/thumbnail`

复用：

- 现有 THUMBNAIL 规格。
- 现有 MediaCache。
- 现有图片生成及失败处理。
- 浏览器 HTTP 缓存和 ETag。

不创建地图专用缩略图，不重复解码原图，不增加图片生成 Worker。

**重要：** 该接口在缩略图不存在时可能触发按需生成，因此地图必须限制请求数量和并发，不能把所有地图标记都当成必须加载的图片。

### 3. 现有地图引擎

继续使用 `BMap.PointLayer` 和 Canvas 图标。

不为每张照片创建独立 DOM Marker，不更换地图 SDK。

## 三、后端最小改动

修改：

`src/photo_search/api/map_api.py`

在现有地图 Feature 中增加一个字段：

`cover_asset_id`

规则：

| Feature 类型 | 封面来源 |
|---|---|
| 单照片点 | 当前 `asset_id` |
| 多照片聚合 | 现有 SQL 的 `MIN(asset_id)` |
| 网格合并 | 沿用 `_bounded_grid()` 保留的最小 asset_id |

该字段仅用于选择显示封面。

以下原有字段和语义不得改变：

- `asset_id`
- `asset_count`
- `cell_id`
- `grid_zoom`
- `cell_bounds`
- `member_version`
- GPS 坐标及聚合中心

不增加 SQL 查询、不增加逐照片查询、不增加数据库表和 migration。

照片 Feature 模式与网格 Feature 模式均应提供可用的封面 ID；原有 `asset_id` 语义保持不变。

## 四、前端实现

修改：

`src/photo_search/web/baidu-map-engine.js`

### 1. Canvas 图片绘制

将原来的圆点绘制升级为：

**单张照片**

- 使用 `cover_asset_id` 或单照片原有 `asset_id`。
- 加载现有缩略图。
- Canvas 绘制圆角图片和白色描边。

**聚合照片**

- 加载 `cover_asset_id` 对应的缩略图。
- 叠加 `asset_count` 数字角标。
- 图片加载失败时显示原有聚合圆点及数字。

聚合封面只是视觉代表，不改变聚合位置和成员。

### 2. 图标身份与缓存

现有图标主要按 `asset_count` 缓存，不能继续沿用这一唯一键。

图标身份至少包含：

- `cover_asset_id`
- `asset_count`
- 图片是否加载完成
- 当前 `member_version`

防止两个数量相同、但代表照片不同的聚合错误共用图标。

缩略图内存缓存：

- 最多保留 128 张图片。
- 使用 LRU 或等价淘汰方式。
- 缓存键绑定 `asset_id + member_version`。
- 成员版本变化时拒绝旧版本图片参与当前绘制。

不需要持久化图片缓存，直接复用浏览器 HTTP 缓存和服务端 MediaCache。

### 3. 图片加载预算

采用简单的有界加载：

| 项目 | 上限 |
|---|---:|
| 单次地图数据更新的缩略图请求 | 48 |
| 同时加载图片 | 4 |
| 内存图片缓存 | 128 |
| 地图 Feature | 沿用现有最多 1000 |
| 坐标转换 | 每次视野数据更新一次 |

实现规则：

1. 地图先显示原有圆点占位图标，不等待图片。
2. 从当前 Feature 中确定最多 48 个封面候选。
3. 超出部分继续使用原有圆点。
4. 优先复用已缓存图片，不重复请求同一资产。
5. 地图视野更新时取消尚未开始的旧任务。
6. 已开始的旧请求可以安全结束，但不能更新过期地图。
7. 图片失败不自动反复重试。
8. 不进行全图库预取。

以上数字沿用现有 48 张页面预算作为保守起点，不构成新的容量或延迟承诺。

### 4. PointLayer 异步刷新

这是本任务的技术验证重点。

当前 `setData()` 包含 GPS 坐标转换。

图片加载完成后，绝对不能再次对全部 Feature 执行坐标转换。

推荐拆分为：

- 坐标转换阶段：只处理当前视野一次。
- 初始绘制阶段：使用原有占位圆点。
- 图片加载阶段：有限并发加载缩略图。
- 图标刷新阶段：复用已转换的 GeoJSON，只更新 Canvas 图标。

通过缓存当前已转换的 FeatureCollection，实现图片加载完成后的图层重绘。

图片更新应合并处理，不能每完成一张图片就重新执行整个地图更新流程。

同时必须验证：

1. PointLayer 是否允许通过重新提交相同的已转换 GeoJSON 刷新图标。
2. 图标缓存 ID 变化后，SDK 是否正确使用新的 Canvas。
3. 已加载的图片是否能在不重新转换 GPS 的情况下显示。

**前置停止条件：** 如果当前 SDK 不支持可靠的图标刷新，先停止并报告。不得通过反复转换 GPS、逐照片创建 DOM Marker 或重构整个地图引擎绕过问题。

## 五、并发与状态保护

沿用现有地图 `generation` / `sequence` 保护机制。

必须保证：

- 旧视野图片不能覆盖新视野。
- 旧视野不能重新显示已清除的图标。
- 成员版本变化时不能混用旧封面。
- 快速连续缩放、平移不会无限堆积图片请求。
- 图片加载失败不会影响地图点及聚合点击。
- 地图降级或销毁时，队列能够停止继续调度。

不增加独立后台线程、定时轮询或新的服务端调度器。

## 六、原有功能必须保留

| 功能 | 验收要求 |
|---|---|
| 单照片标记 | 点击进入原照片详情 |
| 多照片聚合 | 原聚合展开行为正常 |
| 同坐标照片 | 原成员列表正常 |
| 网格聚合 | 原 `cell_id` 查询正常 |
| 加载更多 | 原 48 张分页正常 |
| 拍摄时间排序 | 原排序、游标正常 |
| 地图移动 | 原视野刷新正常 |
| 返回地图 | 原视野、列表恢复正常 |
| 照片悬停定位 | 不回归 |

特别注意：

点击聚合时必须继续使用原来的 `cell_id`、`grid_zoom`、bbox 和 `member_version` 获取真实成员。

不能因为增加 `cover_asset_id`，就直接打开代表照片。

## 七、性能设计与验收

- **链路与风险**：地图聚合点可能达到约 1000 个；缩略图接口在缓存缺失时会触发按需生成，主要风险是大量请求、图片解码及内存增长。
- **做法与边界**：复用原缩略图，单次更新最多 48 个封面请求、并发最多 4、内存缓存最多 128 项；只重绘图标，不重新转换 GPS。
- **验证与停止**：使用 20～50 张隔离合成照片检查请求数量、并发、缓存、刷新和地图交互；出现大量按需生成、明显卡顿或持续内存增长时先停止或降低预算，不扩大为新媒体系统。

本任务为 PERF-BOUNDED，不新增 30 万照片性能验收。

## 八、定向自动测试

新增一个专用测试：

`tests/unit/test_p4_map_thumbnail_markers.py`

并复用现有：

- `tests/unit/test_baidu_map_engine.py`
- `tests/integration/test_p4_place_map_api.py`
- `tests/integration/test_baidu_map_grid_sizes.py`
- `tests/unit/test_p4_ui2_map_photo_hover.py`

测试范围：

### 后端

1. 单照片封面 ID 正确。
2. 多照片聚合封面 ID 属于当前成员。
3. 网格合并后封面 ID 正确。
4. 聚合数量和成员分页完全不变。
5. 默认照片 Feature 与网格 Feature 均兼容。
6. 没有逐照片额外查询。

### 前端

1. 单照片显示对应缩略图。
2. 不同封面、相同数量的聚合不会错误共用图片。
3. 数量角标正确。
4. 图片失败时恢复原圆点。
5. 图片加载后 PointLayer 正确刷新。
6. 图片刷新不重复执行 GPS 转换。
7. 旧视野图片不会覆盖新视野。
8. 图片请求最多 48 个。
9. 并发最多 4。
10. 内存缓存最多 128 项。
11. 原有地图点击、聚合和详情流程不变。

使用 Fake Image、PointLayer stub 验证真实前端函数行为，不以源码字符串断言代替功能测试。

### 检查命令

```powershell
uv --cache-dir .uv-cache run --no-sync pytest -q tests/unit/test_p4_map_thumbnail_markers.py tests/unit/test_baidu_map_engine.py tests/integration/test_p4_place_map_api.py tests/integration/test_baidu_map_grid_sizes.py tests/unit/test_p4_ui2_map_photo_hover.py --basetemp=.pytest-tmp/P4-MAP-THUMBNAIL-MARKERS-A --junitxml=test-results/P4-MAP-THUMBNAIL-MARKERS-A.xml

uv --cache-dir .uv-cache run --no-sync ruff check src/photo_search/api/map_api.py tests/unit/test_p4_map_thumbnail_markers.py

node --check src/photo_search/web/baidu-map-engine.js
node --check src/photo_search/web/map.js

uv --cache-dir .uv-cache run --no-sync python -m compileall -q src/photo_search/api/map_api.py

git diff --check
```

按实际修改文件调整命令，不得把未运行的检查报告为通过。

不要求全仓测试、30 万性能测试、GPU 测试或 Windows 安装包构建。

## 九、浏览器验收

按 `AGENTS.md`：

- 使用 Codex 内置浏览器。
- 127.0.0.1 本地应用。
- 隔离合成数据根。
- 使用一次性会话链接。
- 不访问真实照片库。

检查：

1. 单照片缩略图显示。
2. 多照片聚合封面和数量显示。
3. 放大、缩小后的聚合变化。
4. 点击照片进入详情并返回。
5. 点击聚合后，成员总数与分页一致。
6. 窄屏布局和点击操作。

必须观察真实 PointLayer 图标刷新，而不只是 JS 模拟。

如果地图 Key、网络或 SDK 不可用，记录 `BROWSER_PENDING`，不能用模拟测试代替真实浏览器验收。

百度坐标正确性属于独立地图服务任务，本卡不重新验收或宣称修复。

## 十、实施文件与禁区

主要文件：

- `src/photo_search/api/map_api.py`
- `src/photo_search/web/baidu-map-engine.js`

必要时：

- `src/photo_search/web/map.js`
- `src/photo_search/web/map.html`
- `src/photo_search/web/map.css`

禁止：

- 新增数据库表、索引和 migration。
- 新增缩略图规格或地图专用缓存目录。
- 新增图片生成 Worker。
- 修改原图、EXIF、GPS 或建库流程。
- 修改人物、OCR、语义搜索。
- 改变地图聚合算法、阈值及成员协议。
- 修改百度坐标转换和地图服务配置。
- 重构 PointLayer 或整个地图引擎。
- 为每张照片创建 DOM Marker。

如果实际实现需要触碰上述范围，停止并报告，不自行扩大任务。

## 十一、审查、报告与完成标准

独立限域复核覆盖：

- `cover_asset_id` 数据来源及成员归属。
- 聚合数量、位置和分页不变量。
- Canvas 图标缓存身份。
- 图片加载并发和内存上限。
- PointLayer 刷新及 GPS 转换调用次数。
- 旧视野响应失效。
- 原有地图交互。

交付：

- 产品代码。
- 定向测试及 JUnit。
- `docs/reports/P4-MAP-THUMBNAIL-MARKERS-A.md`
- `docs/development-status.md` 更新。
- 独立复核结论。

报告如实记录实际修改文件、请求数量、缓存和刷新方式、测试结果及浏览器观察。

全部必需检查通过后标记 `FUNCTIONAL SCOPED PASS`。

如果真实 SDK 或浏览器验收无法完成，保持 `IMPLEMENTED / ACCEPTANCE PARTIAL`。

**最终完成标准：地图可以直接显示真实照片缩略图和聚合数量；图片复用原有缓存，加载及内存有界，GPS 不重复转换，原地图功能没有退化。**

本任务完成后等待用户审核，不自动提交、推送或发布。

## 十二、执行前置条件

1. 阅读 `AGENTS.md`、`docs/development-status.md`、本卡和相关地图代码。
2. 核对最新 master 与工作区。
3. 如果当前已有活动任务尚未收口，不并行修改。
4. 先验证 PointLayer 异步图标刷新能力。
5. 再实施后端封面字段及前端图片加载。
6. 完成定向测试、浏览器验证和独立复核。
7. 更新报告，等待用户审核。

任何关键 SDK 能力无法确认，或实现必须扩大到媒体系统、数据库或坐标协议时，立即停止并报告。

## 2026-12-02 前置检查

用户明确要求不等待其他任务，直接执行本卡。本地 master 和远端 master 均为 `656a5c5`，工作区原本干净。隔离数据根 `.tmp/P4-MAP-PERF-MEMORY-GUARD-B/data` 的百度 AK 为空；真实 PointLayer 异步重绘能力未验证。依照第四、十二节停止条件，未修改产品代码，详见 [报告](../reports/P4-MAP-THUMBNAIL-MARKERS-A.md)。


## 2026-12-02 实施与验证

用户提供 AK 后，真实 SDK 前置探针通过；已实施并完成定向 JUnit 18/18。真实地图已观察聚合封面、数量、成员点击、照片预览返回和放大后缓存封面；窄屏点击、缩小后重新聚合和独立复核等仍待验。AK 已从隔离数据根清除。详见 [报告](../reports/P4-MAP-THUMBNAIL-MARKERS-A.md)。

2026-12-02 独立 Sol High 复核：失败恢复、SDK 提交异常、Canvas 失败、绘制批量和缓存淘汰问题均修复并复看，无其他可操作问题；最终定向 JUnit 18/18。1000 封面仅 Node 模拟，真实大量冷图、长期资源趋势、窄屏点击和缩小重聚合仍待验，保持 ACCEPTANCE PARTIAL。

2026-12-02 用户进一步要求加载时不要先显示圆点：现仅提交已加载封面、失败圆点和无封面点；未完成点不绘制或拾取，旧视野点击按 generation 拒绝。独立 Sol High 复看通过；最终 JUnit 18/18，真实 SDK 聚合点击通过。列表与实际可见范围不一致已定位为候选框固定外扩及坐标系差异；严格裁剪涉及受本卡禁止改动的坐标、聚合和分页协议，未实现，须单独设计和验收。

## 聚合照片预览翻页（2026-12-02）

用户要求在聚合列表打开照片后，支持上一张、下一张并限于当前聚合。复用公共查看器及现有成员接口，保持 cell_id、bbox、成员版本、顺序和 48 张游标协议；跨页按需加载，不预取全量。

- 链路与风险：预览跨页、快速点击、地图变更或关闭时迟到响应可能改变错误照片或重复请求。
- 做法与边界：复用已加载的聚合列表，仅在到达尾部且有游标时发一页，单次移动最多一个请求，校验聚合、视野、游标与版本。
- 验证与停止：定向测试首尾、跨 48 页、故障重试、关闭与失效；隔离浏览器验证翻页、返回、窄屏；保持无真实图库、无新增容量承诺。

聚合预览实现与 Sol High 复看通过：自动测试 15/15；修复前隔离浏览器覆盖 48→49、返回和窄屏；复核修复后的界面由用户自行验证，PENDING。详细见报告。

## 附近候选范围预览翻页（2026-12-02）

用户要求附近候选范围列表也支持上一张、下一张；保留当前视野、顺序及分页游标，不把候选范围称为精确可见区域。

- 链路与风险：跨页及排序/视野变化可能导致照片错序、跨范围或重复请求。
- 做法与边界：沿用列表快照和 48 张分页，在尾部按需续页，同游标去重并检查视野、排序、版本；不预取。
- 验证与停止：覆盖默认与拍摄时间排序、跨页、并发、失败及迟到结果；用户自行验证界面，不访问真实图库，不作规模保证。

附近预览翻页已实现；默认及拍摄时间排序、跨页、迟到及旧排序恢复定向组合 25/25。独立 Sol High 发现问题已修复；审查代理因额度中断，最终复核 PENDING，用户自行验界面。详见报告。
