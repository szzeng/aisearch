# P4-BUILD-DIAGNOSTICS · 建库进度和本地诊断

2027-01-02，基线 `b294174b`。个人相册第二批仅做三项：现有进度卡显示细分操作，解释长时间无进展及已知等待，按阶段记录本地耗时和异常。复用[建库进度](P4-BUILD-PERFORMANCE-PROGRESS-A.md)、[人脸进度](P4-FACE-RESILIENCE-A.md)及[界面规范](../plans/P4-UI-VISUAL-TOKENS.md)。保持识别、归属、调度、进度计数、暂停、数据库和 API 合同不变。

## 性能与验证

- 按[性能规范](../performance.md)和[模板](TASK-TEMPLATE.md)，大图库场景避免逐图写日志或为诊断增加数据库查询、请求和定时器。
- 沿用已有最新进度时间与 30 秒提示，已暂停、正在暂停、已知资源等待与线程退出分别处理。仅建库阶段边界和异常写有界日志，排除路径、身份、消息原文和凭据，失败不阻断建库。
- 依 V3.1 §3.2/3.4、[验证规范](../testing.md)覆盖前端文字和时钟、建库与日常刷新、阶段失败和日志写入失败、暂停及线程退出。内置浏览器核对隔离应用进度卡与窄屏，不触碰真实图库。局部展示与诊断，无迁移、依赖或发行变动，定向回归。错误成功数、虚报停滞、隐私泄漏或影响任务结果即停修。

## 实施与验证记录 · 已实现，页面验收待完成

- 图库来源进度卡区分核对已有人脸结果、匹配人物、写入和更新索引。检查数量包含延后处理的照片，不代表匹配成功。画面索引在批次后及收尾统计期间复用现有操作字段，不刷新实际进度时间。已知资源等待、暂停和线程退出优先显示。新操作开始不足 30 秒时保留上次进度时间，不沿用此前的停滞提示。
- 建库服务成功打开后，在当前库数据目录的 `runtime/build.log` 记录阶段开始、结果、经过毫秒（含暂停与等待）、非零失败计数和错误码。每轮最多记录 12 条错误事件，文件达到 256 KiB 后下次写入前轮转，保留一份 `build.log.1`。写入失败不影响建库。日常刷新不写此日志，数据服务打开前的失败仍查应用日志。未新增逐图日志、数据库查询、请求或定时器。
- 独立复核由 GPT-6.2 Sol / low 完成。修正新旧计时混用与空库失败漏记，补充失败来源汇总，复看无阻断项。未改模型、阈值、归属写入、调度或数据库。原接口和入口不变，更新脚本缓存版本，未触发全量回归或打包。
- 首轮和修正后各 423 项通过。补强编码中计数操作与进度时钟的断言后，单独复跑该用例 1 项通过，合计覆盖仍为 423 项。JUnit 与退出码见本地 `test-results/build-diag-{a,b,operation}.{xml,exit}`，均为 0 失败、0 跳过、退出 0。Node 语法、变更 Python 文件的 Ruff 和 `git diff --check` 通过。
- 隔离应用已启动后关闭，本会话内置浏览器报告本地浏览器不可用。未打开会话链接，图库来源的启动、暂停、继续、提示及桌面和窄屏排版均待实看。未接触真实图库，未验证另一台机器的耗时或识别准确率。

### 定向回归复现（PowerShell，仓库根目录）

```powershell
$env:UV_CACHE_DIR = "$PWD\.uv-cache"
$env:TEMP = "$PWD\.tmp"
$env:TMP = $env:TEMP
$env:PYTHONPATH = "$PWD\tests;$PWD\src"
uv run --no-sync --frozen python -m pytest -q -o 'addopts=' --basetemp=.pytest-tmp/build-diag-recheck --junitxml=test-results/build-diag-recheck.xml `
  tests/unit/test_refresh_progress_state.py tests/unit/test_build_status_accuracy.py tests/unit/test_api_refresher_queue.py tests/unit/test_refresh_pause.py `
  tests/unit/test_face_resilience.py tests/unit/test_ocr_background_slot.py tests/unit/test_p4_build_stability_a2_lifecycle.py tests/unit/test_p4_build_redundant_work.py `
  tests/integration/test_p4_02y_i_source_build.py tests/integration/test_p4_02y_library_refresh.py tests/integration/test_p4_source_build_pause_face.py `
  tests/integration/test_build_face_replay.py tests/integration/test_semantic_backlog_cost.py tests/integration/test_p4_video_person_face.py
```
