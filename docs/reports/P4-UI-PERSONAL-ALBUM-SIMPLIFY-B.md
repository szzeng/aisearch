# P4-UI-PERSONAL-ALBUM-SIMPLIFY-B 报告

状态：**IMPLEMENTED / USER CHECKED / ACCEPTANCE PARTIAL**（2026-12-17）；基线 `4674005`。未访问真实图库。按用户要求浏览器验收由用户完成，搜索反馈可以但未逐项说明；其余浏览器验收待完成。用户指定独立 Sol 低推理轻度受影响面复核替代 DS-H，复核及修复复看已完成。用户接受图搜图现有筛选限制并授权提交推送；待验项目不标 PASS。

## B01–B40

| 项目 | 状态 | 实现及待验 |
| --- | --- | --- |
| B01 | PENDING | 常驻介绍和普通结果说明收入帮助；模型不可用、索引异常和不完整提示保留。 浏览器待验。 |
| B02 | PENDING | 图库管理高级维护按需加载搜索性能测试，沿用模型身份、标准测试和报告导出；索引状态仍在搜索。 浏览器待验。 |
| B03 | PENDING | 普通条件自动检索、400 ms 防抖、去重、取消/代次及草稿关键词隔离；上传图仅支持既有接口定义的筛选，详见限制。 浏览器待验。 |
| B04 | PENDING | 按用户后续决定，搜索页地点筛选已移除，通过搜索框输入地点；页大小仍在高级区。用户反馈搜索可以，未逐项说明覆盖。 |
| B05 | PENDING | 下拉选择原候选顺序与拍摄时间顺序，不重跑模型；切换重置批量选择。 浏览器待验。 |
| B06 | PENDING | 统一保存入口保留已选、当前排名、全部条件结果及智能规则的已有合法操作、追加及凭据保护。 浏览器待验。 |
| B07 | PENDING | 仅显示有效高度匹配统计；缺失或未标定不虚构数量。 浏览器待验。 |
| B08 | PENDING | 合集介绍收入帮助。 浏览器待验。 |
| B09 | PENDING | 展开新建入口保留创建空合集和名称校验。 浏览器待验。 |
| B10 | PENDING | 普通/智能卡片统一布局，智能卡片使用可用的首位缓存封面，保留规则及数量；纯条件无缓存不虚构封面或数量。 浏览器待验。 |
| B11 | PENDING | 真实更新时间与异常状态展示，错误详情可展开；缓存并非实时性证明。 浏览器待验。 |
| B12 | PENDING | 移除常驻上限说明，保留截断和保存确认。 浏览器待验。 |
| B13 | PENDING | 普通合集和智能合集排序采用下拉，沿用各自原有范围。 浏览器待验。 |
| B14 | PENDING | 普通及智能管理操作收入更多；更新、排序、搜索和已排除保留。 浏览器待验。 |
| B15 | PENDING | 隐藏常驻介绍并保留往年今日、那年这个月。 浏览器待验。 |
| B16 | PENDING | 简化寻找中、加载更多提示，保留失败与未完成。 浏览器待验。 |
| B17 | PENDING | 保留组数及每组精选数，未标为总数。 浏览器待验。 |
| B18 | PENDING | 正常无结果、处理中、失败和预算未完成分别呈现。 浏览器待验。 |
| B19 | PENDING | 统一卡片布局并直接提供查看全部、保存精选；采用服务端范围及失效保护。 浏览器待验。 |
| B20 | PENDING | 移除人物常驻介绍，保留分类与整理入口。 浏览器待验。 |
| B21 | PENDING | 整理说明位于帮助；操作确认沿原路径。 浏览器待验。 |
| B22 | PENDING | 移除人物合集常驻介绍，保留入口。 浏览器待验。 |
| B23 | PENDING | 紧凑工具栏，移除重复排序说明。 浏览器待验。 |
| B24 | PENDING | 识别维护默认折叠；运行、暂停及失败控制在折叠区外，切换人物分类保留活动状态。 浏览器待验。 |
| B25 | PENDING | 人物列表批量提示仅模式中显示；相关操作与必要说明保留。 浏览器待验。 |
| B26 | PENDING | 待确认大于零显示；未知或失败显示重试，不当作零。 浏览器待验。 |
| B27 | PENDING | 分类、地名筛选和整理入口同行。 浏览器待验。 |
| B28 | PENDING | 一般整理说明收入帮助，操作保护保留。 浏览器待验。 |
| B29 | PENDING | 地点状态、父级/祖先 ID、每页条数收入高级筛选。 浏览器待验。 |
| B30 | PENDING | 新建所属地点与编辑对象按名称显式选择现有 ID，同名有类型、上级及 ID，有界分页及竞态保护。 浏览器待验。 |
| B31 | PENDING | 维护工具按需进入高级维护；运行、暂停、失败的状态/控制直接显示。 浏览器待验。 |
| B32 | PENDING | 建议加载、固定清单和批量选择紧凑排列，固定清单与提交协议保留。 浏览器待验。 |
| B33 | PENDING | 成功显示处理数量，详情折叠；失败或未提交直接提示并展开详情。 浏览器待验。 |
| B34 | PENDING | 各层级沿用统一地点卡片和信息；香港、澳门聚合逻辑未修改。 浏览器待验。 |
| B35 | PENDING | 图层下拉按服务展示支持项；持久化失败回退实际选择。 浏览器待验。 |
| B36 | PENDING | 齿轮入口保留无障碍名称和提示。 浏览器待验。 |
| B37 | PENDING | 下拉排序调用原顺序和刷新逻辑。 浏览器待验。 |
| B38 | PENDING | 精确地图范围和附近候选范围使用不同提示。 浏览器待验。 |
| B39 | PENDING | 准备期间显示进度，成功收起、异常保留提示，详情在设置；调度未改。 浏览器待验。 |
| B40 | PENDING | 密钥申请入口收入帮助，服务、密钥操作、隐私及返回入口保留。 浏览器待验。 |

