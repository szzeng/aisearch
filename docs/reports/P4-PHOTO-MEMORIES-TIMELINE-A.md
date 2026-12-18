# P4-PHOTO-MEMORIES-TIMELINE-A 执行报告

状态：IMPLEMENTED / USER CHECKED。用户反馈测试可以，未逐项说明浏览器覆盖；真实应用退出检查待确认；用户指定独立子代理轻度复核替代 DS-H 完整审查；不标 PASS。自动化测试未访问真实图库；用户授权提交推送。

## 实现与边界

- 回忆日/月分类保留原聚合和精选、查看全部与保存行为，增加共用持久偏好的聚合/时间轴模式，URL 保存分类和模式以支持浏览器返回。时间轴复用 `PhotoTimeline` 的日期分组、卡片、收藏、自动加载、有界页面及查看器双向导航和返回定位；离开或切换时释放组件并作废请求。
- `/timeline/assets` 可选 `memory_type=day|month`：按现有回忆日期函数、ACTIVE 和 PRESENT 图片资格、可信 EXIF 日期索引查询；按拍摄时间和资产 ID 倒序，复用原时间轴投影、锚点及修订游标。跨年先按可信日期索引跳转到有数据的年份，每请求最多检查 10 年、读取至多页面大小加一，空批次由前端自动继续；不依赖聚合任务，不保存全量结果，也不读原图。日模式游标绑定当天，月模式绑定年月，均绑定日期规则与图库修订；变动拒绝旧游标。未改变 schema、索引或精选算法。
- 在隔离合成夹具对实际时间轴范围查询的 EXPLAIN 检查使用了 `idx_asset_metadata_capture`；不代表真实图库延迟或 30 万容量性能。逐年查找次数随有可信日期数据的年份增长，但每次请求限制 10 年；跨多个空批次会有多次网络往返。客户端取消信号阻止后续请求；已提交到线程池的单次 SQLite 查询是否立即中断未实测。
- 已查看打包 smoke 和发布脚本：现有 smoke 未针对时间轴接口和回忆模式建立专项验证，本次在普通 API 集成测试中检查新参数与页面入口；未执行 Windows 打包。

## 验证

- 定向 JUnit：`tests/unit/test_p4_photo_memories.py tests/integration/test_p4_photo_memories_api.py tests/unit/test_p4_memories_timeline_ui.py tests/unit/test_p4_ui_timeline_core.py tests/unit/test_p4_perf_timeline.py tests/integration/test_p4_ui_timeline_integration.py tests/unit/test_photo_view_info_ui.py tests/unit/test_p4_ui_photos.py`，105/105，退出码 0，`test-results/memories-timeline-final.xml`；之后仅调整新测试名称及增加入口断言，增量 5/5，`test-results/memories-timeline-final-increment.xml`。覆盖大于精选上限、同时间稳定排序、超过十年、空年份分批、双向分页与锚点、闰日、非可信日期/离线/视频排除及修订和日期失效。
- `tests/unit/test_photo_window.py -k timeline` 7/7，`test-results/memories-timeline-window.xml`；退出及流清理 unit `tests/unit/test_shutdown_stream.py tests/unit/test_shutdown_server.py` 12/12，`test-results/memories-timeline-shutdown.xml`。均退出码 0；退出测试不是运行中应用的真实退出验收。
- 扩大组合 `test-results/memories-timeline-affected2.xml` 144 项中 6 失败、138 通过，退出码 1。6 项均是 `test_photo_window.py` 内搜索窗口 Node 桩，缺少 `photoSelection` 或 `hasLegacyPlaceFilter`；这些测试、相关 probe 和 `search.js` 均与 HEAD 完全一致，且这 6 项只读取该未修改搜索代码；未修改或弱化断言。原失败保留，未把扩大组合报告为通过。
- 初次新查询单测因错误套用视频时间表达式失败，修复后复测通过（`memories-timeline-initial.xml`、`memories-timeline-r2.xml`）；API 新夹具初次仅扫描而无可信日期而失败，显式补充该阶段元数据后通过（`memories-timeline-r3.xml`、`memories-timeline-r4.xml`）。失败记录均保留。
- Ruff、Node 语法及 `git diff --check` 通过。未跑全仓：未改依赖、运行环境或迁移，受影响共享范围可界定；未进行 30 万、真实图库性能或正式发行验收。

## 用户指定的独立轻度复核

独立子代理沿用当前会话模型（未自动切换 Sol），只读核查跨年双向分页、空批次、日期和修订身份、图片资格、查看器及取消路径。发现重复点击当前模式会新增历史并重新查询；已在写偏好和历史前忽略该操作，并补充当前模式与切换模式的定向测试。相关 UI/API JUnit 6/6，退出码 0，`test-results/memories-timeline-review-fix.xml`；同一复核者复看修复及测试未发现新问题，未独立重跑测试或浏览器。此为用户指定的轻度复核，不等同 DS-H 完整受影响面工程审查。

## 待验收

用户反馈“测试可以”，未逐项说明两个分类和模式、自动加载、查看器返回、窗口/主题、空态和应用退出的覆盖。实际退出及未逐项确认的场景保留不确定性，功能不标完整 PASS。
