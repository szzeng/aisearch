# P4-UI-PHOTO-BROWSE-UNIFIED-FOLLOWUP-A

状态：IMPLEMENTED / VALIDATION PENDING。基线 `a58a33e`；未提交、未推送，未访问真实图库。

普通列表使用 PhotoWindow、可选兼容扩展的 `/assets` 双向 keyset 和按页时间/位置投影，保留三种排序与筛选；查看器复用窗口邻页导航和返回。搜索时间模式复用冻结会话及排名投影，保留视频字段，图片搜索复用查询身份校验；人物内搜索复用会话窗口快照，纯条件时间排序使用数据库权威范围。收藏、搜索、人物内搜索和智能合集时间排序接入公共窗口日期标题；时间轴压缩恢复合并相邻标题，正常历史定位及加载按钮隐藏。缩略图沿用原机制，无 schema、模型或随机浏览改动。

验证：`test-results/followup-final-r2.xml` 114/114；后续变更定向 SQL `followup-sql-r1.xml` 27/27、窗口及搜索增量 `followup-final-increment-r2.xml` 44/44，**结果有重叠，属增量证据**。之前扩大集 `followup-affected-r1.xml` 为 178 通过、1 失败；收藏清理预览同一失败在 `followup-baseline-fav-r3.xml` 复现。此前 12 个前端及 6 个人物夹具失败分别在 `followup-baseline-ui.xml` 和 `followup-baseline-person.xml` 复现。首次计划检查选取 SQL 失败，修正后 `followup-final-increment-r1.xml` 通过；首次条件范围测试误把无位置资产列入搜索权威范围，按现有 require_location 契约修正后 `followup-filter-scale-r2.xml` 通过。一次测试节点拼写错误及两次基线缺 fixture 的收集错误也保留在原始 JUnit。

测试使用项目 `.venv`、独立 `.pytest-tmp` 和 JUnit；主要入口为 `python -m pytest -q` 后跟上述 JUnit 对应的受影响测试文件。Ruff、五个受影响 JS 的 Node 语法和 diff-check 通过。560 项合成库的三种排序前/反向计划使用资产主键、加入时间或拍摄时间索引；每种续页对照 3 次约 0.7–1.5ms，属于本机小夹具观察，不是实库或容量承诺。条件搜索以 top_k 3 遍历 559 个有登记位置的权威成员；按页时间视图计划使用主键。未跑全仓、GPU、模型或打包测试。

复现增量示例（PowerShell，从仓库根目录，另选未使用的临时目录/XML）：

```powershell
$env:PYTHONPATH="$PWD;$PWD\src"
.\.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_window.py tests/integration/test_p4_search_time_browse.py tests/integration/test_p4_perf_browse_latest.py --junitxml=test-results/followup-recheck.xml --basetemp=.pytest-tmp/followup-recheck
.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_p4_photo_smart_collections.py tests/integration/test_p4_search_nl_ux.py --junitxml=test-results/followup-sql-recheck.xml --basetemp=.pytest-tmp/followup-sql-recheck
```

用户实际浏览器验收、完整受影响面独立 DS-H 工程审查 PENDING；人物切换/恢复、跨页标题及视觉窄屏仍需在真实界面确认。不能标 PASS。历史基线失败的范围及排除理由须由独审复核；不以静态检查代替浏览器或独立审查。

用户反馈搜索结果每行只有一张，原因是搜索页 `#result-grid` 的网格样式仍作用于窗口容器，导致每个页面占一列。已调整窗口容器和内部多列网格，沿用搜索页桌面/窄屏列宽并更新 CSS 缓存版本；`git diff --check` 通过。用户自行进行浏览器检查，视觉验收 PENDING；本次未运行测试。

用户随后确认搜索多列正常，并要求搜索卡片隐藏代表帧位置、显示拍摄时间或文件创建时间及路径。搜索结果首屏、排名和时间窗口按页读取数据库位置、可信拍摄时间和所选位置的创建时间；无记录显示“时间未知”，不读取源文件；相对路径支持换行，匹配帧数据仍供查看器使用。`followup-search-card-r3.xml` 82/82、后续 `followup-search-card-r5.xml` 3/3（有重叠）；覆盖视频、纯条件排名/时间、拍摄/创建/未知、多位置及批量 SQL 次数。首次 fixture 错误使用 FILE_MTIME 的非空排序值、随后路径断言误用 Unix 分隔符，修正后通过，原 JUnit 保留。Ruff、Node 语法和 diff-check 通过。旧图库“同步变化”会补齐可取得的文件创建时间，不因补齐而重新哈希；用户浏览器验收与独审仍 PENDING。

用户反馈实际搜索全部显示时间未知。进程只读检查发现应用于 23:39 启动，而后端时间投影代码在 23:42 更新：旧服务进程继续加载新前端是合理原因，但没有访问真实图库/API，也未实证其响应或重新启动。请用户完整退出应用并重新启动、重新搜索；结果待确认，若仍未知再检查脱敏响应及时间规则状态。

