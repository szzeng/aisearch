# P4-UI-PERSONAL-ALBUM-SIMPLIFY-C 报告

状态：**PENDING，验收及独立复核未完成**（2026-12-18）。前期 `7b43f1d` 已提交推送；本轮修复尚未提交，未访问真实图库。用户自行浏览器验收；本报告不把未验收项目视为通过。

## C01–C12

| 项目 | 状态 | 当前情况 |
|---|---|---|
| C01 | PENDING | 显示现有图库数量和最近任务状态；无法从多图库计数可靠推导去重照片、视频总数，明确显示无法确定，整体状态标未全面核验。浏览器待验。 |
| C02 | PENDING | 首次说明可手动展开；无图库或未配置活动模型且 Qwen 缺失时主动展开，保留模型状态。修复模型状态先返回、来源后返回时说明被收起的顺序问题；浏览器待验。 |
| C03 | PENDING | 添加入口、路径标签和提交按钮已统一文案，沿用原表单；交互待用户验收。 |
| C04 | PENDING | 复用既有刷新状态及身份匹配的图库进度：明确未完成时显示继续建库，未知或读取失败时显示状态刷新；不改调度。来源或任务状态未读到、刷新中及路径失败时不沿用过期结论；路径失败时重试路径。浏览器及独立审查待验。 |
| C05 | PENDING | 路径省略并提供悬停全文；完整紧凑布局及可访问性待验。 |
| C06 | PENDING | 技术覆盖明细折叠；模型可用性、索引异常、检查结果、失败与操作保留直接显示；交互待验。 |
| C07 | PENDING | 现有选项及来源说明默认折叠，删除提示未更改；需逐项核验。 |
| C08 | PENDING | 失效类型统计缺值显示无法确定，全库清理和保护数无法可靠推导故标无法确定；观察状态与来源异常提示直接显示，详细零位置数据留在诊断。分页及各状态待进一步定向验证。 |
| C09 | PENDING | 清理、确认和 30 天规则未改；紧凑布局及全部状态验证待完成。 |
| C10 | PENDING | 快速概览复用上次深度检查的索引、缩略图和缓存分类，详情折叠；不能准确算全量占用时显示无法确定，不主动深扫。浏览器待验。 |
| C11 | PENDING | 维护分区及预览门禁保留，部分文案统一；完整工具和状态待核验。 |
| C12 | PENDING | 原备份控件和范围说明保留；紧凑布局与安全验证待核验。 |

## 累计授权与保护项

A/B 实现与逐项证据以 [A 报告](P4-UI-PERSONAL-ALBUM-SIMPLIFY-A.md) 和 [B 报告](P4-UI-PERSONAL-ALBUM-SIMPLIFY-B.md) 为准；用户历史反馈仅覆盖其明确表示的范围，不能推断全部验收。以下均为 PENDING，未完成本轮逐项复核。

