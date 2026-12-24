# P4-PHOTO-EVENTS-DETAIL-READ-OPT-A

状态：IMPLEMENTED / VALIDATION PENDING。用户授权提交并推送，尚未发布。

- 每工作区保留一份展示快照，键包含 binding、日期及文件 dev/ino/size/mtime/ctime；扫描保存后清除。仅缓存序列化大小不超过 4 MiB、最多 20,000 个事件的展示结果，Python 对象及索引占用大于序列化大小，合成测量见下。动态地点、封面和忽略状态不写入快照。
- 新增单事件 GET，现有 verify 保留；公共时间轴延迟初始化并独立加载首批，保留兼容回退和人物加载。已忽略历史使用内部状态标记；失效详情返回安全列表。
- 验证：`python -m pytest -q tests/unit/test_photo_events_ui.py tests/unit/test_photo_events_service.py tests/unit/test_photo_events_manual.py tests/integration/test_photo_events_api.py tests/integration/test_photo_events_enrichment.py --basetemp=.pytest-tmp/events-review --junitxml=test-results/events-detail-review.xml`：81 passed；末次复核修复后 UI 20 passed，另外共享时间轴 mount probe 验证了 reset 请求、人物请求及无普通 assets。原始初次结果 78 项中 12 项失败，原因是前端桩仍使用旧详情契约；修正桩后复测通过。JUnit 保存于 `test-results/`。
- 合成 25 项成员/1 事件，30 次交替单事件读取：强制重建 P50/P95 3.645/3.995ms，复用 0.551/0.588ms；不代表真实库、多页或端到端延迟。计数测试三轮读取+成员调用展示构建和文件解析各 1 次；原子替换、扫描保存及修订变化触发重新构建。沿用的 75ms 是 SQLite 忙等待及成员查询预算，不是端到端保证。
- 补齐专项验证：3 个合成事件、360 个资产，每事件时间轴前两页各 50 项，核对跨页无重叠、成员页和所属集合；30 组交替测量两页总时间，逐页强制重建 P50/P95 9.121/9.707ms，快照复用 3.046/3.387ms；暖缓存重复读取计数确认展示整理和文件解析各仅一次；两页逐次强制重建，计数与调用次数一致；冷热返回资产一致。原始样本 `test-results/events-detail-multipage-samples.json`；这是小型本地合成对照，不是产品或容量保证。
- 内存专项：10,000 个合成事件的展示 JSON 为 3,560,326 字节；`tracemalloc` 所跟踪 Python 分配的保留增量 10,377,446 字节、构建峰值增量 21,675,018 字节（含临时读取和解析分配），不是进程 RSS；数据见 `test-results/events-detail-memory.json`。测试不推断 4 MiB 上限时的最大 RSS。
- API 和动态状态：已忽略事件的普通详情和时间轴返回 stale；单事件响应仅含目标事件，地点摘要来自实时投影；真实 SQLite 人工地点改名和人工封面修改后复读验证变化，基础快照无动态地点或封面字段。前端模拟检查首批 stale 返回、旧请求成功或失败迟到及已取消请求不影响当前页面或继续追读；直接访问忽略详情/列表的返回按钮保留图库参数，内部恢复后前进与返回不形成历史回环。模拟不是浏览器验收。
- 本轮最终受影响组合：`python -m pytest -q -s tests/unit/test_photo_events_service.py tests/unit/test_photo_events_manual.py tests/unit/test_photo_events_cache.py tests/unit/test_photo_events_dedup.py tests/unit/test_photo_events_enrichment.py tests/unit/test_photo_events_scan.py tests/unit/test_photo_events_ui.py tests/integration/test_photo_events_api.py tests/integration/test_photo_events_enrichment.py tests/integration/test_photo_event_locations.py --basetemp=.pytest-tmp/events-special-reviewed --junitxml=test-results/events-special-reviewed.xml --tb=short`：118 passed，0 failed。独立复核后对取消错误类型及封面快照断言的增量复测 22 passed（`test-results/events-review-incremental.xml`），为组合证据。独立 GPT-6.2-Sol / low 复核指出冷组第二页命中缓存、缺真实地点变化及旧成功响应可能继续追读；均已修正或补测，复核无其他阻断。浏览器由用户验收，真实图库和实际 UI 延迟未验证。
- 没有 Schema、持久缓存版本或识别算法变更；没有访问真实图库。发布冒烟脚本搜索未发现该事件 API 的专门契约，未执行 Windows 打包。
