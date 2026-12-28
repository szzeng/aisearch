# 项目检查第一批修复

基线 d74a4d1。按用户要求只用 CLI 验证，未启动浏览器或访问真实图库。

## 改动

- 备份时按 1 MiB 块读取源文件，同时计算摘要并写入暂存目录。核对源长度和修改时间，全部复制完后按源清单独立复读校验暂存文件，再写清单并原子发布。保留停机租约、恢复验证及原备份格式。覆盖同长度损坏、截断、后续复制损坏前一文件、失败清理和再次备份。旧备份不会被自动修复。
- 原图 GET/HEAD 在目录工作线程读快照，文件检查与打开有独立的两个并发名额。正文复用已核验的文件句柄，发送前核对位置、资产和媒体类型，变化时返回 409。保留 Range、条件请求、路径检查、断开清理与分块传输。复核提示的预览槽位争用、二次快照期间路径替换已处理。未承诺防止读取过程中其他程序对同一打开文件原地写入。
- 收藏读取失败时停止自动重试，可点击恢复。失败状态随可见 ID 回收，明确失效、已知结果和查看器变更可刷新。保留每批 100 个 ID 和正在查询的 ID 去重。五个页面同步更新资源版本。
- 随机换批抽空后清掉空候选，保留当前批次，允许调整数量并重新抽取。恢复历史状态时忽略无有效 ID 的空批次。已抽到非空 ID 而读取详情失败时仍重试原批次。

## CLI 验证

在仓库根目录用 Python 3.12.10 和 Node 运行。原始 JUnit 在 test-results/review-fixes-a/。

~~~powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:PYTHONPATH="$PWD\src;$PWD"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$env:HF_HUB_OFFLINE="1"
uv run --no-sync python -m pytest -q --tb=short --disable-warnings --junitxml=test-results/review-fixes-a/affected2.xml --basetemp=.pytest-tmp/review-fixes-a-affected2 tests/unit/test_p4_05_backup_restore.py tests/integration/test_p4_05_backup_restore.py tests/integration/test_api_files.py tests/integration/test_core_api_responsiveness.py tests/integration/test_api_access.py tests/integration/test_p4_video_media.py tests/unit/test_p4_random_browse.py tests/integration/test_p4_random_browse_api.py tests/unit/test_p4_favorites_ux_b_ui.py tests/integration/test_p4_favorites_ux_b.py tests/integration/test_p4_favorites_core.py tests/integration/test_p4_favorites_search.py tests/integration/test_api_frontend_routes.py tests/unit/test_shutdown_stream.py tests/unit/test_photo_export.py tests/integration/test_photo_export_api.py tests/integration/test_live_photo_discovery.py
uv run --no-sync python -m pytest -q --tb=short --disable-warnings --junitxml=test-results/review-fixes-a/web.xml --basetemp=.pytest-tmp/review-fixes-a-web tests/unit/test_api_frontend.py -k "packaged_assets_are_readable or page_assets_are_packaged or shipped_shell_has_no_external_reference_or_credential or frontend_reaches_data_only_through_the_protected_api"
~~~

两组分别 237 与 15 项通过，退出码均为 0，无跳过。改动的 Python 文件 Ruff、三个 JS 文件 node --check 与 git diff --check 通过。独立 gpt-6.2-sol / low 复核及修复后复看无剩余阻塞。未运行全仓或 Windows 打包。

改动前 before.xml 六项失败。首次修复后 target.xml 暴露 Node 测试桩引用 PAGE_SIZE 的作用域错误，修正后 target2.xml 六项通过。affected.xml 中两个维度测试引用原快照函数名，恢复该入口并独立实现原图快照。extra.xml 的 Windows 已打开目标替换和 ASGI 测试作用域问题改为先移走旧名再换入新文件、补全 HTTP 类型，extra2.xml 三项通过。最终扩大组合覆盖上述节点。

## 浏览器待用户验证

1. 普通浏览或搜索里收藏、取消收藏，再从查看器返回看心形状态。若状态读取失败，观察是否停下，点击能否重试。
2. 随机浏览已有一批时换批。若未抽到，原批仍在，能改数量并重新抽取。
3. 打开原图或拖动视频进度，留意同时翻页的响应。真实慢盘、窄窗口显示及大库性能没有实测结论。