| 授权项 | 本轮状态与可复用证据 |
|---|---|
| A01 | PENDING：常驻说明移除；可信拍摄、文件和加入时间的完整说明放在时间轴排序旁帮助入口；浏览器待验。（复用 A 报告，未追加浏览器证据） |
| A02 | PENDING：常驻介绍移除，既有时间轴时间、年月与定位逻辑保留；浏览器待验。（复用 A 报告，未追加浏览器证据） |
| A03 | PENDING：浏览模式、图库、媒体、高级筛选和选择使用可换行工具栏；宽窄布局待验。（复用 A 报告，未追加浏览器证据） |
| A04 | PENDING：有效图库、媒体或高级条件时显示清除，清空后恢复默认；随机浏览保持原模式并重新取批；年月快捷条件沿原时间轴控件管理，浏览器待验。（复用 A 报告，未追加浏览器证据） |
| A05 | PENDING：排序标签视觉隐藏，保留下拉框和无障碍名称，排序选项未改；浏览器待验。（复用 A 报告，未追加浏览器证据） |
| A06 | PENDING：数量输入移入数量菜单，按钮改为换一批；范围与原有算法未改；浏览器待验。（复用 A 报告，未追加浏览器证据） |
| A07 | PENDING：常用卡片信息行使用一致行距和左对齐，保留现有省略及委托悬停提示；不同入口视觉一致性待用户检查。（复用 A 报告，未追加浏览器证据） |
| A08 | PENDING：搜索、随机、地点等可信时间省略前缀，随机及时间轴到秒，文件创建时间保留标识；其他状态提示保留；浏览器待验。（复用 A 报告，未追加浏览器证据） |
| A09 | PENDING：搜索和智能合集排名由常驻改为悬停/焦点显示，保留搜索匹配原因及原排序；视觉和键盘待验。（复用 A 报告，未追加浏览器证据） |
| A10 | PENDING：未收藏且已读取时悬停/焦点显示，触屏和已收藏常显；未就绪仍可见，沿用原图标和异步保护；实际设备待验。（复用 A 报告，未追加浏览器证据） |
| A11 | PENDING：查看器收藏、加入合集和关闭图标化，保留名称和标题，异步状态文字继续显示；视觉及键盘待验。（复用 A 报告，未追加浏览器证据） |
| A12 | PENDING：常规原图/缓存/缩放不显示重复状态；低清、离线及错误继续提示，真实离线与媒体场景待验。（复用 A 报告，未追加浏览器证据） |
| A13 | PENDING：文件完整路径下排列原文件、定位、复制按钮；路径来源校验和失败提示保留；浏览器待验。（复用 A 报告，未追加浏览器证据） |
| A14 | PENDING：OCR 默认显示数行并可展开收起，复制完整结果；默认 128 KiB 截断时，仅点击复制才请求完整受管产物，沿用 16 MiB 上限、身份复核和并发控制；浏览器待验。（复用 A 报告，未追加浏览器证据） |
| A15 | PENDING：查看器侧栏保留常用资料及技术字段、人物地点整理；依据 A 报告后续用户确认，查看器内点击完整详情后直接显示内容，不再增加二次折叠；浏览器覆盖未逐项确认。（复用 A 报告，未追加浏览器证据） |
| A16 | PENDING：详情在查看器内展开，点击后直接显示内容；复用当前详情响应及原技术字段，切图代次校验，展开不重载媒体；旧路由保留。快速切图、视频及返回有合成探针，实际交互待验。（复用 A 报告，未追加浏览器证据） |
| B01 | PENDING：常驻介绍和普通结果说明收入帮助；模型不可用、索引异常和不完整提示保留。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B02 | PENDING：图库管理高级维护按需加载搜索性能测试，沿用模型身份、标准测试和报告导出；索引状态仍在搜索。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B03 | PENDING：普通条件自动检索、400 ms 防抖、去重、取消/代次及草稿关键词隔离；上传图仅支持既有接口定义的筛选，详见限制。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B04 | PENDING：按用户后续决定，搜索页地点筛选已移除，通过搜索框输入地点；页大小仍在高级区。用户反馈搜索可以，未逐项说明覆盖。（复用 B 报告，未追加浏览器证据） |
| B05 | PENDING：下拉选择原候选顺序与拍摄时间顺序，不重跑模型；切换重置批量选择。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B06 | PENDING：统一保存入口保留已选、当前排名、全部条件结果及智能规则的已有合法操作、追加及凭据保护。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B07 | PENDING：仅显示有效高度匹配统计；缺失或未标定不虚构数量。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B08 | PENDING：合集介绍收入帮助。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B09 | PENDING：展开新建入口保留创建空合集和名称校验。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B10 | PENDING：普通/智能卡片统一布局，智能卡片使用可用的首位缓存封面，保留规则及数量；纯条件无缓存不虚构封面或数量。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B11 | PENDING：真实更新时间与异常状态展示，错误详情可展开；缓存并非实时性证明。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B12 | PENDING：移除常驻上限说明，保留截断和保存确认。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B13 | PENDING：普通合集和智能合集排序采用下拉，沿用各自原有范围。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B14 | PENDING：普通及智能管理操作收入更多；更新、排序、搜索和已排除保留。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B15 | PENDING：隐藏常驻介绍并保留往年今日、那年这个月。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B16 | PENDING：简化寻找中、加载更多提示，保留失败与未完成。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B17 | PENDING：保留组数及每组精选数，未标为总数。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B18 | PENDING：正常无结果、处理中、失败和预算未完成分别呈现。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B19 | PENDING：统一卡片布局并直接提供查看全部、保存精选；采用服务端范围及失效保护。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B20 | PENDING：移除人物常驻介绍，保留分类与整理入口。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B21 | PENDING：整理说明位于帮助；操作确认沿原路径。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B22 | PENDING：移除人物合集常驻介绍，保留入口。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B23 | PENDING：紧凑工具栏，移除重复排序说明。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B24 | PENDING：识别维护默认折叠；运行、暂停及失败控制在折叠区外，切换人物分类保留活动状态。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B25 | PENDING：人物列表批量提示仅模式中显示；相关操作与必要说明保留。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B26 | PENDING：待确认大于零显示；未知或失败显示重试，不当作零。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B27 | PENDING：分类、地名筛选和整理入口同行。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B28 | PENDING：一般整理说明收入帮助，操作保护保留。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B29 | PENDING：地点状态、父级/祖先 ID、每页条数收入高级筛选。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B30 | PENDING：新建所属地点与编辑对象按名称显式选择现有 ID，同名有类型、上级及 ID，有界分页及竞态保护。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B31 | PENDING：维护工具按需进入高级维护；运行、暂停、失败的状态/控制直接显示。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B32 | PENDING：建议加载、固定清单和批量选择紧凑排列，固定清单与提交协议保留。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B33 | PENDING：成功显示处理数量，详情折叠；失败或未提交直接提示并展开详情。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B34 | PENDING：各层级沿用统一地点卡片和信息；香港、澳门聚合逻辑未修改。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B35 | PENDING：图层下拉按服务展示支持项；持久化失败回退实际选择。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B36 | PENDING：齿轮入口保留无障碍名称和提示。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B37 | PENDING：下拉排序调用原顺序和刷新逻辑。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B38 | PENDING：精确地图范围和附近候选范围使用不同提示。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B39 | PENDING：准备期间显示进度，成功收起、异常保留提示，详情在设置；调度未改。 浏览器待验。（复用 B 报告，未追加浏览器证据） |
| B40 | PENDING：密钥申请入口收入帮助，服务、密钥操作、隐私及返回入口保留。 浏览器待验。（复用 B 报告，未追加浏览器证据） |

