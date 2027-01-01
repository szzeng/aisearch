# P4-AUTO-TAGS-M1 · 自动识别管理与控制

2027-01-01 · 基线 `7100f9d8` · IMPLEMENTED / VALIDATION PENDING · [任务卡](../tasks/P4-AUTO-TAGS-M1.md) · [设计 §8](../plans/P4-AUTO-TAGS.md#8-识别任务与资源控制)

## 现在能做什么

「主题」里展开「查看覆盖与管理自动识别」。这里显示本库可用索引、可用规则数、已发布主题数、覆盖、缺少向量和失败情况。正式批准规则为 0，首次整理和开启自动补标不可用。现有 65 项词库与人工标签可继续使用。没有迁移、规则导入入口、模型下载或自动回填。不会改写已有库的启用状态，历史上内部显式启用的增量仍沿用 C2 行为。

规则通过多图库评测后才能按向量空间接入。一次性整理、补充整理或重算需用户确认，支持暂停、继续、失败重试及取消。重算取消或失败时保留之前发布的结果，人工决定继续优先。日常自动补标另行确认，需要已发布的有效规则与批准规则一致，可暂停、继续、关闭和重试。增量重试每次最多重置 256 项。

## 接口和资源

- `GET /api/v1/tags/recognition` 按当前库返回状态、可执行动作、原因与版本。只读配置、可用空间、当前任务、规则和必要的队列状态。SQL 跟踪验证默认状态查询不访问资产、位置、索引条目、命中和覆盖表。保持目录原有概要。展开才读取管理状态及原有覆盖统计，活动整理每 10 秒只刷新轻量状态，结束后刷新目录及覆盖。收起、离开、进入详情停止刷新。增量队列计数是上次读取的快照，重新展开可刷新。
- 同路径 POST 仅接受[任务卡](../tasks/P4-AUTO-TAGS-M1.md)列出的字段。会话、CSRF、主题开关、数据目录锁、库身份和规则由后端检查。沿用前台写队列，在同一事务内复核状态、执行控制并记录请求。相同请求重放不重复建任务。其他标签写入也可能使旧版本失效，此时返回 409，重新读取再操作。进度数字变化不会单独使暂停失效。
- 仅在持有目录锁时按需唤醒本库后台线程。使用独立连接，核对数据库文件和库身份。沿用 C1 执行锁与 C2 处理器，每批最多 32 项，前台搜索优先。定位表跨准备步骤复用，暂停或完成且无其他工作时退出。关闭等待后台释放资源。更新了打包冒烟对页面、脚本和默认关闭状态的检查。

## 实施与独立复核

用户指定 Terra / high 子代理分别编码界面、控制逻辑和后台调度。主代理完成接口集成、打包契约、端到端测试，并按用户指定亲自独立复核子代理交付，未另用 Sol。复核对照了原 C1/C2 事务与执行路径、锁和身份、重放、关闭与唤醒竞争、浏览器请求与撤销、覆盖统计及资源版本。

- 复现了收起后重新展开、旧 POST 失败让新按钮一直禁用的问题。改为重读当前状态，避免旧错误覆盖新面板。同步更新主脚本缓存版本、摘要进度及刷新时的键盘焦点。
- 复现了后台线程未能启动但 POST 仍返回成功的问题。现在返回 503 并明确提示操作已保存，同一请求可安全重试唤醒。请求中断后已派发的写入仍完成唤醒。多页准备以工作连接实际写入判断有无进展，不因界面计数未变化就逐页长等。
- 初次定向运行中新增的界面复现用例失败 1 项，故障专项复现上述 2 项，原记录为 `test-results/tags-m1-{affected,wake-before}.xml`。后台子任务早期曾因测试导入路径和模拟读取器初始化不完整而收集失败、超时，修正测试环境和夹具后复跑。最终运行覆盖这些用例，未弱化断言或添加跳过。

## CLI 验证

Python 3.12.10、Node 24.21.0，隔离合成库、假编码器与临时测试规则。定向 493 项，最后界面调整后复跑其中 138 项，均退出 0，JUnit 无失败、错误或跳过。组合去重 **493 项通过**。包含 API 权限和非法输入、跨库与状态冲突、并发重放、事务回滚、重算保旧、暂停恢复、断开与退出、标签各消费端、进度控制和发布脚本。Ruff、Node 语法和 Git 差异检查通过。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$i='tag_recognition_api tag_recognition_control tag_recognition_worker auto_tags_browse auto_tags_edit auto_tags_evidence auto_tags_incremental_guard auto_tags_incremental auto_tags_lifecycle auto_tags_notifications auto_tags_protection auto_tags_recovery auto_tags_runs auto_tags_vectors album_tag_api album_tag_scope tag_memory_api tag_memory_scope tag_search_api tag_search_scope tag_smart_api tag_smart_core api_access api_frontend_routes core_api_responsiveness p4_perf_catalog_reads p4_perf_catalog_worker_lifecycle p4_person_write_worker catalog_identity_lifecycle'.Split(' ') | ForEach-Object { "tests/integration/test_$_.py" }
$u='tag_recognition_ui tag_albums_ui tag_editor_ui search_tag_filter_ui album_tag_filter_ui memory_themes_ui auto_tags_data auto_tags_scoring api_frontend catalog_worker_lock_order workspace_isolation workspace_startup packaged_startup_diagnostics release_windows p4_ui_shell p4_ui2_copy_daily_ux photo_view_info_ui api_session'.Split(' ') | ForEach-Object { "tests/unit/test_$_.py" }
uv run --no-sync python -m pytest -q $i $u --tb=short --basetemp=.pytest-tmp/tags-m1-final --junitxml=test-results/tags-m1-final.xml --durations=8
uv run --no-sync python -m pytest -q tests/unit/test_tag_recognition_ui.py tests/unit/test_tag_albums_ui.py tests/integration/test_tag_recognition_api.py tests/integration/test_tag_recognition_worker.py tests/integration/test_tag_recognition_control.py tests/integration/test_auto_tags_browse.py tests/integration/test_api_frontend_routes.py tests/unit/test_api_frontend.py --tb=short --basetemp=.pytest-tmp/tags-m1-review --junitxml=test-results/tags-m1-review.xml --durations=8
```

未改迁移、依赖和搜索语义，变更局限于主题管理与既有后台生命周期。未运行全仓回归、Windows 实际打包或大库性能基准。不据此承诺耗时。按用户要求只做 CLI，未访问真实图库、原图或真实模型。桌面及窄窗布局、键盘与实际点击待浏览器验收。多库准确率、正式规则及实际启用仍待后续决定。
