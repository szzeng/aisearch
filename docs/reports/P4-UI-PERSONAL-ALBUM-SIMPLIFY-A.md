# P4-UI-PERSONAL-ALBUM-SIMPLIFY-A 报告

状态：IMPLEMENTED / VALIDATION PENDING（2026-12-17）；基线 `4f99e10`。未访问真实图库，未提交、未推送。浏览器由用户验收；用户指定独立 Sol 轻度复核已完成，不冒称 DS-H 复核，不能标 PASS。

## A01～A16

| 项目 | 状态 | 结果与待验 |
|---|---|---|
| A01 | PENDING | 常驻说明移除；可信拍摄、文件和加入时间的完整说明放在时间轴排序旁帮助入口；浏览器待验。 |
| A02 | PENDING | 常驻介绍移除，既有时间轴时间、年月与定位逻辑保留；浏览器待验。 |
| A03 | PENDING | 浏览模式、图库、媒体、高级筛选和选择使用可换行工具栏；宽窄布局待验。 |
| A04 | PENDING | 有效图库、媒体或高级条件时显示清除，清空后恢复默认；随机浏览保持原模式并重新取批；年月快捷条件沿原时间轴控件管理，浏览器待验。 |
| A05 | PENDING | 排序标签视觉隐藏，保留下拉框和无障碍名称，排序选项未改；浏览器待验。 |
| A06 | PENDING | 数量输入移入数量菜单，按钮改为换一批；范围与原有算法未改；浏览器待验。 |
| A07 | PENDING | 常用卡片信息行使用一致行距和左对齐，保留现有省略及委托悬停提示；不同入口视觉一致性待用户检查。 |
| A08 | PENDING | 搜索、随机、地点等可信时间省略前缀，随机及时间轴到秒，文件创建时间保留标识；其他状态提示保留；浏览器待验。 |
| A09 | PENDING | 搜索和智能合集排名由常驻改为悬停/焦点显示，保留搜索匹配原因及原排序；视觉和键盘待验。 |
| A10 | PENDING | 未收藏且已读取时悬停/焦点显示，触屏和已收藏常显；未就绪仍可见，沿用原图标和异步保护；实际设备待验。 |
| A11 | PENDING | 查看器收藏、加入合集和关闭图标化，保留名称和标题，异步状态文字继续显示；视觉及键盘待验。 |
| A12 | PENDING | 常规原图/缓存/缩放不显示重复状态；低清、离线及错误继续提示，真实离线与媒体场景待验。 |
| A13 | PENDING | 文件完整路径下排列原文件、定位、复制按钮；路径来源校验和失败提示保留；浏览器待验。 |
| A14 | PENDING | OCR 默认显示数行并可展开收起，复制完整结果；默认 128 KiB 截断时，仅点击复制才请求完整受管产物，沿用 16 MiB 上限、身份复核和并发控制；浏览器待验。 |
| A15 | PENDING | 查看器侧栏继续显示常用资料，原独立详情技术字段复用到默认折叠的更多信息中，人物、地点及整理继续使用原组件；浏览器待验。 |
| A16 | PENDING | 详情在查看器内展开且默认收起；复用当前详情响应及原技术字段，切图代次校验，展开不重载媒体；旧路由保留。快速切图、视频及返回有合成探针，实际交互待验。 |

## 保护项与性能

未改变批量选择和反选、搜索匹配原因、查看器右侧栏默认展开、缩放工具栏、视频标识位置、筛选能力、搜索历史、地图尺寸、浏览分页和缩略图轴机制；未修改 schema、搜索算法、模型或索引。旧详情页面通过共享技术字段函数继续工作，并复用已取详情，避免该页面重复请求。实际视觉、返回和资源行为仍需验收及独立复核，不能仅凭静态差异声明全面通过。

PERF-BOUNDED：未新增逐图、整库请求；完整 OCR 仅在截断且用户点击复制时再次读取单张，产物读取和并发仍有既有限制。详情展开复用当前结果，合成探针检查重复请求、视频源/播放次数和切图迟到结果。未做大图库或实际延迟测量。

