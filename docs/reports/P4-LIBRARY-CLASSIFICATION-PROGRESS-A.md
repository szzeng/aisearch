# P4-LIBRARY-CLASSIFICATION-PROGRESS-A 报告

状态：IMPLEMENTED / VALIDATION PENDING。用户自行浏览器验收；真实图库及真实应用退出重启未验证。用户后续授权提交并推送；未发布。

## 修改与语义

- `refresh/state.py`：在建库语义分类阶段增设内存 `activity.classification_progress`；不替换现有 activity 或 semantic 报告字段，其他阶段及人脸任务信息保持原有口径。
- `refresh/pipeline.py`：在当前 scope 的有效检查点读取后，结合该 scope 的批次和分页回调生成进度；scope 切换使用独立 cycle 和本轮速度基数。CAS 拒绝时标记失效并停止重复提交；语义阶段结果附带内存标志，使后续 final_checks 不遮蔽失效提示。登记成功与检查点保存成功分别报告。
- `web/app.js`、`web/index.html`：复用现有任务区展示分类进度与恢复/回退提示、终态错误提示；旧状态对象保持原展示，资源版本随脚本调整。未新增页面、轮询器或数据库 schema。
- `tests/integration/test_classification_progress.py`、`tests/unit/test_refresh_progress_state.py`、`tests/unit/test_build_status_accuracy.py`：覆盖故障、时钟、来源作用域与前端兼容。

字段：`checked_total` 是当前检查周期累计工作量；`checked_this_run` 是当前 scope 本轮检查量；`checked_saved` 是最后成功提交检查点的检查数；`registered_total` 是检查点内及当前批次成功登记的任务数，不等于新任务行数或已编码数；`excluded_total` 是周期内排除量；`pending_registration` 是已选出但未成功登记量。`resumed` 和 `recheck_required` 分别提示恢复与回退；`invalidated` / `save_failed` 不再附带可能过期的计数。检查数不是照片总数或唯一资产数。

合成恢复测试：第一轮检查并保存 2；重新打开 Catalog 后第一条进度为累计 2、本轮 0、已保存 2；再检查 2 时为 4 / 2 / 2，提交后为 4 / 2 / 4，最终为 6 / 4 / 6。原 `report.checked` 第二轮仍为 4。登记后 CAS 拒绝和写入异常均不增加已保存数，前者终态经实际 refresh 流程保留提示。

## 验证和复核

- 用户指定组合及新增测试：`final2.xml` **223 项通过**；最终前端和分类增量 `closeout.xml` **132 项通过**。二者是覆盖不同时间点的组合证据，不称作单次完整全仓回归。
- 其他受影响前端、打包与人脸恢复组合 `extra.xml` **169 项通过**；此前一次新增共享资产测试预期错误已修正，原始失败与复测 JUnit 保留在 `test-results/P4-LIBRARY-CLASSIFICATION-PROGRESS-A/`。Ruff、Python 编译、Node 语法及 `git diff --check` 通过。
- SQLite trace 验证状态发布和快照期间 SQL 数为 0；代码复核确认新增计数折叠无 SQL。正常路径新增数据库读写均为 0；原 CAS 被拒绝后取消了原有一次必然无法正常推进的重复提交尝试，不改变成功路径提交频率或持久化格式。
- 实际独立复核模型 GPT-6.2-Sol / low：发现的 CAS 失效后旧速度、异常文案、全局根变化提示和终态提示被 final_checks 覆盖问题均已修复并复审，未发现剩余 P1/P2。复核未代替真实图库验收。
- 浏览器：隔离代码副本和项目内合成图库，真实启动器单次会话进入后，从图库卡点击“继续建库”；观察到恢复前保存 2，运行时累计 20、本轮 18、已保存 20，以及恢复说明和正常速度。默认宽度观察了进度区与图库卡；640px 窄窗口观察时已转入编码前复核阶段，未覆盖窄窗口的分类进度。用户随后明确自行完成浏览器验收，仍为 PENDING。使用测试编码器及人工延时，不代表真实模型性能。

## 复现与边界

设置 `PYTHONUTF8=1`、`UV_CACHE_DIR=.uv-cache`，使用项目 `.venv/Scripts/python.exe -m pytest -q` 运行 `tests/integration/test_classification_progress.py`、`test_classification_checkpoint_resume.py`、`test_p4_02y_i_source_build.py`、`test_p4_02y_library_refresh.py`，以及 `tests/unit/test_refresh_progress_state.py`、`test_api_refresher_queue.py`、`test_refresh_pause.py`、`test_build_status_accuracy.py`、`test_face_resilience.py`；指定项目内 `--basetemp` 与 `--junitxml`。增量运行 `tests/unit/test_api_frontend.py` 与人脸恢复、打包测试；原始结果保存在忽略目录。

未测真实图库、真实 GPU、真实应用重启、所有模型/文件变动组合的实际浏览器表现或容量延迟；暂停不意味着未提交批次已保存，编码阶段原有重新选择行为未更改。

用户授权提交时，HEAD 已前进至 `6c10581`，其日期导航改动涉及共享前端；分类、前端与日期导航交叉测试 `post-date.xml` 135 项通过。无关的未跟踪任务卡未纳入本次提交。
