# P4-SOURCE-STATISTICS-OVERVIEW-A — 执行报告

状态：IMPLEMENTED / VALIDATION PENDING（2026-12-07）；基线 `7534998`，开工工作区干净。

图库卡片直接显示缓存中的资产及位置数、读取时间、语义数量与可搜索状态和五项增强任务状态；缺失字段显示未知。统计直接展示在卡片上，原明细折叠层已在后续调整中移除。打开页面经轻量列表、路径指纹恢复后，在确认任务不运行时，仅在快照缺失或过期时发一次 `/sources`；持久缓存完整且有效时不发完整统计查询。批量结果要求当前来源及路径身份全部匹配；失败保留旧数据。任务启动前持久标记全部快照过期，运行、终态、来源列表及手动读取之间用版本/epoch 防止迟到覆盖；终态读取所有来源，重复终态按 refresh_id 去重。历史快照没有写入权威明细，不参与建库按钮或搜索资格判断。手动刷新仍沿用原单来源队列。无后端、数据库、模型或扫描改动。

验证（退出码均为 0，JUnit 原件在 `test-results/`）：

- `python -m pytest -q tests/unit/test_source_statistics_cache.py tests/unit/test_api_refresher_queue.py tests/unit/test_refresh_pause.py --basetemp=.pytest-tmp/source-overview-final-r5 --junitxml=test-results/source-overview-final-r5.xml`：40/40。覆盖快照、初次批量、恢复、失败保留、失效期间旧响应、两图库终态更新与去重，以及原建库/暂停路径。
- 前端相关选择集 `test_api_frontend.py -k 'credential or gallery_management_loads_source_paths or source_paths_refresh or source_detail_requests or scoped_refresh_invalidates'`：14/14，`test-results/source-overview-frontend2.xml`；之后仅补了缺失语义状态显示未知。另有最终组合 41/41，`test-results/source-overview-final-combined.xml`，同样早于该文案保护。
- `node --check`（app、缓存模块及新增行为测试）和 `git diff --check`：通过，最终 diff 检查另行复核。

中间组合首次和第二次运行各有 2 个 Node 测试失败，原因是测试上下文未提供 `window`，守卫修复后原节点随上述组合通过；原 XML 保留。额外前端选择集的旧 `test_home_loads_rootless_summaries_and_source_scoped_browse` 断言旧标题失败；已通过 `git show HEAD:src/photo_search/web/index.html` 核实基线也无该标题，未改断言，未计为通过。该运行另有五项终态失效失败，已修正后在上述 14/14 关闭。

按用户“用CLI”要求未继续浏览器验收；真实页面、窄屏、实际按钮交互、意外关闭及真实建库端到端仍 PENDING。用户指定独立 Terra High 替代 DS-H 完整受影响面复核，结果见下。未运行全仓、真实图库、GPU 或规模压力测试；不声称容量或延迟保证。无提交、推送或发布。

## 独立 Terra High 复核与修复（2026-12-07）

用户指定独立 Terra High 全受影响面复核；审查覆盖完整产品和测试变更、缓存身份、来源 API 与操作状态隔离。初审指出快速终态未刷新浏览状态、首次状态读取失败不重试、启动期间手动读取可能错误清除 stale，以及 POST 响应丢失后旧在途轮询/后续状态失败导致恢复停滞；均已修复。接受或无法确认的启动持续保守失效，复用现有轮询重试，状态未核实期间阻止批量清除 stale，手动读取亦保留 stale；并发 POST 用未决计数避免提早解除保护。独立复看无剩余 P0–P3；新增并发测试进一步隔离验证。

最终定向 JUnit：`test-results/source-overview-review6.xml` 40/40；相关前端选择集 `test-results/source-overview-review-frontend.xml` 14/14，实际退出码 0。中间 `review2` 有一个旧 Node 测试上下文缺少计时器失败，已补充计时器桩，后续复跑通过，原 XML 保留。Node 语法及 diff-check 通过。合成测试模拟部分页面函数；实际浏览器、窄屏、真实关闭恢复和建库端到端仍 PENDING，不标整卡 PASS。

## 卡片操作简化（2026-12-07）

用户要求移除重复的「任务与统计明细」下拉，保留「更多操作」。现在卡片直接展示原总览，更多操作直接位于卡片中，保留完整校验扫描和删除来源；建库/补齐入口位于卡片上方；展开或收起不请求统计，卡片重绘后保留展开状态。手动统计仍走原队列，历史快照不决定操作资格。

CLI：`tests/unit/test_source_statistics_cache.py tests/unit/test_api_refresher_queue.py tests/unit/test_refresh_pause.py` 40/40（`test-results/source-actions-final.xml`）；相关前端选择集 41/41（`test-results/source-overview-actions-final.xml`，随后仅加强展开状态断言，已在 40/40 中复测）。Node 语法与 diff-check 通过。按用户此前要求使用 CLI，实际视觉、窄屏和点击验收仍 PENDING；之前 Terra High 复核不覆盖本次布局改动，本次独立展示面复核 PENDING。

## 操作去重与时间格式（2026-12-07）

用户指出两处建库/补齐重复，两者原本均调用同一 `refreshLibrary(..., "build")`。卡片上方入口保留且在已完成状态仍可用，更多操作移除重复入口；完整校验扫描和删除来源保持不变。历史快照的读取时间用现有本地日期时间格式显示至秒；持久化时间和失效语义不变，无法解析时显示未知。

CLI 定向 JUnit `test-results/source-actions-time-final.xml` 40/40，覆盖操作入口去重、已完成状态仍可补齐、展开及统计流程和时间显示；相关前端 `test-results/source-actions-time-front.xml` 14/14；退出码 0。Node 语法及 diff-check 通过。实际浏览器、窄屏与本次追加改动的独立展示面复核仍 PENDING。

