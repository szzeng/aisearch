# P4-SEARCH-UX-SIMPLIFY-A 实施报告

状态：**IMPLEMENTED / VALIDATION PENDING**。主要搜索页面及地点路径优化已实施，用户浏览器验收尚未完成，不能标 PASS。

## 已实施

搜索框提示、综合/文字切换、以图搜图入口、紧凑结果工具栏、收藏图标和可滚动高级面板；媒体、快捷时间、年份和含结束日的日期范围；按需分页、姓名查询和头像的人物选择；按需分页的中国行政区及国家/城市地点选择；视频技术参数及毫秒边界预设。搜索条件变更复用 400ms 防抖，输入草稿不自动提交；条件标签支持取消与对应入口修改，旧结果及保存资格在条件变化时失效。手动时间、人物、来源、地点覆盖同维自然语言条件；固定范围保留，旧快照与智能合集继续使用既有规则字段。

新增只读 `GET /api/v1/places/search-picker`，以及 place-aware 搜索中的显式手动条件覆盖字段；无 Schema 或依赖变更。拍摄日期未知/待处理改用已有 `asset_media_time_facts`，与视频当前有效事实一致。发布冒烟脚本增加新目录接口检查，未运行完整 Windows 打包。

## CLI 证据

- `tests/unit/test_search_ux_simplify.py tests/unit/test_p4_search_nl_ui.py tests/unit/test_search_text_mode_ui.py tests/unit/test_search_place_nl_ui.py tests/unit/test_search_history_unify_ui.py tests/unit/test_api_frontend.py::test_packaged_assets_are_readable`：108 通过，JUnit `test-results/search-ux-final-u.xml`；后续针对涉及区域重跑 17 通过，见 `test-results/search-ux-last-recheck.xml`。
- 搜索、文字模式、人物、地点、视频日期、普通及智能合集、意图和打包启动诊断组合：188 通过，JUnit `test-results/search-ux-final-b.xml`。其中包括手动条件、固定人物与地点叠加、时间分页、智能合集重放、目录版本变化及照片/视频日期状态；无真实图库。
- 初次后端组合未设置 `PYTHONPATH=.` 导致收集错误，补齐环境重跑通过；新增前端行为的测试桩及文案断言失败已修复并重跑。扩展 `test_api_frontend.py -k search` 为 19 通过、8 失败（`test-results/search-ux-front-expanded.xml`），这 8 项均在 HEAD 基线复现；基线还有一项被本次更新的图标断言修复，见 `test-results/search-ux-front-baseline.xml`。`test_p4_ui_search_entry.py` 的 3 项旧断言/桩失败在 HEAD 基线复现（`test-results/search-ux-baseline.xml`），未称通过。
- `node --check src/photo_search/web/search.js`、受影响 Python 文件 Ruff 及 `git diff --check` 通过。新增日期状态查询在合成 SQLite 上的计划按资产主键探测媒体事实；不据此声称大图库延迟。

## 未闭合

- 地点目录的行政区和 GeoNames 候选已分页；用户决定搜索页不新增自定义地点筛选，此项移出任务范围；保留已有地点管理功能。港澳国家身份及既有聚合关系有合成测试，仍需用户实际页面核对。
- 地点路径优化：原先 `include_ids=False` 仍会整理全部地点相册并再次读取地点成员；现在旧身份的国家、城市和省份在数据库查询中加入所选地点限制，只将所选地点记录交给原有分组逻辑，并保留名称、来源、版本和成员语义。合成香港/澳门对照中，原路径返回全部地点记录，新路径分别只返回所选的 3 条和 2 条；新旧相册信息一致。最终受影响地点、搜索及智能合集组合 45 项通过（`test-results/search-ux-place-opt-final.xml`），筛选数据量对照 1 项通过（`test-results/search-ux-opt-count.xml`）。数据库执行仍可能遍历候选记录，所选地点的成员仍会在服务端物化；未测真实图库或规模延迟，不宣称完全消除数据库扫描或任何延迟保证。
- 用户负责浏览器验收，浅/暗主题、窄窗口、视觉与实际交互、请求次数和截图均待验。用户明确指定独立 Sol low 替代 DS-H；独立 Sol low 已复核改动与修复，未执行 DS-H。不能用 CLI 或独立复核替代浏览器证据。
- 不自动提交或推送。原始 JUnit、基线及中间失败保留在忽略目录；本报告不将旧失败视为通过。