## 搜索状态、性能与限制

自动筛选以最近正式提交的关键词为依据，未提交文本有提示；筛选变化立即作废旧结果、选择、游标与保存凭据，防抖后进行权威范围检索。旧搜索或旧保存响应不能覆盖新状态；清除、结果排序及保存范围仍需用户实际交互验收。搜索历史只在正式关键词提交时记录。

模型代理仅缓存最后一个已校验向量，以代理实例、内容、模型配置、空间、维度和世代等绑定，命中仍受资源门及现用代理检查；候选与范围每次重新检索。上传图每次仍验证原始文件及摘要。合成 HTTP 测试分别确认同一关键词和同一图片的三次范围变更各编码一次、更换输入再编码，范围与未筛选结果一致；前端探针检查防抖、请求次数、竞态、无效日期、草稿及保存身份。并发首次缓存未命中可能各自编码；取消浏览器请求不保证服务端已开始的工作停止。未用真实 GPU、机械硬盘、大图库或端到端计时，不宣称延迟保证。诊断请求仍真实编码。

**图搜图能力边界**：原 `/search/image` 不支持人物、拍摄时间、收藏及固定相册范围；图库内参考照片 `/search/by-asset` 也保持原有筛选限制。界面明确阻止不支持的条件，不会静默执行或把旧 Top-K 当全范围结果。用户确认不再扩展这些筛选能力，相关限制继续保留。

智能合集封面只取当前缓存 rank 1，排除及规则失效不显示；列表单次 SQL 按页至多 50 次索引定位，EXPLAIN 及定向测试核对。纯条件无缓存不读取全库生成封面。回忆卡片直接操作复用既有 preview 任务与精选上限，范围以服务端为准，路由与修订变化撤销后续保存。

## 验证

