# P4-PERSON-INBOX-REPLAY-PERF-A — 实施报告

状态：IMPLEMENTED / VALIDATION PENDING。用户浏览器与真实图库验收未完成，不标 PASS。未提交、推送或发布。

## 实现

基线 `36d0578` 的人物整理顶层及候选组刷新按历史加载页数重放；本次在可见/忽略平铺、候选组顶层与组内接口增加按当前权威数据定位和双向游标。每次窗口最多 30 项；定位与投影经同一读取快照，候选组取最新照片数和稳定标识排序。最多传入四个身份锚点，失效时使用备用项或回首屏；不新增 schema、持久缓存或后台线程。常规首屏与续页保留原查询路径。

前端刷新每个顶层列表请求一个窗口，只恢复当前可见的展开组一个窗口，其他组按需加载；增加向前加载。确认写入后两向游标失效，下一次组内分页重新定位；选择与控制版本由原写入流程校验。失败提供重试，筛选和离开相册的读取按序列号及取消控制。当前窗口边缘可能不足 30 项，不影响继续前后浏览；真实浏览器滚动和布局行为待用户检查。

## 验证

- 原 `affected-final3.xml`：179 项，178 passed、1 failed，退出码 1。失败原因是旧静态断言禁止 `sessionStorage`，与 `36d0578` 已有的人物相册上下文恢复冲突。现已将例外限定在原有读、写和清理三处，并保留其他脚本区域的禁用、凭据及 HTML sink 检查；补充人物身份不匹配和存储不可用测试。最终 `affected-static-fixed.xml`：180 passed，0 failed / skipped，退出码 0；原失败 XML 保留。
- 定向组内确认分页、深锚点失败重试、忽略状态切换分别为 3、1、1 项通过；位置恢复、失败、双向游标、排序变化、控制版本和状态隔离的合成验证包含在组合中。Ruff、JavaScript 和 Python 语法、`git diff --check` 通过。
- 隔离 1000 人脸级合成数据，同库两次观察：10 页旧重放 120 条 SQL、约 92.81 ms；新窗口 12 条 SQL、约 16.94 ms，返回最多 30 项。首屏约 11.12→11.82 ms、续页约 10.63→10.25 ms；仅为小样本局部观察，不代表真实图库延迟保证。UI 桩验证 1 页和 10 页恢复均为一次顶层请求，其他展开组不批量重放；未单独测量多组深度场景的 SQL 返回行总数。原始数据：`test-results/inbox-perf-paired-unindexed-1000-2.json`。
- 独立复核：`gpt-6.2-sol` / low。初审发现锚点、失败重试、游标失效和竞态问题，修复后复看未发现剩余代码阻断；修正静态断言后再次独立复核，确认范围及 JUnit 结果，无阻断；真实浏览器仍待用户验收。

复现：项目根目录设置 `PYTHONPATH=$PWD;$PWD\src` 后运行 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_person_loaded_pages_ui.py tests/unit/test_person_inbox_confirm_ui.py tests/unit/test_person_inbox_hide_ui.py tests/unit/test_person_inbox_create_ui.py tests/unit/test_person_context_window_ui.py tests/unit/test_api_frontend.py tests/unit/test_p4_collection_faces_ui.py tests/unit/test_p4_person_collection_ui.py tests/integration/test_p4_person_album_perf.py tests/integration/test_p4_person_albums.py tests/integration/test_p4_person_inbox_create.py tests/integration/test_person_inbox_group_selection.py --junitxml=test-results/P4-PERSON-INBOX-REPLAY-PERF-A/<run>.xml --basetemp=.pytest-tmp/<run>`。性能对照使用 `INBOX_BENCH_BASELINE=36d0578`、`INBOX_BENCH_SAMPLES=2` 运行 `tests/performance/benchmark_person_inbox.py::test_mixed_inbox_timing[1000]`。全部运行原始 JUnit 及中间失败保留在 `test-results/P4-PERSON-INBOX-REPLAY-PERF-A/`。