## 独立复核与修复

用户明确决定使用独立 Sol low 替代 DS-H。Sol low 复核搜索条件、地点身份、分页、固定范围、智能合集及地点优化后，指出混合歧义候选误露、地点身份过期、日期无效后恢复及地点键整数边界问题；已修复并补回归。复审进一步指出地点选择版本不应包含照片成员修订，及范围解析时切包竞态；已改用地名包身份并在范围解析后再次核对。独立复审确认上述问题关闭；竞态以返回版本不一致注入验证，未进行真实并发切包。新增 17 项定向测试通过（`test-results/search-review-final-fixes.xml`）；修复前歧义用例失败记录在 `test-results/search-review-choice-before.xml`。修复后最终前端组合 109 项通过（`test-results/search-review-verified-ui.xml`），搜索、地点、人物及合集等后端组合 196 项通过（`test-results/search-review-verified.xml`）；Ruff、JS 语法及 diff 检查通过。地点查询的身份来源补全可能仍读取较多地点目录，旧省份可能重复读取地点映射；仅声称减少送入相册分组的无关资产记录，不称端到端有界或证明延迟。

## 用户截图反馈修复

根据用户提供的暗色搜索结果截图，修正选择工具栏及重试区的 hidden 样式被 flex 覆盖的问题；时间筛选归入可键盘操作的时间选择器，人物、地点和高级筛选统一控件外观，条件标签及清除入口压缩到同一区域；收藏入口改为带焦点状态的爱心复选控件；路径单行省略并保留完整悬浮提示。CSS 和 JS 静态版本已更新。CLI：搜索相关 110 项通过（`test-results/search-ux-visual-final.xml`），包含隐藏状态和时间控件结构检查；JS 语法、Ruff 和 diff 检查通过。截图来自用户，修复后的实际浏览器布局、主题、窄屏、点击与焦点未由执行者观察，仍待用户验收。此前独立 Sol low 复核发生在本次 UI 修复之前，不视为对新修复的复审。

## 用户第二次截图反馈修复

根据用户截图修复时间、人物、地点面板可同时展开而相互遮挡：四个筛选面板互斥，点击外部关闭，Esc 关闭并返回焦点；打开、关闭面板不调度搜索。人物选择器改为面板单层滚动，地点面板的标签与控件改为网格对齐；更新 CSS/JS 资源版本。CLI 搜索相关 111 项通过（`test-results/search-ux-popup.xml`），新增事件测试覆盖互斥、外部点击、Esc 和无搜索调度；JS 语法、Ruff、diff 检查通过。用户确认第一次截图问题已好；本轮修复后视觉、窄窗口和真实点击仍待用户浏览器验收，未独立复审。

## 后续截图布局调整

用户确认上轮问题已解决。根据后续截图，收紧人物面板和人物行的间距、调整复选框及头像对齐；高级筛选分组按内容高度排列，避免面板高度将各组拉开，并对齐分组控件。统一常用筛选按钮和下拉框的高度、字体与基线，保留既有筛选功能。搜索相关 CLI 111 项通过（`test-results/search-ux-controls.xml`），`git diff --check` 通过。此次修复后的视觉效果、窄窗口及真实交互待用户浏览器验收；先前独立复核不覆盖此次 UI 调整。

## 弹出面板越界与媒体标签

时间、人物及地点面板打开时按视口边界水平调整，窗口尺寸变化时重新定位；面板宽度包含边框和内边距。媒体下拉选项显示“媒体：全部／照片／视频”，保留无障碍标签与原有筛选值。CLI 搜索相关 111 项通过（`test-results/search-ux-viewport-final.xml`），包含越界和缩放窗口后的定位逻辑；JS 语法、Ruff 和 diff 检查通过。浏览器实际布局、缩放和交互待用户确认。

用户进一步标出人物筛选标题压在边框上；已将标题排入面板内部，保留字段组语义。CLI 搜索相关 111 项通过（`test-results/search-ux-legend.xml`），diff 检查通过；修复后的视觉效果仍待用户浏览器确认。