用户确认完整重启后拍摄时间显示正常，并要求隐藏搜索卡片的“匹配位置”说明。现仅移除展示和不再使用的标签映射，保留底层匹配信息、搜索排序和时间路径展示；`test-results/followup-search-hide-match-r1.xml` 2/2，Node 语法及 diff-check 通过。该次文案改动未执行浏览器验收；其他待验范围不变。

## 独立 Terra High 工程审核（修复前 FAIL）

用户指定 Terra High；独立审核检查本次全部变更文件及游标、范围/版本、时间和位置投影、窗口与详情返回的直接调用链。发现：

1. P2：纯条件搜索切换时间排序后从照片详情返回，`restoreSearchSnapshot` 走重新搜索分支，清除时间状态并滚回首屏，不能恢复原排序及位置。
2. P2：上传图片搜索的时间窗口从详情返回，快照因无文字 query 被判为 `SNAPSHOT_UNVERIFIABLE`，无法恢复结果；已有照片搜相似有独立校验分支，不属于此反例。
3. P3：纯条件搜索时间排序跨页时，每页 rank 从 1 重算，卡片显示重复名次；纯条件不按相关度排序，修复时应避免为显示增加不必要的全范围 COUNT。

前两项通过 `node test-results/terra-followup-return-probe.cjs` 在隔离 Node VM 执行真实函数控制流复现，输出 `test-results/terra-followup-return-probe.txt`、退出 0；不等同真实浏览器验收。第三项由 `test-results/test_terra_followup_rank_probe.py` 合成 API 测试复现，`test-results/terra-followup-rank-probe.xml` 1/1、退出 0；执行示例为设置 `$env:PYTHONPATH="$PWD;$PWD\src;$PWD\tests;$PWD\tests\integration"` 后运行 `python -m pytest -p conftest -q -s test-results/test_terra_followup_rank_probe.py --junitxml=test-results/terra-followup-rank-probe.xml --basetemp=.pytest-tmp/terra-followup-rank-probe`（重跑须更换产物路径）。这些探针断言的是当前错误行为，不能当作修复通过的回归测试。

审核核对了报告 JUnit 数量和旧失败的基线节点：收藏清理 reason 节点在基线和当前均失败，该节点不得记 PASS；此前 UI/人物旧失败分别在基线复现。本轮没有穷举数据组合或并发调度，历史测试代码身份和每轮精确命令/退出码不能全部独立追溯；未做真实浏览器、真实图库、模型或容量验收。修复后三项须补回归并独立复看，用户浏览器验收仍 PENDING。

### 修复与验证（独立复看前）

图片搜索允许序列化窗口快照，但不保存上传文件；返回校验原会话和时间规则后逐页串行核对当前时间及先前排名窗口，条件搜索同样直接核验两个窗口，不重新搜索。快照缺失或范围/规则失效时拒绝恢复。纯条件卡片隐藏不具备相关度含义的名次和对应无障碍名次，不增加 COUNT；语义/文字排名保留。`test-results/followup-review-fixes-r2.xml` 83/83；新增快照/失败路径增量 `test-results/followup-review-fixes-r3.xml` 4/4（有重叠）。Node 语法、Ruff 和 diff-check 通过；历史轮次不能追溯的身份缺口不由此消除。

复现命令：设置 `$env:PYTHONPATH="$PWD;$PWD\src"` 后，运行 `.\.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_window.py tests/unit/test_photo_view_info_ui.py tests/integration/test_p4_search_time_browse.py tests/integration/test_p4_search_nl_ux.py tests/integration/test_p4_search_similar_asset.py tests/integration/test_p2_search_image.py --junitxml=test-results/followup-review-fixes-r2.xml --basetemp=.pytest-tmp/followup-review-fixes-r2`（重跑更换路径）。用户自行浏览器验收；独立 Terra High 复看 PENDING。

### Terra High 独立复看

修复范围通过，三个原反例在合成验证范围内关闭，未发现新增确定问题。审核覆盖纯条件/地点/收藏范围及时间规则校验、上传图片快照保存与会话校验、旧响应代次拒绝、排名展示和对应调用链；无重新上传/编码或新增 COUNT。独立运行 `python -m pytest -q tests/unit/test_photo_window.py tests/unit/test_photo_view_info_ui.py --junitxml=test-results/terra-followup-review-fix.xml --basetemp=.pytest-tmp/terra-followup-review-fix`，51/51、退出 0；隔离探针 `node test-results/terra-followup-upload-save-restore.cjs` 和 `node test-results/terra-followup-superseded.cjs` 均退出 0。上传探针首次因测试上下文缺 `URLSearchParams` 失败，补齐后复跑通过，属于探针环境错误；Node 语法及 diff-check 通过。复核者确认 r2/r3 计数且两次覆盖重叠，增量 probe 在 r2 后修改、独立复跑后覆盖当前版本；历史证据身份缺口不由此消除。

以上是修复范围的工程复看，不等于浏览器端到端或完整任务 PASS。用户实际滚动、详情返回、视觉和真实图库未验；原收藏清理 reason 基线失败仍未关闭。

2026-12-13：用户反馈浏览器检查“基本 OK”，未逐项说明入口或测试范围；据此记录用户检查，不将全部浏览器场景或其他未验证项标为通过。用户授权提交并推送。
