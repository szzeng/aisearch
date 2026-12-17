# P4-UI-BROWSE-CONSISTENCY 执行报告

2026-12-17。状态：**IMPLEMENTED / VALIDATION PENDING**。用户指定自己做实际浏览器验收；本次没有进行浏览器视觉、网络或真实媒体检查。用户指定独立 Terra High 完整受影响面复核，发现并复看关闭 3 处异步问题；该复核不冒称 DS-H。用户反馈浏览器看着还行，未逐项说明；网络、资源及完整验收矩阵未确认，不能标记 PASS。未访问真实图库，未提交、推送或创建 PR。

## 覆盖和实现

| 入口 | 代码覆盖 |
| --- | --- |
| 全部照片、最近、视频筛选、日期/时间轴、随机及收藏 | 普通网格/时间轴复用媒体标识、收藏、溢出提示与公共查看器；随机批次和收藏成员刷新沿用各自规则。多选框位于缩略图容器右下角。 |
| 搜索与筛选结果、分页和时间排序 | 同一结果渲染器统一媒体标识和信息栏；保留搜索排名及匹配原因，收藏筛选变更继续使旧范围失效。筛选搜索对未探测 MP4 也返回可靠媒体类型。 |
| 地图相册、聚合叶子 | 普通窗口和聚合页复用标识与收藏；每页现有成员校验批量响应补视频时长；时间标明拍摄或文件创建来源。地图维持固定行高和特有地图标记。 |
| 地点、城市、人物相册及人物合集 | 时间轴共用标识和收藏；人物普通列表/搜索增加收藏，封面选择与人脸裁切保留特殊用途。 |
| 普通及智能照片合集 | 列表和时间轴复用标识及收藏；按收藏过滤的智能合集在收藏变化后更新结果，其余局部更新星标。视频时长使用当前内容版本的视频事实。智能合集的既有图片资格过滤未改。 |
| 回忆、历史上的今天及本月 | 精选卡共用媒体标识与收藏，收藏变化后必要时更新成员；查看器内切换后关闭返回最后一张，完整详情返回锚点限定回忆类型和年份。回忆现有算法筛选图片，未扩大范围。 |
| 公共照片查看器 | 保留原播放、缩放、拖动、键盘和详情等机制；缩略图边缘自动跟随及续载，具体不变量见下。可可靠获得视频类型时显示简化播放标识；导航没有可靠 Live 字段，未增加逐图请求或猜测 Live 状态。 |

相册封面、人物管理的人脸裁切及地图专用标记保持各自用途。列表状态使用已有数据：缩略图异常显示不可用而不推断原文件丢失，原文件明确不可用且缓存可显示时显示离线；未知位置不误报。截断文字由公共事件委托按实际宽高检测，原生提示仅在溢出时出现。普通列表、搜索和智能合集减少资产编号展示；诊断代码和请求编号保留在失败卡的 DOM 数据字段。地图固定行高场景保留已有路径行，路径中包含文件名。

## 查看器与资源边界

根因是原实现只有选中项完全越界才滚动，程序滚动又被 `stripIgnoreScroll` 忽略，边缘点击不触发续载；同步 `getWindow` 在已有窗口中也可能重建。现在进入两张缩略图的边缘区域时留出空间，按需调用对应方向的现有有界入口；同步入口只在边界必要时补窗。自动续载保持最多 31 项、单次最多 10 项，裁剪保留当前照片；方向反转取消旧请求，重复/空推进和超限页转为可重试失败。隐藏缩略图时取消请求并停止续载，手动滚动后迟到响应不强制拉回；关闭取消请求并释放缩略图。收藏写入迟到时只通知原资产，不覆盖新选中的照片。

Live 状态复用原批量接口，每批最多 100，最多一个批次在途，延迟批次清除已回收卡片，异步身份/序号防止复用污染；收藏状态复用 `PhotoFavorites` 的有界批量机制，查看器写入优先更新相关可见按钮。地图聚合叶子复用已有每页最多 48 项、成员和版本已验证的 location-summaries 请求，无新增网络往返。搜索视频投影及合集视频字段在既有本页查询中使用资产主键、位置索引及内容版本关联，不增加逐视频请求、视频解码或原文件扫描。相关 SQL 计划测试确认主键/位置索引；这不是大图库延迟保证。