C01–C12 逐项见上表。K01–K16 在当前 diff 中未发现直接移除对应组件或入口；未完成浏览器逐项验证，均为 PENDING。

| 保护项 | 需核对内容 |
|---|---|
| K01 | 批量选择工具栏及反选 |
| K02 | 搜索结果匹配原因 |
| K03 | 时间未知 |
| K04 | 查看器右侧信息栏默认行为 |
| K05 | 查看器缩放工具栏 |
| K06 | 完整详情在查看器内展开及旧地址 |
| K07 | 搜索页当前模型 |
| K08 | 智能合集已排除入口 |
| K09 | 回忆查看全部及保存为合集 |
| K10 | 未命名人物及未识别人脸入口 |
| K11 | 人物详情管理按钮 |
| K12 | 已忽略人物及人脸入口 |
| K13 | 整理地点入口 |
| K14 | 地图返回地点相册入口 |
| K15 | 建库任务与统计明细原显示方式 |
| K16 | 图库管理整体分区 |

K15 建库任务与统计明细和 K16 管理整体分区未有意改动；其他保护项及文件路径、时间、时长、地图尺寸、筛选、恢复、历史和自适应布局仍需完整核对。

## CLI 和限制

- `node --check src/photo_search/web/app.js`、`git diff --check` 退出 0。
- 隔离合成测试：`tests/unit/test_p4_storage_ui.py`、`test_embedding_management_status.py`、`test_p4_embedding_check_ux.py`、`test_source_statistics_cache.py`、`tests/integration/test_p4_library_retention.py`、`test_p4_storage_ui.py`，95 passed、0 skipped，退出 0，JUnit `test-results/personal-album-c-3.xml`。
- 首轮 `personal-album-c-1.xml` 101 项中 6 失败：首次说明测试桩已按新行为修正并在第三轮通过；其余旧文案文件中有本次文案断言及既有静态断言问题。第二轮 `personal-album-c-2.xml` 96 项中 1 失败，旧测试要求的“当前图库没有找到照片”在 HEAD 的 app.js 中也不存在，未改写或视为通过。另有同文件其余 4 个旧断言失败，涉及旧资源版本和地点行为，未声称完成全文件验证。
- 复现：设置项目内 TEMP、TMP、UV_CACHE_DIR、PYTHONPATH 和 PHOTO_SEARCH_DATA_ROOT 后运行 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_storage_ui.py tests/unit/test_embedding_management_status.py tests/unit/test_p4_embedding_check_ux.py tests/unit/test_source_statistics_cache.py tests/integration/test_p4_library_retention.py tests/integration/test_p4_storage_ui.py --basetemp=.pytest-tmp\personal-album-c-reproduce --junitxml=test-results\personal-album-c-reproduce.xml --tb=short`。
- 无新请求、深扫或统计查询；未测真实浏览器、性能或规模。完整受影响面独立复核尚未完成；不能以实现者自检代替。未执行全仓，当前局部变更未触发依赖、迁移、广泛合流或发布全仓条件。

## 待完成

完成 C01–C12 未验的统计、状态、交互和必要安全验证；完成全 68 项及 K01–K16 的逐项核对、独立复核及用户宽窄窗口浏览器验收。不要据当前局部测试标记 PASS。

## 续做与定向验证（2026-12-17）

管理概况仅复用已有来源和刷新状态，来源失败、任务失败及未核验不显示正常；来源可能包含同一媒体，未相加推造总数。空间分类复用已有深扫记录，缺值和部分结果明确标示。模型卡片折叠覆盖明细，状态、失败和操作仍直接显示。首次使用说明在缺少活动模型且 Qwen 明确缺失时也主动展开，不新增持久状态或请求。未改变清理、备份、调度、模型切换或数据协议。

- 最新前端/状态与清理隔离组合 `test-results/personal-album-c-7.xml`：96 passed、0 skipped、退出 0；新增探针覆盖部分失败、读取失败、未知、深扫缺失和部分结果。复现命令在前文原组合前加 `tests/unit/test_personal_album_c_management.py`。
- 补充关联清理、备份、模型管理和来源详情：`test-results/personal-album-c-safety.xml`，66 passed、1 skipped、退出 0。跳过项是合成悬空符号链接的隔离恢复测试，Windows 返回 WinError 1314，未修改权限；此边界仍未验证。
- 过程中的 `personal-album-c-4.xml` 两项失败分别由模型按钮文案断言及首次说明测试预期引起，已调整探针并重跑；`personal-album-c-5.xml` 一项因测试桩缺少 document.getElementById，已修复并在最终组合关闭。其他旧文案文件的历史失败仍按前文记录。
- 命令：`.venv\Scripts\python.exe -m pytest -q tests/integration/test_p4_retention_associated_cleanup.py tests/integration/test_p4_05_backup_restore.py tests/unit/test_p4_05_backup_restore.py tests/unit/test_p4_embedding_management_fix.py tests/integration/test_p4_source_detail_stability.py --basetemp=.pytest-tmp\personal-album-c-safety --junitxml=test-results\personal-album-c-safety.xml --tb=short`，使用项目本地 TEMP/TMP 等环境。
- C04 不仅依据最近一次任务完成判断所有图库；利用既有身份匹配的来源进度，未知和错误显示刷新入口；用户触发刷新会复用既有统计读取，不启动文件扫描或建库。68 项与 K 项的完整逐项核查、独立审查及用户浏览器仍待完成。

## 最新验证与未决项

- `personal-album-c-10.xml`：127 项中 1 失败，旧集成断言仍要求已按本卡替换的按钮文字；保留原 XML。更新断言为新名称、保留入口和默认禁用检查后，`personal-album-c-12.xml`：127 passed、0 skipped、退出 0。其间加入来源进度过期/读取失败失效保护，最终受影响增量 `personal-album-c-13.xml`：23 passed、0 skipped、退出 0。两批有重叠，为组合证据，不称最终一次全套通过。`personal-album-c-8.xml` 的新增探针因 VM 参数未传入失败，修正后 `personal-album-c-9.xml` 22/22。
- 最终 Node 语法、受影响 Python 测试文件 Ruff 和 `git diff --check` 退出 0。C04 状态判断存在跨来源进度与失败边界，独立 DS-H 完整受影响面工程复核尚未完成；不能以自检替代。用户浏览器、A/B 历史未逐项确认部分及真实规模仍未验；符号链接边界按上述跳过记录保留。

最后增量将正在刷新或统计期间的来源进度视为未知；`personal-album-c-14.xml` 7 passed、0 skipped、退出 0，Node 语法和 diff-check 通过。与前述组合有重叠。

127 项组合复现（同前述本地环境变量）：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_personal_album_c_management.py tests/unit/test_p4_storage_ui.py tests/unit/test_embedding_management_status.py tests/unit/test_p4_embedding_check_ux.py tests/unit/test_source_statistics_cache.py tests/integration/test_p4_library_retention.py tests/integration/test_p4_storage_ui.py tests/integration/test_p4_02y_i_source_build.py tests/integration/test_p4_source_build_pause_face.py --basetemp=.pytest-tmp\personal-album-c-full-reproduce --junitxml=test-results\personal-album-c-full-reproduce.xml --tb=short`。