## CLI 验证

隔离合成数据，Python 3.12 环境和 Node：

- 受影响组合（浏览、时间轴、收藏、公共查看器、窗口及资源、人物、地点、地图、回忆、搜索、OCR API）`pytest -q`：185 passed，0 skipped，退出 0，JUnit `test-results/personal-album-final1.xml`。其后仅改筛选清除和时间轴卡片，增量相关组合 53 passed，退出 0，JUnit `test-results/personal-album-timeline.xml`；两者有重叠，是组合证据，不称最终一次全量通过。
- 完整 OCR 按需复制、旧结果不覆盖、离线/路径与人物状态，以及展开详情不重新播放视频有合成探针。OCR 接口验证认证、默认截断、完整读取及超限拒绝；未替代浏览器和独立审查。
- 七个受影响 JS 的 `node --check`、受影响 Python `ruff check` 和 `git diff --check` 均退出 0；最终时间轴增量后 `app.js` 和 diff-check 再次退出 0。
- 初期测试失败 XML 保留在 `test-results/personal-album-{a,b,c,e,f,filter}.xml`；部分为授权文案和交互更新后旧断言，已更新断言并重测；旧 `captureLine` 探针引用 HEAD 中不存在的函数，改为验证当前卡片调用和秒精度。`filter` 为新增测试探针语法错误，`filter2` 已修复重测 31 passed。未将失败运行称为通过。
- 完整运行命令与目标集合可从本报告关联的 JUnit 和测试文件重现；未运行完整仓库回归，本次无广泛合流、依赖、迁移或发行触发。

## 待验与复核

用户浏览器验收：时间轴、随机、收藏；搜索、合集、回忆、人物、地点、地图代表卡片；收藏悬停、聚焦与切换；横竖照片和视频；详情展开/收起、快速切换和关闭返回；缩略图边缘；宽窄窗口及深滚动后调整窗口。应特别核对清除筛选、文件操作、OCR 展开/复制和离线提示。未做截图、真实图库或规模性能验证。

本任务涉及跨模块共享查看器、异步身份和 OCR API 行为；用户已明确指定独立 Sol 轻度复核替代 DS-H，复核及修复复看结果见下文。