根据用户对浏览页重复日期筛选的反馈，将高级筛选分组改名为“精确时间与日期状态”，说明常用按天筛选入口及高级条件用途，空状态不再显示空框；精确时间、入库时间和日期状态功能保留。CLI 搜索相关 111 项通过（`test-results/search-ux-time-copy.xml`），diff 检查通过，视觉效果待用户确认。

## F1 收尾：统一筛选入口

移除独立高级筛选，将来源和文件状态归入图库范围，视频参数归入按媒体模式或已恢复参数显示的独立面板；统一时间入口包含拍摄、入库、未知和待处理，以及快捷范围、年份和自定义日期，复用原查询字段、计划覆盖及防抖。用户后续明确取消具体时刻输入；旧规则的具体时刻仍保留并显示，修改日期会替换为自然日范围，切到入库时间时清除并提示。普通结束日转换为不含次日；清除自然语言时间时保留内容词。

CLI：设置 `UV_CACHE_DIR=.uv-cache`、`PYTHONPATH=.`，运行搜索前端、历史、地点、打包资源及视频日期和搜索意图定向组合，124 项通过，JUnit `test-results/search-f1-video-final.xml`；`node --check src/photo_search/web/search.js`、受影响测试 Ruff 和 `git diff --check` 通过。首次扩大组合未设置 `PYTHONPATH=.` 导致两项 `tools` 导入失败，记录于 `test-results/search-f1-final.xml`；移除时刻输入后测试桩缺提示元素导致一项失败，记录于 `test-results/search-f1-no-clock.xml`；后续补测的桩缺变量导致一项失败，记录于 `test-results/search-f1-video.xml`，补齐后整组通过。测试覆盖视频入口在视频模式或恢复旧视频规则时的显示、旧精确值恢复、时间类型切换、自然日结束边界、清除推导时间和面板互斥。用户自行浏览器验证；深浅主题、窄窗口、实际布局与全部交互尚未由执行者观察，任务不标 PASS。未运行全仓或真实图库测试；未提交推送。

用户反馈时间回显使用机器格式且入口文字不对齐：普通日期范围、条件标签及入口摘要现以包含结束日的中文日期显示，历史非整日结束边界保留具体时刻并注明不含；时间入口恢复与其他按钮一致的垂直居中。搜索与时间组合 125 项通过（`test-results/search-f1-date-display-final.xml`），后续 CSS 定向 28 项通过（`test-results/search-f1-alignment.xml`），文案契约更新后 1 项通过（`test-results/search-f1-copy-final.xml`）；为组合与增量证据，非单次全量结果。首次文案断言及测试桩定位在 `test-results/search-f1-copy.xml`、`test-results/search-f1-date-display.xml` 中失败，已更新并重跑；显示效果待用户浏览器确认。

按用户要求合并候选截断提示：无论结果候选或上游候选达到上限，均只展示一条结果可能不完整的提示，避免内部排序术语；其他独立状态提示保留。定向 CLI 28 项通过（`test-results/search-f1-truncation.xml`），覆盖两种截断单独出现及同时出现；JS 语法、Ruff 和 diff 检查通过，浏览器待用户确认。

### F1 独立 Sol low 受影响面复核

按用户要求，独立 Sol low 复核搜索筛选、时间状态及恢复、请求与分页、提示文案等受影响代码。发现日期草稿取消已排定搜索后丢失重试、无时间条件的新搜索仍显示旧推断日期状态，以及日期草稿阻断其他筛选后未重试三处问题；均先建立失败复现，再修复。独立复审确认三条触发链已闭合，未发现新的可复现问题；独立复核未运行浏览器或自动化测试。修复后搜索前端、历史、相似搜索、地点、资源和时间相关组合 **131 项通过**（`test-results/f1-review-final2.xml`）；JS 语法、Ruff、`git diff --check` 通过。复现失败保存在 `test-results/f1-review-before.xml`、`test-results/f1-review-status-before.xml` 和 `test-results/f1-review-third-before.xml`。视觉与实际操作仍由用户验收，不以 CLI 或复核替代。
