# P4-LIBRARY-CLASSIFICATION-RESUME-A 报告

状态：IMPLEMENTED / VALIDATION PENDING。用户自行浏览器验收；两项任务回归失败在原基线复现，未作 PASS 结论。

## 实施

- 使用 metadata 保存来源与全局独立分类断点，校验模型、选择规则及来源根身份；候选登记成功后才提交游标，版本比较防止并发失效被覆盖。数据库任务及索引仍是成果依据。
- 位置观察、绑定和缺失对账与检查点失效同事务提交；新位置绑定到旧共享资产会回退，新增资产在游标后只转为 PARTIAL。来源删除清理来源断点并回退全局断点；视频封面恢复也会回退受影响来源及全局断点。
- 全局语义建库使用独立范围和入口；根集合在扫描前捕获，完成标记在校验检查点与根身份的事务内写入，防止中途新登记来源被误标。其他建库阶段保留原范围。
- 轻量来源摘要按一次 metadata 查询提供来源和全局分类状态，在同一读快照校验根与模型；来源卡使用权威摘要，历史统计不覆盖分类状态。未增加轮询器。
- 应用户明确要求修正 AGENTS.md 仓库路径。未访问真实图库、未发布；用户后续明确授权提交并推送。

## 验证与复核

- 受影响组合 `final3.xml`：444 项，442 通过、2 失败。两项在 `ac4b578` 独立工作树重现：`test_the_sources_page_wires_the_refresh_entry` 仍期望旧文案“同步变化”；`test_fast_refresh_backfills_creation_without_hashing` 的未知创建时间断言在基线亦失败。未改弱测试或将其记作通过。
- 最后对来源摘要一致性和 UI 状态合并的增量 `last.xml`：147 项通过；与上面的组合按变化范围联合使用，不称为最终完整套件通过。其他中间失败、基线复现和增量均保留原始 JUnit。
- 新增合成用例覆盖连接重开、两次中断和中途变化、任务登记后注入故障、回退事务、CAS、全局/单库、共享资产、追加、删除、样本溢出、全排除、模型/规则变化、视频封面恢复及新增来源竞争。完整链路重开的是 Catalog 连接，未模拟真实应用进程退出。
- 打包相关单元测试 49 项通过；已核查 `tools/diagnostics/packaged_api_smoke.py` 的刷新入口，未实际打包。Ruff、Python 编译、Node 语法和 `git diff --check` 通过。
- 最终独立复核实际使用 GPT-6.2-Sol / low。初审发现全局入口、来源权威状态、视频封面失效和新增来源竞争问题，均已修复；复审及一致性增量复看未发现剩余 P1/P2。

## 性能与边界

- 分页上限沿用现有设置，检查点按最多约 1024 个已检查候选保存；合成测试记录从安全游标继续及确认向量不重复编码。编码阶段现有重新选择仍可能从零检查未确认或已排除候选，不能声称整个建库过程不重复检查。
- 三张合成 JPEG 连续执行两次 Live Photo 建库检查：Google 每次检查 3 个位置，实际 JPEG 文件打开数首次 3、再次 0；Apple 每次检查 3 个位置，本夹具无 MOV 候选，未覆盖真实 MOV 文件读取。完整目录枚举和 Live Photo 全范围位置检查保留。
- 真实图库、真实 GPU、实际进程退出重启、视频缓存发布前后崩溃和用户浏览器均未验证；不作规模或延迟结论。分类统计不代表照片总数或向量确认数。

## 复现

在项目根目录设置 `PYTHONUTF8=1`、`UV_CACHE_DIR=.uv-cache`，使用 `.venv/Scripts/python.exe -m pytest -q` 运行 `tests/integration/test_classification_checkpoint_resume.py`、`test_p4_02y_i_source_build.py`、`test_p4_02y_library_refresh.py`、`test_p4_02y_fast_scan.py`、`test_live_photo_discovery.py`、`test_source_statistics_persistence.py`、`test_api_sources_assets.py`、`test_p4_video_media.py` 以及 `tests/unit/test_api_refresher_queue.py`、`test_refresh_progress_state.py`、`test_api_frontend.py`、`test_p4_video_metadata.py`、`test_release_windows.py`、`test_packaged_startup_diagnostics.py`，指定项目内 `--basetemp` 和 `--junitxml`。原始结果位于 `test-results/P4-LIBRARY-CLASSIFICATION-RESUME-A/`；初次基线对照因 basetemp 父目录缺失产生环境错误，创建后重跑。