## 2026-12-18 续做

- 修复首次使用说明初始化的响应顺序：未配置活动模型且 Qwen 缺失时先展开，后到的已登记来源结果不再把它收起；保留用户可手动收起。建库状态读取失败或刷新中不再使用过期的来源进度判断是否有未完成任务；来源路径读取失败时，点击重试会重取路径并沿已有流程读取状态，不扫描照片目录。
- 管理界面统一“画面搜索索引”“新模型建库”等文案；来源统计缓存中的历史键仍保持兼容，展示时转换名称。未改变模型检查、清理资格、备份及任务调度。
- `personal-album-c-resume-2.xml`：127 项中 1 项失败，为来源统计显示文案变更后旧断言仍匹配原文；保留失败结果，更新显示文字断言后 `personal-album-c-resume-3.xml` 127 passed、0 skipped，退出 0。
- `personal-album-c-resume-safety.xml`：任务状态、关联清理及备份组合 61 passed、0 skipped，退出 0；此后重试入口小修的相关增量 `personal-album-c-resume-4.xml` 36 passed 和 `personal-album-c-resume-5.xml` 21 passed，均退出 0，批次有重叠。新增探针覆盖模型与来源响应顺序、状态失败、刷新中、路径失败和来源失败重试。所有回归为隔离数据；未复跑整个仓库。
- Node 语法、受影响 Python 测试 Ruff 和 diff-check 通过。复现主组合见上方 127 项命令；安全组合为 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_api_refresher_queue.py tests/unit/test_build_status_accuracy.py tests/integration/test_p4_retention_associated_cleanup.py tests/integration/test_p4_05_backup_restore.py tests/unit/test_p4_05_backup_restore.py --basetemp=.pytest-tmp\personal-album-c-resume-safety-reproduce --junitxml=test-results\personal-album-c-resume-safety-reproduce.xml --tb=short`，项目内环境变量同前。
- K01–K16 已以既有 A/B 报告、相关入口文本和 C 变更范围做静态交叉核对：未发现本次移除对应入口或改变指定层级；这不构成实际浏览器交互或完整独立审查。A01–A16、B01–B40 延用各自报告的实现和测试证据，不能将历史未逐项验收推定为 PASS。C01–C12 浏览器与任务状态边界仍待验证，C01 总媒体数量无可靠去重汇总，显示无法确定；空间与失效统计也不拼凑无法可靠汇总的数字。
- 原 1 项合成符号链接测试因 Windows 权限跳过仍未验证，未改权限。用户已指定独立 Sol 轻量复核替代 DS-H，复核修复与复看见下文。用户浏览器验收待完成，因此整个任务保持 PENDING。

## 用户指定独立 Sol 轻量复核与首次说明布局

用户指定独立 GPT-6.2 Sol / low 轻量复核替代 DS-H。审查者只读检查 C 任务提交及本轮改动、相关调用和测试，没有使用浏览器或真实图库；不声称 DS-H 全面工程审查。

发现并修复：重启后虽有有效来源统计缓存但缺少本会话建库进度时，复用已有批量统计接口补读一次，避免一直显示未知；接口没有返回进度时保留未知，避免反复自动请求。已处理且无适用资产的空阶段（NOT_STARTED、total=0）不再误报状态未知。模型状态读取失败时首次说明显示失败与重试提示。深度空间检查成功或锁忙时保留数据库和最近成功扫描明细；较晚返回的旧快速概览不能覆盖较新的深扫结果。审查者指出的单图库刷新疑点，经复看确认收尾会重绘，予以撤回。

用户反馈首次使用说明折叠后占位过大；已将收起态改为紧凑一行帮助入口，展开态保留完整内容。实际宽窄窗口外观和操作由用户浏览器验收。

CLI：受影响组合 `test-results/personal-album-c-review-7.xml` 29 passed、0 skipped、退出 0，覆盖缓存恢复、空阶段、模型读取失败、深扫成功/锁忙/快读后返回顺序及相关直接消费者；初次新增并发探针 `personal-album-c-review-4.xml` 因测试 VM 桩未传入变量失败，已修正并重测。复现：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_source_statistics_cache.py tests/unit/test_personal_album_c_management.py tests/unit/test_api_refresher_queue.py tests/unit/test_p4_embedding_check_ux.py tests/integration/test_p4_storage_ui.py --basetemp=.pytest-tmp\personal-album-c-review-reproduce --junitxml=test-results\personal-album-c-review-reproduce.xml --tb=short`，环境变量同前。浏览器、符号链接权限跳过和 A/B 未逐项验收仍待完成。