- `test-results/personal-album-b-affected-r2.xml`：497 passed、0 skipped、退出 0，覆盖模型资源门、搜索 API/图片、搜索意图、合集、回忆、人物、地点与地图；其后受影响界面增量 `personal-album-b-final-inc.xml` 130 passed、0 skipped、退出 0，图片请求与草稿文件增量 `personal-album-b-upload-ui.xml` 4 passed。批次有重叠，属于组合证据，不称最终一次全量通过。
- 上述组合后有独立复核修复，见下文增量证据；这些合成测试不能替代实际 UI 或真实模型。JavaScript 语法、受影响 Python Ruff 与 `git diff --check` 通过。未执行全仓回归：无广泛合流、依赖/运行环境、迁移语义或正式发行触发。
- 原组合 `personal-album-b-affected-final.xml` 486 passed、2 failed：位置投影旧断言和回忆空态旧文案断言；按现有可选位置字段及新文案更新断言后，`personal-album-b-failed-retest.xml` 65/65，后续组合 497/497。历史缓存测试 `personal-album-b-cache1.xml` 中重复编码旧期望已改为单次编码；图片缓存首次新探针因人工归属后向量尚待确认，按现有发布协议确认后 `personal-album-b-imagecache2.xml` 60/60。初始地图/搜索/地点探针及资源版本失败记录保留在同名前缀 XML，不把失败运行称通过。
- `test_api_frontend.py` 当前 `personal-album-b-api-current.xml` 96 passed、14 failed；对 `git archive HEAD` 的隔离原始网页和原始测试 `personal-album-b-api-head.xml` 同为 96 passed、相同 14 节点失败，属于既有静态断言基线；本次引入的旧签名、上传及文案断言差异已关闭。