复现命令（在仓库根目录，先按 `docs/testing.md` 设置项目内 `TEMP`、`TMP`、`PYTHONPATH` 和 `PHOTO_SEARCH_DATA_ROOT`）：

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_ui_photos.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_p4_browse_consistency_ui.py tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_resource_lifecycle.py tests/unit/test_photo_window.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_baidu_cell_paging.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_p4_ui_timeline_core.py tests/unit/test_p4_random_browse.py tests/unit/test_p4_photo_memories.py tests/unit/test_p4_place_unified_ui.py tests/unit/test_person_album_photo_caption_ui.py tests/unit/test_p4_search_nl_ui.py tests/unit/test_p4_search_similar_asset_ui.py tests/unit/test_p4_person_collection_ui.py tests/unit/test_p4_map_virtual_grid.py tests/unit/test_p4_map_cluster_preview.py tests/integration/test_p4_photo_ocr_display.py --basetemp=.pytest-tmp\personal-album-reproduce --junitxml=test-results\personal-album-reproduce.xml --tb=short
.\.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_ui_photos.py tests/unit/test_p4_random_browse.py tests/unit/test_p4_ui_timeline_core.py tests/unit/test_photo_resource_lifecycle.py --basetemp=.pytest-tmp\personal-album-incremental-reproduce --junitxml=test-results\personal-album-incremental-reproduce.xml --tb=short
```
## 独立 Sol 轻度复核与修复（2026-12-17）

用户明确指定独立 Sol 轻度复核替代原定 DS-H。独立 GPT-6.2 Sol / low 审核全部未提交 diff、直接调用链、任务要求和 JUnit，未独立运行测试或浏览器。发现四项：清除图库/媒体筛选可能保留批量选择和返回锚点；缓存预览可能漏报原件离线；OCR 在侧栏折叠期间读取或窗口缩窄后可能缺少展开入口；搜索排名悬停可能遮挡匹配原因。均已修复：清除时重置选择及锚点；使用实时响应头优先并在低清且离线时同时提示；侧栏重开和尺寸变化时重新检测 OCR 溢出并释放 observer；排名保留布局空间。独立复看初次离线修复时发现低清离线和过期扫描状态两个边界，修复后同一审核者最终复看直接修复面未发现新确定问题。此为用户指定的轻度复核，不冒称 DS-H 全面审查或浏览器验收。

复核修复受影响组合 `test-results/personal-album-review-fix2.xml`：98 passed，退出 0；筛选选择和信息面板增量 `personal-album-review-final.xml`：25 passed，退出 0；最终离线优先级及低清组合 `personal-album-review-offline.xml`：14 passed，退出 0。各批重叠，不相加；最后版本 `node --check` 和 `git diff --check` 均退出 0。浏览器仍待用户验收。

## 用户浏览器反馈修正：详情与宽窗口缩略图栏

点击「完整详情」后直接显示详情内容，移除查看器内的二次「更多信息与位置记录」折叠；旧详情路由仍使用原有折叠。缩略图栏在存在前后可加载项目时，按已加载缩略图数量限制自身最大宽度，至少保留一个缩略图的可滚动空间，并请求显示原生横向滚动条；窗口变宽不再因整个有界窗口恰好放下而失去拖动范围。未改分页上限、切图、边缘续载及媒体加载；若操作系统使用自动隐藏滚动条，实际显示仍受系统设置影响。浏览器宽窄窗口、拖动与边缘续载待用户验证。

CLI：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_resource_lifecycle.py tests/unit/test_photo_window.py tests/unit/test_person_preview_navigation_ui.py --basetemp=.pytest-tmp\personal-album-details-strip --junitxml=test-results\personal-album-details-strip.xml --tb=short`，74 passed、退出 0；JS 语法和 `git diff --check` 退出 0。覆盖直接展示详情、有后续页时的宽度约束、切图、边缘续载、资源释放等合成探针，不构成浏览器视觉验收。

用户确认完整详情效果 OK；宽窗口反馈滚动条未铺满。后续去掉缩略图栏自身最大宽度，保持整栏 100% 宽；在有更多缩略图且内容不足一屏时预留受限的边缘滚动空间，继续使用原有有界窗口与边缘加载。74 项查看器、窗口和资源回归通过，JUnit `test-results/personal-album-strip-fullwidth.xml`，退出 0；合成 DOM 不验证原生滚动条外观，宽窗口实际效果待用户复测。

### 缩略图栏左右边缘续载跟进

用户反馈宽窗口下拖动到边缘未正常加载前后缩略图。此前仅在尾部预留一张图的距离，宽窗口可能使可滚范围太短或向前没有空间。现按当前缩略图位置和前后是否有数据分别为两侧预留有界滚动空间，保持滚动栏全宽，继续使用已有 10 项续载、31 项窗口及参考位置补偿；窗口尺寸变化重新计算空间。合成探针模拟宽视口下左右边缘分别触发对应方向续载，不模拟浏览器 CSS 真实布局或原生滚动条外观。