## 用户浏览器反馈（2026-12-18）

用户反馈“浏览器测试OK”，未逐项说明覆盖范围；本次反馈不能推断 A/B/C 每个条目、窄窗口、异常状态及之前跳过的符号链接场景均已验证。用户授权提交推送。

## 搜索模型卡片对齐跟进（2026-12-18）

用户指出模型卡片排列不齐并询问“开始建库”和“检查索引”的关系。卡片改用网格：名称与状态对齐，进度、失败和校验详情单独成行，建库、暂停/继续、检查、切换等按钮依原 DOM 顺序靠左排列；窄屏名称和状态换行。新增提示：未建索引时先建库，已有索引可以直接检查，检查合格后才可安排切换并在重启后生效。保留现有确认、切换和任务逻辑；未增加模型加载、索引检查或任何请求。

隔离 CLI：模型卡片、索引状态、切换及界面测试和模型接口 `test-results/personal-album-model-layout.xml`，52 passed、0 skipped；末次文案增量 `personal-album-model-layout-final.xml` 19 passed、0 skipped，均退出 0，两批有重叠。复现：设置项目本地 TEMP、TMP、UV_CACHE_DIR、PYTHONPATH 和 PHOTO_SEARCH_DATA_ROOT 后运行 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_embedding_check_ux.py tests/unit/test_embedding_management_status.py tests/unit/test_build_status_accuracy.py tests/unit/test_p4_ui_photos.py tests/integration/test_p4_embedding_provider_flow.py --basetemp=.pytest-tmp\model-layout-reproduce --junitxml=test-results\model-layout-reproduce.xml --tb=short`。本次仅调整静态 CSS 和说明，检查打包脚本未见针对该卡片内部布局或文案的专门冒烟契约，不触发完整打包。受影响文件 diff-check 通过；全工作区 diff-check 指出并行人物任务 `tests/integration/test_p3_person_operations.py:449` 的空行，本次未改动该文件。用户自行浏览器验收；实际宽窄窗口、按钮位置、焦点和流程尚未观察，PENDING。未触发全仓回归。

### 搜索模型管理折叠（用户追加授权）

用户表示搜索模型管理很少使用，明确要求默认折叠。模型管理改为原生 details：直接进入图库管理时默认收起，搜索页当前模型原有深链 `/?view=sources#search-model-panel` 会展开并定位到该区；手动展开继续显示同一组状态、任务、失败和控制。未修改模型请求、任务轮询、状态刷新及切换资格；不以折叠触发索引检查或建库。更新前端资源版本。

