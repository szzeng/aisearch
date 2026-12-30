# P4-MEMORIES-CACHE-IO-A

回忆卡片与预览共用一个专用缓存线程。启动时只读一次持久快照，等待加载的请求不占用公共目录读取线程，单个请求取消不影响其他请求的加载。请求提交快照后即可返回，缓存线程合并待写快照。序列化、临时文件、fsync 和原子替换均在共享锁外执行。

保留既有文件格式、32 项与 64 KiB 上限，以及图库身份、日期、修订、算法版本和非法条目检查。回忆条目按当天或当月复用，并校验图库修订。写盘期间若图库修订更新，未发布的旧快照会跳过。关闭时停止接收新写入，并沿用应用的租约延后释放机制，等进行中的磁盘操作结束。

## 验证

- CLI 最终 116 项通过，退出 0，无跳过。记录为 `test-results/mem-cache-final-20261230-162116-038.xml`。首轮 53 项通过，记录为 `test-results/mem-cache-first-20261230-161946-786.xml`。Ruff 与 diff 检查通过。
- 在合成图库阻塞缓存读取及 fsync，确认时间轴仍可返回。写盘受阻时回忆卡片和预览也能完成。模拟等待加载时单个请求取消，其他请求仍可复用该加载。注入修订推进、坏条目、原子替换失败与预览失败，验证旧快照、回退和已完成结果。应用退出测试用隔离租约，写入释放前不能重复取得租约，完成后可重新取得。
- 独立 GPT-6.2 Sol / low 复核发现损坏条目和同修订失败预览的覆盖缺口，已修复并补回归，复看无阻断。未变化的公开 API、文件格式和发布入口不需调整打包脚本。
- 浏览器由用户验收。真实机械盘、真实图库未测。首个回忆请求仍可能需要等待读取旧缓存。操作系统不返回时，应用沿用退出时保留租约的机制。本轮合成退出测试保持拥有者事件循环运行。

使用[日常验证](../testing.md)的项目内隔离环境复测。

```powershell
.venv/Scripts/python.exe -B -m pytest -q tests/unit/test_p4_photo_memories.py tests/integration/test_p4_photo_memories_api.py tests/unit/test_p4_memories_timeline_ui.py tests/integration/test_effective_time_api.py tests/integration/test_p4_perf_catalog_worker_lifecycle.py tests/integration/test_p4_perf_catalog_reads.py tests/integration/test_photo_events_api.py tests/unit/test_workspace_startup.py tests/unit/test_packaged_startup_diagnostics.py --junitxml=test-results/mem-cache-local.xml --basetemp=.pytest-tmp/mem-cache-local
.venv/Scripts/python.exe -B -m ruff check src/photo_search/api/memories.py src/photo_search/api/context.py src/photo_search/api/routes.py tests/unit/test_p4_photo_memories.py tests/integration/test_p4_photo_memories_api.py
git diff --check
```
