# Qwen 相册查询指令

2026-12-28 · 已默认启用。用户试用后反馈未感到明显改善，未提供逐条对照数据，按用户要求保留本次改动。

[官方模型卡](https://huggingface.co/Qwen/Qwen3-VL-Embedding-2B)建议按任务定制英文指令。本项目在搜索层扩写 Qwen 的文字输入，使用下列自拟前缀，换行后接原查询。图片与视频封面使用同一检索路径。

> Retrieve images from a personal album that visually match the user's description, focusing on the main subject, objects, actions and scene.

清单中的系统指令参与空间指纹，保持原样。原版 512 维、EXIF v2 512/1024 维在现有索引上生效。缓存键使用实际扩写文本。关键词匹配、意图解析、图片输入、CLIP、权威筛选与分页沿用原值。正常重启更新后的源码即可，未启动用户图库或改动索引。

## 验证

在项目根目录以 Python 3.12.10、项目本地缓存和临时目录运行。

~~~powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
uv run --no-sync python -m pytest -q --junitxml=test-results/qwen-query-album.xml --basetemp=.pytest-tmp/qwen-query-album tests/integration/test_p4_embedding_provider_flow.py::test_the_selected_provider_serves_search_and_reports_the_strong_match_statistic tests/unit/test_p4_search_intent_unified.py tests/integration/test_p2_search_channels.py tests/integration/test_p2_search_authority.py tests/integration/test_p2_search_endpoint.py::test_reused_query_vector_rechecks_the_full_filter_scope tests/integration/test_p2_search_endpoint.py::test_chinese_content_search_reaches_encoder_once_and_preserves_manual_filter tests/integration/test_p2_search_endpoint.py::test_paging_walks_one_frozen_order_without_repeats_or_gaps tests/unit/test_p4_embedding_provider.py tests/unit/test_search_perf_diagnostics.py tests/integration/test_p4_place_search_flow.py
~~~

改动前 EXIF v2 仅收到原词，新增断言如期失败。最终 157 项通过，无跳过，退出码 0。五种模型配置的合成 API 请求覆盖普通搜索、纯文字、搜索页同词复用与上传图片，编码桩只收到一次预期文字。Ruff 和 diff 检查通过。独立 gpt-6.2-sol / low 复核未发现阻塞，按其建议将措辞调整为兼顾视频封面的 images，调整后重跑上述组合。

扩大验证时将上述首个测试节点改为整个 test_p4_embedding_provider_flow.py，输出和临时目录后缀换为 complete。包含原定向范围在内共 179 通过、1 失败，退出码 1。唯一失败 test_candidate_rechecks_scope_when_scan_restores_a_skipped_position 在未改的 e544934 隔离源码及原测试上同样失败（qwen-query-baseline.xml，退出码 1）。CLIP 候选任务重扫时筛选版本从 3 变为 4，测试预期保持 3，导致任务状态为 FAILED。该场景不调用 Qwen 查询，保留失败及原断言，未改扫描行为。

前缀增加固定输入长度，未增加模型调用或 SQL。未跑真实模型或用户图库，未证明质量和延迟收益。无 UI、持久化、API 字段或依赖变化，未运行全仓与打包验收。