受影响模型、深链、界面和 API 组合 `test-results/personal-album-model-fold.xml`：55 passed、0 skipped，退出 0；新增探针验证默认关闭、非目标地址不展开及指定深链展开。Node 语法、相关测试 Ruff 和本次相关文件 diff-check 通过。复现：设置项目本地 TEMP/TMP、UV_CACHE_DIR、PYTHONPATH 和 PHOTO_SEARCH_DATA_ROOT，运行 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_personal_album_c_management.py tests/unit/test_p4_embedding_check_ux.py tests/unit/test_embedding_management_status.py tests/unit/test_p4_ui_photos.py tests/unit/test_build_status_accuracy.py tests/integration/test_p4_embedding_provider_flow.py --basetemp=.pytest-tmp\model-fold-reproduce --junitxml=test-results\model-fold-reproduce.xml --tb=short`。检查打包冒烟没有发现模型面板具体标签的专门契约，未执行完整打包。用户自行浏览器检查折叠、搜索页链接及宽窄布局，实际视觉和交互 PENDING。

用户反馈搜索模型管理折叠栏底色与其他区域不一致；该区域现复用同页管理面板的底色、边框、圆角和标题样式，沿用明暗主题变量。末次受影响定向 `test-results/personal-album-model-colour.xml`：20 passed、0 skipped、退出 0；浏览器实际底色与对齐由用户复验。

### 建库状态未知原因提示

用户反馈点击刷新后“建库状态尚未确认”仍显示。代码核对表明原实现将来源/任务状态未读取、某图库画面索引不可用或无法建立、识别阶段未确认/受阻/不可用等归为同一提示；静态检查无法判断用户实际命中哪一项。现复用当前页面已取数据直接提示具体图库和阶段及读取失败，最多显示前 5 项与余数，不新增请求、访问照片目录或更改继续建库判断。前端资源版本更新；用户仍需加载本次修改后的页面查看原因。

隔离定向 `test-results/personal-album-status-reasons.xml`：43 passed、0 skipped，退出 0；补充路径读取失败提示后增量 `personal-album-status-reasons-final.xml`：14 passed、0 skipped，退出 0，批次重叠。覆盖状态失败、图库名称、阶段不可用/受阻/未确认及原有恢复调用链；Node、Ruff 和受影响文件 diff-check 通过。未访问真实图库，不将合成测试当作用户实际状态；浏览器验证待用户完成。

用户稍候后反馈：13 个“进度尚未读到”变为 3 个图库的“人物识别状态未确认”，说明这次后来已拿到部分进度，但无法仅凭反馈确认首次未读到的具体原因。前端现单独显示批量读取中、读取失败；人物等阶段分别展示尚未开始、尚未完成、不可用或受阻，不将其合并为同一句。状态判断与任务机制未改，无新增定时器、文件访问或全库查询。

`test-results/personal-album-status-progress.xml`：43 passed、0 skipped、退出 0，覆盖读取中/失败和具体阶段及来源恢复链。测试命令同前述原因提示组合，更换 basetemp 与 JUnit 路径。用户三图库的实际原始阶段未读取，浏览器最终提示待用户复验。

用户提供最近一次同步结果：13/13 图库扫描完成，6153 个文件位置按已有规则判断未变化并跳过内容校验；任务最终 PARTIAL_FAILED。扫描结果不包含失败增强阶段，不能据此确认是否由人物识别引起，也不能将“跳过校验”说成重新读取内容验证。已利用状态响应现成的 failed_stages 和阶段原因直接展示未完成或失败阶段，不新增读取和任务。

发现前次前端资源版本修改未命中已有 `random-status-1` 后缀，浏览器可能继续使用旧脚本；现保留原版本后缀并追加 `model-status-1`，增加资源版本断言。隔离 `test-results/personal-album-status-failures.xml`：43 passed、0 skipped、退出 0；Node 和受影响文件 diff-check 待最终核验。用户实际失败阶段及浏览器效果待其刷新页面确认，不要求重复扫描。

## 两步检查建库（用户确认）

用户选择分两步：保留“检查建库状态”，用户点击后复用现有任务状态和图库进度读取；读取完成且当前进度确认有待处理工作时才显示“继续建库”，仍需用户点击才启动。无待处理项显示检查结果；读取中、失败、不可用或未能判断时保留提示和重试，不以旧快照或失败终态冒充当前待处理工作。新图库原“开始建库”入口及同步入口保留。没有新建后台任务、定时器、模型加载或新的全库查询；手动检查沿用原有单次批量进度读取。

独立 GPT-6.2 Sol / low 轻量复核发现历史任务失败但当前已完成或索引不可用时仍可能误显示继续按钮；已改为依据当前进度，新增对应探针，同一审查者复看未发现该修复面的新确定阻塞。此为用户此前指定的轻量复核，不冒称 DS-H 全面工程审查。

首轮 `test-results/personal-album-check-then-build.xml` 72 项中 3 失败，为两步交互和资源版本变更后的旧测试期望；保留失败记录，更新断言保留原队列操作及新默认行为后 `personal-album-check-then-build-2.xml` 72 passed。复核修复后 `personal-album-check-then-build-3.xml` 72 passed；最后新增“历史失败 + 索引不可用”断言后 `personal-album-check-then-build-4.xml` 28 passed，均 0 skipped、退出 0；批次重叠，为组合证据。Node 语法、受影响 Python 测试 Ruff、相关文件 diff-check 通过。测试在隔离数据运行，不证明真实图库或浏览器表现。

复现：设置项目内 TEMP、TMP、UV_CACHE_DIR、PYTHONPATH、PHOTO_SEARCH_DATA_ROOT 后运行 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_personal_album_c_management.py tests/unit/test_source_statistics_cache.py tests/unit/test_api_refresher_queue.py tests/unit/test_build_status_accuracy.py tests/integration/test_p4_source_detail_stability.py tests/integration/test_p4_02y_i_source_build.py --basetemp=.pytest-tmp\personal-album-check-then-build-reproduce --junitxml=test-results\personal-album-check-then-build-reproduce.xml --tb=short`。未改 API、包资源清单或烟测契约，检查打包脚本未发现对此按钮 ID 的专门断言，不执行全量打包。用户自行浏览器检查；检查时间、无法判断场景和三个人物阶段的实际状态仍待确认。

