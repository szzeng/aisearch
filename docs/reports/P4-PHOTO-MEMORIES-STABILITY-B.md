# P4-PHOTO-MEMORIES-STABILITY-B 执行报告

状态：IMPLEMENTED / USER CHECKED。用户反馈测试可以，未逐项说明覆盖；用户授权提交推送，不发布。自动化验证未访问真实图库。

## 诊断与实现

确认回忆状态请求占用并计入前台读取池，可能令后台候选 SQL 反复让路；`STALE`/`PARTIAL` 无工作时不能恢复、旧身份任务可覆盖新状态，续页处理中前端丢失原 cursor。另确认忙碌判定把过期租约的 RUNNING job 和可核验已结束的 scan 一律视作活动。现保留两个共享读取线程和原资源清理机制，仅将回忆卡片状态请求排除在前台优先计数之外；真正前台读取仍有优先权，RUNNING job 按租约核验，无法核验的 scan 或空租约继续保守等待，不重置任务。旧身份工作不能覆盖新状态，失效或中断窗口可重新调度，续页轮询保留请求 cursor。未连接用户实库，故这些是代码级确认的风险及可复现场景，不能认定哪一项是用户现场长期等待的唯一原因；无 job 或无租约的模糊 RUNNING 记录仍可能需要既有恢复机制处理。

日卡键为年月日，月卡键为年月，均绑定图库 filter revision、可信日期规则和算法版本；收藏不参与候选排序，精选读取最新收藏状态。已检查且空的年份显式缓存，预算、取消或错误不发布为完成。首批最近 10 年的精选 ID（最多 24 个）持久保存；打开精选可复用 ID，不重复查询候选。更早年份沿用最多 32 项有界进程缓存。按当前类别分别给出状态，保留已有卡片、重试及原有浏览功能。页面脚本资源版本已更新。

缓存位置为应用数据根目录 `cache/memories-v1.json`；只有一个文件及一个写入中的 `.tmp`，每个最多 64 KiB。后台单 worker 写临时文件、flush/fsync 并原子替换；异常不覆盖旧文件。读取限制大小并检查版本、数据库路径/设备/文件标识/创建时间、相关修订及时间身份；损坏或不匹配则重算。跨天只失效日卡，跨月日月均失效；图库筛选修订、可信日期规则或算法版本变化保守失效。旧时间身份仅在新结果写入时被回收。文件标识不可用时不使用磁盘缓存；采用系统文件身份可检测通常的文件替换、重建，无法证明外部程序在保持同一文件身份和相同 revision 的情况下原位覆写数据库的身份，未覆盖该非正常替换方式。

没有增加启动预生成：小型按需生成一次测量已在约 106ms 完成且重启命中很快，尚无真实界面等待证据支持增加后台工作；该数字不代表实际图库体验或延迟保证。

## 验证与测量

- 合成回忆 unit/API、共享读取池生命周期/锁顺序、来源详情及 UI 资源回归：113 passed，0 failed/skipped，JUnit `test-results/memories-stability-final4.xml`，退出码 0。命令：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_photo_memories.py tests/integration/test_p4_photo_memories_api.py tests/integration/test_core_api_responsiveness.py tests/unit/test_catalog_worker_lock_order.py tests/unit/test_photo_view_info_ui.py tests/integration/test_p4_perf_catalog_reads.py tests/integration/test_p4_perf_catalog_worker_lifecycle.py tests/integration/test_p4_perf_map_count_cache.py tests/integration/test_p4_source_detail_stability.py --junitxml=test-results/memories-stability-final4.xml --basetemp=.pytest-tmp/memories-stability-final4`。
- 覆盖无工作恢复、身份竞态、前台让路、过期/有效租约、缓存空结果、重启、跨天/跨月、修订变化、损坏、原子替换失败、不同图库及同路径文件替换、预算停止、取消和关闭。一次旧组合测试中发现基线 `places-albums.js` 的静态版本断言已落后当前 HEAD；核对实际页面和 HEAD 后将断言更新为当前真实版本，并在最终组合中重跑通过。原失败 JUnit `test-results/memories-stability-final.xml` 保留。
- 同机各一个 10 资产合成图库，使用 HEAD 原实现与当前实现、同样日期和 10ms 状态轮询对照：首次首卡 20.91→11.03ms、首批 115.19→105.59ms；同进程再次进入日/月候选查询均无增加；重建 runner 后首卡 10.36→0.68ms、首批 95.12→0.77ms，候选查询从各 10 次变为 0；同月跨天月候选从 10 次变为 0，日候选仍 10 次。均为单次进程内合成 runner 测量，不是 HTTP/DOM/缩略图或真实图库计时；首次首卡差异受轮询/系统噪声影响。复现脚本 `.tmp/memories-stability/measure.py`，结果 `test-results/memories-stability-measure.json`；脚本当前使用新的隔离数据目录，重复执行需更换目录名。后台忙碌后恢复由定向测试验证，未量化前台搜索时延。
- Ruff、Node 语法、`git diff --check` 通过。未跑全仓、30 万或真实设备/图库性能；用户反馈浏览器测试可以，未逐项说明是否覆盖精选、查看全部、保存合集和窄窗口。未改 Schema、依赖或应用版本；应用内部新增派生缓存，无需重新建库。

## 独立复核（Terra High）

用户要求的简要独立只读复核覆盖改动、直接调用链及现有证据，未独立运行测试或浏览器。发现非默认配置边界：`MemoriesRunner` 允许窗口最多 20 年，但缓存最多 32 项，窗口超过 16 年时日/月条目可逐出已完成的年份，返回卡片不完整及分类状态不可靠。应用入口使用默认 10 年，当前默认路径不受此问题影响；该边界未修复。其余受影响面未发现确认的实质问题；用户反馈浏览器测试可以，未逐项说明覆盖；真实图库性能仍待验证。