定向 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_resource_lifecycle.py tests/unit/test_photo_window.py tests/unit/test_person_preview_navigation_ui.py --basetemp=.pytest-tmp\personal-album-strip-wide-edges2 --junitxml=test-results\personal-album-strip-wide-edges2.xml --tb=short`：74 passed，退出 0。首次宽窗口模拟复用同一 DOM 桩无法正确模拟回收后的滚动补偿而失败，保留 `test-results/personal-album-strip-wide-edges.xml`；独立左右场景复测通过，实际连续拖动和可视效果仍待用户浏览器验收。

### 宽窗口浏览器反馈：未解决

用户复测反馈达到一定宽度后，滚动轨道、滑块长度、两侧空白及拖动跳动均不正常。现有方案通过动态两侧占位制造滚动范围；占位及续载时宽度变化可能造成空白和位置变化，但具体视觉触发原因尚未确认。先前 74 项为合成 DOM 探针，不验证浏览器 flex 布局、原生滑块或连续拖动，不代表此问题通过。暂停再次猜测式调整，需结合实际窗口截图或可观察的浏览器状态定位，原问题保持 FAIL / 修复待完成。

### 时间轴截图后的宽窗口续载修复

用户截图显示右侧大量空白且后续未刷出，并确认入口为全部照片时间轴。查看器原逻辑仅在滚动事件或选中边缘项目时续载；宽窗口当前页未填满时可能没有有效边缘滚动。现根据真实缩略图尾部与栏右边缘的位置，在可见区域仍有空位、后方确有更多数据时补载；仍共用单请求槽、单次最多 10 项及最多 31 项窗口，失败显示原有重试，切换及关闭沿用取消和身份保护。窗口变宽时重新检查。截图现象的实际成因尚未通过浏览器诊断完全确认，仍需用户复测。

合成模拟宽窗口未满时自动请求下一批及 31 项上限：`test-results/personal-album-visible-fill3.xml`，74 passed，退出 0；追加失败重试守卫后受影响 `test-results/personal-album-visible-fill4.xml`，14 passed，退出 0，组合有重叠。初次新增探针因上一用例保留人为挂起的请求造成失败，保留 `test-results/personal-album-visible-fill2.xml`，清除探针状态后复测通过。JS 语法及 diff-check 退出 0；实际浏览器原生滚动条、连续拖动、空白及时间轴续载仍待验证。

### 自适应缩略图窗口（用户再次反馈宽度超过阈值仍异常）

先前动态空白方案不能解决真实显示和续载，已移除两侧伪元素及虚构空白。固定 31 项窗口在宽到超过这批缩略图总宽时无法提供正常的真实滚动范围；共享查看器改为根据实际栏宽有界扩大缩略图窗口（普通尺寸至少 31，最多 96），可见尾部接近栏边缘且有下一页时按原每次最多 10 项继续加载，补载保护当前照片；时间轴的相应锚点缓存同步上限 96。沿用单请求、取消、失效、错误重试和参考位置补偿。该调整会在大窗口增加受管缩略图请求和短期 DOM 数，最多 96，并非整库或无界加载；宽度超过 96 个缩略图能覆盖的范围仍可能无法形成常规滚动，未声明无限宽支持。未做真实宽屏或延迟测量。

CLI 合成回归：时间轴、查看器、窗口及资源生命周期组合 107 passed，退出 0，JUnit `test-results/personal-album-adaptive-strip2.xml`；增加极宽窗口固定上限和当前照片保留探针后增量 74 passed，退出 0，JUnit `test-results/personal-album-adaptive-strip3.xml`，有重叠。两份 JS 语法及 diff-check 均退出 0。合成环境不模拟真实 CSS 布局、原生拖动或滚动补偿；用户浏览器复测仍必需，尚不能认定问题已解决。

### 查看器空白边缘误关闭

用户反馈自适应缩略图测试可以，并指出查看器内部边缘空白点击会返回浏览页。原因是对话框内部空白和外部遮罩的点击 target 均可能是 dialog；现按点击坐标与对话框边界区分，内部四角、空白不关闭，外部遮罩继续关闭，关闭按钮、Escape 和既有导航保护不变。定向 `tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_resource_lifecycle.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_photo_window.py`：74 passed，退出 0，JUnit `test-results/personal-album-viewer-edge.xml`；合成探针覆盖内部四角、外部遮罩及关闭按钮和 Escape。浏览器实际边缘点击待用户复测。

用户确认查看器内部边缘点击修复“测试可以”，并授权本任务提交推送；此前也确认完整详情及自适应缩略图测试可以。用户未逐项说明全部入口、极宽上限及 A01–A16 的浏览器覆盖，仍不据此声称逐项浏览器验收或全任务 PASS。