## 更新远端后的验证

按用户要求先将 `origin/master` 的 `0e85089` 快进合入（图标与主题文档及资源），再恢复本任务改动；状态文档自动合并，未产生冲突。更新后增量 `test-results/personal-album-after-update.xml`：28 passed、0 skipped、退出 0；与前述证据重叠。用户授权提交推送；本轮两步检查和模型卡布局的浏览器验证尚未逐项确认。

## 仅对检查出需要继续的图库建库

全局“继续建库”根据最近一次检查中明确有画面索引或识别阶段待处理的图库，提交非空来源 ID；已完成来源不在本次检查结果中时不纳入请求。识别阶段 PENDING 或有内容但 NOT_STARTED 视作待处理，UNAVAILABLE/BLOCKED 等保留原因，不强行归为完成。超过 64 来源按原接口上限分批排队；响应丢失时停止后续提交并保留单独提示，让用户核对已提交状态。来源列表/路径变化时停止后续批次。沿用后端现有构建、扫描及排队机制，没有新增全库统计、定时器或自动建库。

独立 GPT-6.2 Sol / low 轻量复核指出：检查结果不是事务性快照，其他窗口、CLI 或前一批在任务实际开工前改变进度时，已排队来源可能已不再需要建库但仍会被扫描；当前仅按最近检查结果限定范围，未实现服务端开工前复核，不能保证并发下绝不重复扫描。该点保留为 PENDING。复核同时发现分批错误提示可能被轮询覆盖、待处理文案和状态冲突，已改为独立提示并修正，审查者复看直接修复面无新确定问题。轻量复核不声称 DS-H 完整受影响面审核。