## 验证

均使用项目本地 Python 3.12 环境与 JUnit，原始结果保存在忽略的 `test-results/`。本次为**基线加增量证据**，不是单次最终全仓通过；各批有重叠，不累计：

- `browse-consistency-25.xml`：363/363，搜索、人物、收藏、合集、回忆、查看器和相关 API 组合；其后修改过地图时间/聚合、相关界面和少量收尾，以下受影响批次重跑。
- `browse-consistency-27.xml`：217/217，搜索投影、地图时间、视频、分页、人物及共享查看器等受影响面。
- `browse-consistency-28.xml`：88/88，地图页面与 API、筛选、多选和相关 UI；`-29.xml`：19/19，智能合集和普通浏览；`-30.xml`：110/110，回忆、收藏和查看器；`-31.xml`：62/62，共享标识、导航和收藏。`-34.xml`：45/45，地图聚合、时间、视频、成员校验与 UI；`-35.xml`：1/1，悬停及复用行为补测。各批均为 0 failures、0 errors、0 skipped。
- 重现共享 UI：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_browse_consistency_ui.py tests/unit/test_photo_view_info_ui.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_photo_window.py tests/unit/test_smart_collection_frontend.py --basetemp=.pytest-tmp/browse-consistency-31 --junitxml=test-results/browse-consistency-31.xml`。重现地图：`.venv\Scripts\python.exe -m pytest -q tests/integration/test_p4_place_map_api.py tests/integration/test_p4_video_media.py tests/unit/test_baidu_cell_paging.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_p4_browse_consistency_ui.py --basetemp=.pytest-tmp/browse-consistency-34 --junitxml=test-results/browse-consistency-34.xml`。其他测试节点可从各 JUnit 查阅。Node 语法检查、Ruff 和 `git diff --check` 通过。未运行全仓或 30 万图库基准。
- `-1`/`-2` 的旧标题断言和已删除地点面板断言，分别改为检查溢出提示和现有面板；`-3` 人物 DOM 夹具补齐 HEAD 已使用的 `dataset`；`-7` 分片测试补齐新渲染辅助的调用；`-12` 智能合集测试调整事实写入与缓存签名建立顺序；`-15` 曾错误显示内部匹配字段，已移除并由 `-16` 回归关闭；`-21` 测试按类而非旧 DOM 顺序寻找保留的排名，`-24` 复测通过。原始失败 JUnit 均保留。
- 扩展运行 `test_api_frontend.py` 的 `-18.xml` 有 12 条失败；将 HEAD 的前端资源单独导出后对同 12 节点运行 `browse-consistency-baseline.xml`，均在相同旧静态文案/样式断言失败。这不是最终全套通过，也未把旧失败隐藏；本次移除的旧 `badge-code` 展示由新行为探针检查简洁占位和保留的诊断数据。

## 待完成验收与限制

- 用户反馈“浏览器看了还行”，未逐项说明覆盖；视频与 Live、收藏同步、截断文字、缩略图失败/离线、窄窗口、查看器边缘及回忆返回等矩阵不能据此逐项标通过。浏览器网络与资源释放未确认。
- 用户指定 Terra High 独立受影响面复核已完成，覆盖共享组件及直接消费者、SQL、CSS/HTML、测试差异与证据；该复核不冒称 DS-H。
- Live 标记在底部导航缺少可靠字段时不显示；不通过逐图请求补齐。未访问真实图库，未量化真实图库速度、网络资源开销或正式发行资格。

## 独立复核及用户文案跟进

用户指定 Terra High 独立审核：首次审核及复看发现搜索收藏写入迟到时使已包含该版本的新搜索无谓失效，以及回忆卡片和查看器两条刷新回调在失效后仍可能滚动或抢焦点。现按搜索结果/写入 revision 比较，版本未知或搜索在途时保守失效；回忆刷新需 READY、请求代际和对象身份一致才恢复。新增正反时序及失败探针。独立复看无剩余确定问题；不将 Terra 审核称为 DS-H。

固定源码身份的受影响组合 `test-results/browse-review-final.xml`：382/382、exit 0；43 个源码与测试文件运行前后 SHA-256 一致，清单和实际退出码保存在 `test-results/browse-review-identity-before.json`、`browse-review-identity-after.json`、`browse-review-final-exit.txt`。独立复核者检查了该证据。之后按用户要求，人物浏览的拍摄时间仅显示日期，地图拍摄时间也仅显示日期；文件时间、文件创建时间及未知/待就绪提示保留。此后增量 `browse-review-labels.xml` 为 58/58，`browse-review-labels-extra.xml` 为 7/7；有重叠，不累计。日期文案增量经 Terra 复看未见确定问题，实际视觉待用户验证。

地图照片时间与路径间距跟进：原日期行固定高 2.4rem，移除拍摄时间前缀后单行内容下方留下空白；日期单独使用 1.5rem 单行省略，路径行保留原有样式，超出宽度仍可复用溢出提示。`browse-review-spacing.xml` 17/17、exit 0；Terra High 增量复看未发现确定问题，浏览器视觉及虚拟滚动实测待用户验收。

用户确认浏览器效果“还行”，并授权本次本地提交及推送；未提供逐项验收记录，不改变上述证据边界。

## 查看器 Live 标识跟进

查看器底部缩略图左上角显示简化 `Live`，复用现有批量 Live 状态读取；已知视频仍显示播放符号，普通照片不显示媒体标识。批量请求按现有 100 项和单请求并发约束，查看器只排入当前窗口（最多 31 项）；已移除或关闭的缩略图不会被迟到响应标记。更新公共脚本/CSS 版本以避开浏览器旧缓存。

`.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_browse_consistency_ui.py tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_window.py tests/unit/test_live_photo_candidates.py tests/integration/test_live_photo_discovery.py --basetemp=.pytest-tmp/viewer-live-badge --junitxml=test-results/viewer-live-badge.xml`：88/88，exit 0；覆盖批量 Live/普通/视频、回收后迟到响应、查看器导航及已有 Live 状态逻辑。Node 语法和 diff-check 通过。依用户此前要求由用户自行浏览器验收，用户反馈“可以了”；未提供逐项测试记录。未由助手访问真实图库，不作规模时延结论。

用户确认查看器 Live 标识显示可以，并授权提交推送。

## 缩略图收藏爱心跟进

普通浏览、搜索、地图、人物、地点、收藏、合集及回忆共用的收藏按钮从 2.5rem 缩小至 2rem，图标由星形改为空心爱心或已收藏红心；移除原已收藏勾选标记、圆形外框及背景，保留透明点击区域、名称、焦点及收藏操作。更新五个实际页面的公共资源版本。未改查看器工具栏收藏按钮或收藏数据行为。

`.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_photo_view_info_ui.py tests/unit/test_p4_ui_photos.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_p4_ui2_place_album_nav_a.py tests/unit/test_p4_ui_people_d.py tests/unit/test_search_text_mode_ui.py tests/integration/test_p4_favorites_ux_b.py --basetemp=.pytest-tmp/favorite-heart --junitxml=test-results/favorite-heart.xml`：48/48，exit 0。Node 语法和 diff-check 通过。按用户先前偏好由用户自行浏览器验收，视觉和点击手感待确认；未访问真实图库、未提交推送。

用户要求去除收藏爱心外框，现只显示爱心图标并保留透明点击区域；图标带轻微阴影以便在照片上识别。定向 JUnit `favorite-heart-no-frame.xml` 8/8、exit 0，实际视觉待用户确认。

用户反馈仍有圆圈：排查发现去框后样式版本未更新，可能命中旧缓存；通用按钮悬停样式也会添加底色。现更新五个入口的样式版本并覆盖悬停底色，定向 JUnit `favorite-heart-no-circle.xml` 20/20、exit 0；实际视觉待用户刷新确认。

用户确认浏览器效果可以，并授权提交推送；未提供逐项验收记录。