复现受影响集合：设置项目内 TEMP、TMP、PHOTO_SEARCH_DATA_ROOT、PYTHONPATH、UV_CACHE_DIR 后运行：

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/unit/test_api_adapter_initialization.py tests/unit/test_p2_search_sessions.py tests/unit/test_p2_search_upload.py tests/unit/test_p2_search_contracts.py tests/unit/test_worker_query_encoder_concurrency.py tests/unit/test_search_perf_diagnostics.py tests/unit/test_search_text_mode_ui.py tests/unit/test_p4_search_nl_ui.py tests/unit/test_search_place_nl_ui.py tests/unit/test_p4_search_similar_asset_ui.py tests/unit/test_personal_album_b_place_picker.py tests/unit/test_personal_album_b_review_summary.py tests/unit/test_personal_album_b_map_controls.py tests/unit/test_personal_album_b_memory_actions.py tests/unit/test_person_ux_simplify_ui.py tests/unit/test_person_detail_batch_ui.py tests/unit/test_p4_ui_people_d.py tests/unit/test_p4_person_collection_ui.py tests/unit/test_person_album_photo_caption_ui.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_p4_place_unified_ui.py tests/unit/test_p4_place_map_review_ui.py tests/unit/test_p4_place_cn_ui.py tests/unit/test_p4_map_virtual_grid.py tests/unit/test_p4_map_cluster_preview.py tests/unit/test_baidu_cell_paging.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_baidu_conversion_scheduler.py tests/unit/test_smart_collection_frontend.py tests/unit/test_photo_collections.py tests/unit/test_photo_smart_collections.py tests/unit/test_p4_photo_memories.py tests/unit/test_p4_ui_photos.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_p4_ui2_batch_select_unify.py tests/integration/test_p2_search_endpoint.py tests/integration/test_p2_search_image.py tests/integration/test_p2_search_channels.py tests/integration/test_p2_search_authority.py tests/integration/test_search_text_mode.py tests/integration/test_p4_search_collection.py --basetemp=.pytest-tmp\personal-album-b-reproduce3 --junitxml=test-results\personal-album-b-reproduce3.xml --tb=short
```

## 待验

用户反馈地点筛选对多个地点返回空结果。隔离合成 CN GPS 数据诊断 `test-results/place-gps-diagnose.xml`：3 张 GPS 照片在地点相册范围内全部命中，使用原搜索页地点 `place_ids` 则 0 命中；该诊断不能证明真实图库的唯一原因。用户随后决定取消搜索页地点筛选，通过搜索框输入地点：现已移除名称选择及高级地点控件，保留既有地点关键词识别和地点相册范围。旧搜索快照含原地点条件时提示重新搜索，不恢复旧结果与保存凭据。后端地点 API 原语义未改。CLI 与用户浏览器验证见下；未访问真实图库。

地点控件移除增量：`test-results/remove-place-filter.xml` 134/134、`remove-place-filter-save.xml` 82/82、更新旧快照探针后的 `remove-place-final.xml` 88/88，均退出 0、无跳过，批次有重叠。覆盖搜索框地点意图、其他条件、搜索分页、旧快照和普通/智能合集保存；仅合成数据，不代表真实图库或浏览器验收。Node 语法和 `git diff --check` 通过。

用户反馈“搜索可以了”（未逐项说明覆盖），并要求移除搜索方式下方说明文案；该文案及无效关联属性已移除，`test-results/search-remove-hint.xml` 4/4、退出 0。文案移除后的浏览器效果由用户确认。

用户询问两条残留提示：轻量能力接口读取成功时曾无条件显示模型状态不可用，不能证明实际模型故障；地点待确认说明对应已移除的地点筛选。现移除这两处提示，保留实际模型异常及搜索失败的既有处理。`test-results/search-remove-stale-notices.xml` 88/88、退出 0；实际浏览器待用户确认。

独立 Sol 轻量复核指出切换历史时批量选择可能残留、旧快照表单与实际请求可能不一致；已清除旧选择和排序入口，同时检查快照的表单、实际请求及响应筛选。复看确认问题关闭，未发现新的确定问题；复看未运行测试。增量 `test-results/remove-place-review.xml` 134/134，响应字段专属探针 `remove-place-echo.xml` 4/4，均退出 0、无跳过，与前述测试有重叠。

用户浏览器：搜索三种方式与纯筛选、未提交关键词、快速切换/清除/分页/排序、普通及智能合集保存范围；普通与智能合集、回忆卡片快捷操作；人物维护活动控制及未知计数；地点同名选择、整理与维护状态；百度和 MapLibre 图层、排序、地图返回、宽窄窗口。搜索性能测试内嵌、地图服务和浏览器原生交互均未实测。

用户已指定独立 Sol 轻度复核替代 DS-H；该复核不声称 DS-H 完整工程审查。真实浏览器、地图服务、GPU、大图库和独立故障注入仍未验。

## 独立 Sol 轻度复核与修复（2026-12-17）

用户明确指定独立 `gpt-6.2-sol / low` 轻度受影响面复核替代 DS-H。审查者只读检查改动、相关调用及 JUnit，未独立执行测试、访问真实图库或操作浏览器；复核后续修复时先指出旧快照强匹配计数边界，最终复看确认渲染守卫及缺失 count 的快照测试已关闭。该审查不是 DS-H 全面工程审查。

- 自动筛选后立即浏览器后退：进入不同历史项先取消计时器和旧请求、使指纹失效，避免旧查询覆盖返回结果。
- 清除筛选：同时清除已识别的时间、人物、地点、来源及合集条件，保留已提交关键词、固定搜索范围与未提交草稿。前端探针和真实隔离 API 的人物/时间计划回归验证。
- 图搜图：在实际图片请求处拒绝不支持的人物及拍摄时间条件；图片请求及重试不会把关键词草稿写入已提交搜索。原有图搜图筛选限制本身仍存在。
- 地点：选择器取消逐父级祖先子树展开；`GET /places?include_parent_names=true` 仅按当前页父级 ID 做一条有界精确查询，已有响应默认不增加字段；新增同会话保护的 `GET /places/{place_id}` 复用现有精确地点读取供编辑重载。测试覆盖上级 ID 大于子级、身份、无会话拒绝和缺失地点；未访问真实数据。
- 旧搜索快照：即使保存的旧 `confirmedSearch` 缺少数量，两个排序状态也不会显示虚假高度匹配数字。

修复后 `test-results/personal-album-b-review-affected.xml` **146 passed、0 skipped、退出 0**，覆盖地点 API、目录及搜索调用链、搜索历史/状态和诊断；其后针对旧快照 `personal-album-b-review-oldstats.xml` **4 passed**。`personal-album-b-review-place-api.xml` 10/10 和 `personal-album-b-review-cleared.xml` 5/5 与前述测试有重叠。`personal-album-b-review-image.xml` 首次新增测试误用正则匹配非 Error 拒绝对象而失败，保留 XML；断言改为检查实际 code 和 message 后 `personal-album-b-review-image2.xml` 6/6。Ruff、JS 语法和 diff-check 通过。未运行全仓回归；原 14 条 HEAD 同节点静态失败和其他先前失败记录见上文。