隔离组合 `test-results/personal-album-scoped-build-5.xml` 73 passed、0 skipped，退出 0；最后修正文案后和新增真实隔离 HTTP 范围回归 `personal-album-scoped-build-6.xml` 5 passed，0 skipped，退出 0；两批重叠，不能称最终一次完整组合。后者验证显式来源 [1,3] 建库不会扫描未选择来源 2；前端探针覆盖空范围、混合状态、64 项分批、失败停止、来源身份变化和任务状态失效。未测真实图库与浏览器。

复现：项目内设置 TEMP、TMP、UV_CACHE_DIR、PYTHONPATH 和 PHOTO_SEARCH_DATA_ROOT，运行 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_personal_album_c_management.py tests/unit/test_source_statistics_cache.py tests/unit/test_api_refresher_queue.py tests/unit/test_build_status_accuracy.py tests/integration/test_p4_02y_i_source_build.py tests/integration/test_p4_source_detail_stability.py --basetemp=.pytest-tmp\scoped-build-reproduce --junitxml=test-results\scoped-build-reproduce.xml --tb=short`。前端资源缓存版本保留了并行回忆时间轴改动并追加 scoped-build 标识；当前工作区包括另一未提交任务，不能将其测试证据归给本任务。

用户反馈本次限定图库继续建库“测试可以了”，未逐项说明覆盖；并发期间检查结果可能过期的限制仍未关闭。用户授权提交推送。

## 刷新统计仍提示可能过期（用户反馈）

单图库统计读取成功时，若建库/同步进行中、任务请求结果尚未确认或任务状态尚未读到，现有代码有意保留 stale；原文案不展示是哪种情况。本次不访问真实图库，无法断言用户实际卡在哪一项。显示上追加当前等待原因（任务进行/确认、状态失败/未读取、统计更新/失败或尚未重新更新），保留原统计值和过期标记；并补充任务状态读取失败时也不能把单图库新响应标为可信的保护。未增加请求、定时器、扫描或模型工作。

首轮 `test-results/source-stale-diagnosis-1.xml` 有 1 个新增测试失败：探针放在另一次尚未完成的人工模拟轮询之后，无法发出预期的恢复请求；将场景移到没有悬挂请求的位置后 `source-stale-diagnosis-2.xml` 44 passed、0 skipped、退出 0，覆盖失败、恢复与原有并发失效链，原 XML 保留。复现：设置项目本地 TEMP/TMP、UV_CACHE_DIR、PYTHONPATH 和 PHOTO_SEARCH_DATA_ROOT，运行 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_source_statistics_cache.py tests/unit/test_personal_album_c_management.py tests/unit/test_api_refresher_queue.py tests/unit/test_build_status_accuracy.py tests/integration/test_p4_source_detail_stability.py --basetemp=.pytest-tmp\source-stale-diagnosis-reproduce --junitxml=test-results\source-stale-diagnosis-reproduce.xml --tb=short`。用户浏览器与实际触发原因待验；并行回忆时间轴未提交改动保留。

用户此前指定的独立 Sol 轻量复核发现批量统计请求在任务状态读取失败后迟到时可能误标最新；现状态失败会使已有与在途统计失效，失败期间不启动新批量，状态恢复后沿用现有批量读取恢复。`test-results/source-stale-diagnosis-3.xml`：44 passed、0 skipped、退出 0，覆盖真实模拟 poll 失败、批量迟到、单图库读取及恢复；同一审查者复看直接修复链未发现确定阻塞。此为轻量复核，未访问真实图库、不替代浏览器或 DS-H 全面审查。

## 建库选项移除（2026-12-24）

用户要求移除“建库选项与来源说明”，以后使用原图裁脸，并说明没有旧图库。已删除面板；图库页面发起建库和同步均显式传 `face_profile=source_detail`，保留后端兼容接口，不主动触发任务。

验证：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_ui_photos.py -k "gallery_build_and_refresh or gallery_management_sections" --junitxml=test-results/face-profile-ui.xml --basetemp=.pytest-tmp/face-profile-ui`：2 项通过；`node --check src/photo_search/web/app.js` 和 `git diff --check` 通过。覆盖请求参数及界面结构；用户自行检查浏览器，实际视觉与操作待确认。未验证真实建库或规模性能；未独立复核。

用户反馈简单检查 OK，未逐项说明覆盖；授权提交推送。