## 首次使用提示及手动统计（2026-12-07）

用户要求平时隐藏「新电脑首次使用」：以已成功读取到的图库来源数作为首次设置的可用判据，无来源时显示，登记任一图库后隐藏，不再因可选模型缺失或当前模型不同而常驻；来源读取失败时不误判为首次使用。删除全部来源后会再次显示。模型准备状态仍由原状态读取提供，无新持久标记或查询。

确认手动「刷新统计」仅请求所选来源的现有明细，成功后更新该来源的缓存及卡片资产、语义、增强状态和读取时间；失败保留旧快照并提示重试。测试追加断言实际卡片文案变化及首次提示显示条件。

CLI JUnit `test-results/source-first-use-final.xml` 40/40；相关前端 `test-results/source-first-use-front.xml` 14/14（最后仅增加来源读取失败时同步隐藏提示的调用），退出码 0；Node 语法、diff-check 通过。用户要求 CLI，实际浏览器和追加改动独立展示面审查仍 PENDING。

## 追加修改独立 Terra High 复核（2026-12-07）

用户指定独立 Terra High 复核追加的卡片布局、操作去重、时间格式、首次提示与手动刷新。首轮指出统计重绘可能丢失改名输入或待处理 PATCH 反馈（P2），以及更多操作的异步 toggle 与重绘竞争导致意外收起（P3）。已修复同一来源对象的统计重绘：保留改名表单、请求与反馈，尝试恢复焦点和选区；重绘前同步记录更多操作展开状态，拒绝旧节点迟到事件。Node 测试覆盖批量和单项统计期间编辑、PATCH 成功/失败、重试及迟到 toggle。

复看确认仍有 **P2 未关闭**：既有 `loadSources()` 成功会替换来源对象，例如建库终态触发列表重载；这时未保存的改名可能丢失，在途 PATCH 失败提示可能落在已移除表单。该列表重载行为在基线已存在，不能声称本次新引入；本次统计重绘修复不覆盖。曾尝试整体延后列表更新，但独立复核指出其阻塞来源增删显示及路径状态，已撤回。没有新增其他 P0–P3。真实浏览器焦点、选区、窄屏和端到端仍 PENDING，本卡不标 PASS。

最终 CLI JUnit `test-results/source-followup-final.xml` 41/41，`test-results/source-followup-front-final.xml` 14/14；Node 语法与 diff-check 通过。中间 `source-followup-front1.xml` 7 项失败源于尝试方案在旧测试桩缺少 sourcesList 的上下文访问失败，随尝试方案撤回，最终原节点通过；原报告保留。

2026-12-07：用户确认该列表重载与改名交错场景较少，暂不扩展修复，作为已知 P2 记录。该项仍未解决，不改变浏览器验收和整卡 PENDING 状态。当前可在进行建库或同步前先保存或取消改名，以减少触发机会。

2026-12-07 用户随后授权本次改动提交并推送；既有低频改名 P2 暂缓及浏览器待验状态不变。

## 建库进度的图库范围（2026-12-07）

建库运行时显示实时任务范围：单个或多个指定来源显示名称（超过三个时显示前三个及总数），全部来源显示“全部图库”，无法识别时显示未知或图库编号。不根据序号猜测当前扫描的实际来源；共享阶段不虚称当前处理单个来源。复用已有来源列表与轮询，不新增请求。用户明确要求不验证，本次 Node、测试、diff-check 与实际浏览器均未运行；本次改动及独立审查 PENDING。

## 当前扫描图库（2026-12-07）

用户要求补充准确名称：扫描每个来源时，实时 activity 直接携带 source_id，页面使用已加载的来源名称；来源未解析时显示编号。扫描切换及共享媒体准备阶段更新 activity，共享阶段不显示单个图库。已有任务范围仍显示；不按来源序号猜测身份，无新 API、数据库、后台任务或请求。状态字段为可选附加内存字段。按用户要求未运行测试、语法、diff 或浏览器；多来源、失败、暂停和共享阶段、独立 DS-H 全受影响面复核均 PENDING。

## 用户反馈进度未见后的复查（2026-12-07）

原「建库范围」处于进度框外且整个进度区位于图库列表之后；「当前扫描图库」仅在扫描阶段显示，转入共享处理后消失。尚不能确定用户未看到的现场原因，亦未核实其运行版本。现在将进度区移动到图库列表前，并将任务范围放入运行进度区；扫描阶段继续以实时 activity.source_id 显示当前名称，其他阶段只显示范围，避免错误归属。

隔离合成两个图库的实际刷新执行中，扫描开始时依次记录正确来源 ID，API 模型保留 activity 字段，完成后的共享阶段不保留单来源 ID；前端定向测试覆盖当前名称、未知来源编号、全部/多图库范围及共享阶段。`pytest -q tests/unit/test_api_refresher_queue.py tests/unit/test_refresh_progress_state.py tests/unit/test_refresh_pause.py tests/integration/test_p4_02y_library_refresh.py::test_multi_source_scan_publishes_current_source_identity --basetemp=.pytest-tmp/refresh-source-review --junitxml=test-results/refresh-source-review.xml`：40/40，退出 0。Node 语法、受影响 Ruff、进度区 HTML 顺序和 diff-check 通过。按用户此前 CLI 偏好，实际浏览器、焦点/窄屏、实际运行版本及独立 DS-H 受影响面复核仍 PENDING，不标整体 PASS；未使用真实图库、模型或 GPU。
