# 第二批 · 慢盘和搜索并发隔离

2026-12-29 · 基线 dd6e89a · [任务卡](../tasks/P4-FOREGROUND-IO-B.md) · IMPLEMENTED / VALIDATION PENDING

## 实现

- 时间轴、状态轮询和其他目录工作保留两个线程。每个使用搜索的图库最多额外启动两个搜索线程，沿用同一请求跟踪、连接归属、取消、队列计时和关停机制。搜索排序、模型与索引不变。并发执行有上限，未另设搜索等待队列长度或新的拒绝响应。读任务之间、CPU、GPU、磁盘与 SQLite 写入仍可能争用。
- 照片预览及缩略图把原盘检查移至有并发限制的媒体线程。复制目录记录后释放事务，慢操作完成再核对记录。热缩略图 verify_original=0 仍跳过原盘。冷图合并首次位置检查和 RAW 判断，生成时保留独立核验。预览直接返回原图时，响应持有核验过的文件句柄。保留转换、离线缓存、条件请求与 HEAD。
- 复核延伸到同一查看器的实况照片详情、播放与人脸缩略图。工作线程需要查询时自持只读连接。实况照片用同一受控句柄完成哈希及范围播放，保留配对和文件位置复核。断开监听增加退出标记。取消后等待实际文件操作完成再归还名额。单次系统读仍需等返回，已打开文件被其他程序原地改写时没有文件系统快照保证。

## 复现及验证

新增 5 项先在修改前复现原盘核验堵塞和两条搜索占满读线程，修改后全部通过。登录后的同进程合成 API 对照沿用[检查报告](P4-PERF-UI-AUDIT-A.md)设置，原盘首次核验注入 400 ms 等待，健康请求计划在第 50 ms 发出。搜索实验在两个请求均进入后保持 400 ms，依次读健康状态和一条时间轴记录。

| 独立场景 | 之前 | 修改后 |
|---|---:|---:|
| 预览开始到健康请求完成 | 420 ms | 59 ms |
| 冷缩略图开始到健康请求完成 | 421 ms | 56 ms |
| 两条慢搜索期间，健康检查和时间轴请求合计 | 431 ms | 13 ms |

每个数字为单次受控观察，不代表图片打开时间或设备延迟上限。另用同步事件断言阻塞保持期间健康检查、时间轴和任务详情仍可返回，排队取消不会启动无用工作，关停先释放搜索连接再关模型。

搜索组合 354 项通过。媒体组合首轮 212 项中 5 项失败，隔离导出 dd6e89a 源码与原测试复现同 5 项。人脸模块调用 _hash_file 已传 check 关键字，两个测试替身仍只收位置参数。仅修正替身签名，保留图像关闭和 RAW 等待取消断言。补测实况配对失效、同大小同时间戳替换、重复取消、响应关闭和流式关停后，最终媒体及并发 220 项通过。另有诊断对照 5 项通过。各最终组合退出 0，无跳过，分组证据，未执行全套回归。Ruff 和 git diff --check 通过。

独立 gpt-6.2-sol / low 复核指出 Live Photo 详情同步检查、断开监听退出及播放重新打开文件的风险。修复并补测后最终复看无阻断。未接触真实图库，未测真实慢盘、GPU、30 万规模或打包环境。浏览器由用户验收，建议检查连续搜索时切回相册、进度刷新、连续打开大图和实况照片播放。

## CLI

Python 3.12.10。原始 JUnit 及日志在 test-results/foreground-io-b/。本机前后对照脚本分别在 .tmp/audit1229/test_audit.py 和 .tmp/foreground-io-b/test_after.py，前者断言旧阻塞，后者断言不再等待。

~~~powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:PYTHONPATH="$PWD\src;$PWD"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$env:HF_HUB_OFFLINE="1"
$env:HF_HOME="$PWD\.tmp\audit1229\hf"
$out="test-results/foreground-io-b"
$search="p2_search_api p2_search_authority p2_search_channels p2_search_endpoint p2_search_image p2_search_rerank_endpoint p2_search_topup p2_search_projection p3_person_search_filter p4_perf_search_stream search_candidate_recheck search_text_mode p4_search_similar_asset p4_place_search_flow p4_search_nl_ux p4_search_collection p4_favorites_search p4_search_time_browse core_search_reliability" -split " " | ForEach-Object { "tests/integration/test_$_.py" }
$intent="p4_search_intent_unified p4_search_nl_parse search_perf_diagnostics search_pipeline_perf" -split " " | ForEach-Object { "tests/unit/test_$_.py" }
$media="core_api_responsiveness api_files p4_perf_catalog_reads p4_perf_catalog_worker_lifecycle p3_face_thumbnail photo_export_api p4_ui_timeline_integration live_photo_discovery" -split " " | ForEach-Object { "tests/integration/test_$_.py" }
$unit="catalog_worker_lock_order decode_resource_lifecycle place_cover_warmer photo_export shutdown_stream" -split " " | ForEach-Object { "tests/unit/test_$_.py" }
uv run --no-sync python -m pytest -q $search $intent --junitxml="$out/search.xml" --basetemp=.pytest-tmp/foreground-io-b-search
uv run --no-sync python -m pytest -q $media $unit --junitxml="$out/final-media.xml" --basetemp=.pytest-tmp/foreground-io-b-final-media
uv run --no-sync python -m pytest -qs .tmp/foreground-io-b/test_after.py --junitxml="$out/after.xml" --basetemp=.pytest-tmp/foreground-io-b-after
~~~
