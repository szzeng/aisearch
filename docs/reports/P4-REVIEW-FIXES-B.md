# 项目检查第二批修复

基线 51653ac。保留现有搜索接口、模型、索引与数据库结构。用户负责浏览器验收，本批仅运行 CLI 和隔离合成数据。

## 实现与边界

- 排名会话保留精确范围总量和原有分页摘要，跳过最多 5000 个未使用的范围 ID。实际命中仍逐项复核。纯筛选及直接调用默认仍取 ID。页面只在实际候选、文字或向量达到上限、纯筛选截断时提示，向量扫描中断单独提示。
- 普通、地点组合、上传图片和以图搜图复用断开监听。排队和 SQLite 沿用原取消机制，上传暂存、模型调用、全文索引批次、向量块与回退、会话发布增加停止检查。已进入的模型或索引调用会等其返回，轮询和发布之间仍有时间窗口。
- 视频目标用左连接读取当前版本且处理器匹配的 READY 帧。保留现有资产顺序与 LIMIT，分组后每组再查一次并核验缓存。固定样本 9 个候选中有过期版本、旧处理器和一项中途换帧，保留原来 6 个目标，视频元数据 SELECT 从 16 次降到 2 次。不同帧组数增加时仍按组复查。

## CLI 证据

原始 JUnit、失败记录和临时计时脚本在本地 test-results/review-fixes-b/。初始 9 项复现后修复。独立 gpt-6.2-sol / low 复核发现图片暂存期间取消和向量达到上限提示有遗漏，补测修复后复看确认关闭。全文索引测试按每批 1 项运行，禁用批间回调的反证会错误清空剩余 2 项，正式实现保留两项并在下次查询恢复。

在同一合成库交替开关范围 ID 读取，每种预热两次后取 10 次中位数。单条命中的文字 search_assets 在 6000 条时从 5.65 降至 1.76 ms，在 30000 条时从 12.90 降至 8.58 ms。命中和范围摘要相同。此项不含模型、网络和页面渲染，不能外推真实图库延迟。

~~~powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:PYTHONPATH="$PWD\src;$PWD"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$env:HF_HUB_OFFLINE="1"
$env:HF_HOME="$PWD\.tmp\qwen-query-hf"
$integration = "p2_search_api p2_search_authority p2_search_channels p2_search_endpoint p2_search_image p2_search_rerank_endpoint p2_search_topup p2_search_projection p3_person_search_filter p4_perf_search_stream p4_perf_catalog_reads search_candidate_recheck search_text_mode p4_search_similar_asset p4_place_search_flow p4_search_nl_ux p4_search_collection p4_favorites_search p4_search_time_browse core_search_reliability core_api_responsiveness p4_video_person_face face_resilience_recovery" -split ' ' | ForEach-Object { "tests/integration/test_$_.py" }
$unit = "p4_video_hd_mapping face_resilience p4_search_intent_unified p4_search_nl_parse p4_02y_w_search_capacity p2_search_sessions p2_search_contracts search_ux_simplify search_text_mode_ui search_perf_diagnostics search_session_resume search_pipeline_perf search_history_unify_ui p4_search_similar_asset_ui p4_search_nl_ui" -split ' ' | ForEach-Object { "tests/unit/test_$_.py" }
uv run --no-sync python -m pytest -q --junitxml=test-results/review-fixes-b/final.xml --basetemp=.pytest-tmp/review-fixes-b-final $integration $unit
uv run --no-sync python -m pytest -q --junitxml=test-results/review-fixes-b/web.xml --basetemp=.pytest-tmp/review-fixes-b-web tests/unit/test_api_frontend.py tests/unit/test_photo_view_info_ui.py -k "packaged_assets_are_readable or page_assets_are_packaged or shipped_shell_has_no_external_reference_or_credential or frontend_reaches_data_only_through_the_protected_api or all_photo_pages_load_the_versioned_shared_viewer"
~~~

定向组合 514 项通过，退出 0，无跳过。强化全文索引批次用例后单独重跑通过，退出 0。改动 Python 文件的 Ruff、search.js 的 node --check 和 git diff --check 通过。

补充资源组合 15 通过，1 失败（退出 1）。test_photo_view_info_ui.py 第 37 行要求首页 app.js 以旧版本串开头。用 51653ac 原始页面和测试在独立目录同样失败，搜索页脚本前缀检查通过，本批未改首页或放宽断言。未做全仓、浏览器、真实库、GPU 或 Windows 打包验收。
