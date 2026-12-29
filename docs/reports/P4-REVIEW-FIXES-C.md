# 项目检查第三批修复

2026-12-29。基线 51653ac，工作区另有 B 批改动。按用户要求用 CLI 和项目内隔离数据验证。保留搜索排序、模型、页面、数据库结构和维护授权方式。

## 实现与证据

| 路径 | 变化 | 合成检查 |
| --- | --- | --- |
| 精彩事件 | 发布前校验并释放旧快照，分组取 64 行检查取消。已验证的新快照只在同一事务内复用，返回前再检查取消。继续保留 400 条扫描预算、旧快照校验与事务回滚 | 首次发布免去两次新快照读取。3,000 张、120 个事件和 7 个窗口，复用同一待发布数据库，交替执行基线和新版各 8 次，去掉各自前两次，发布请求中位数 9.55 → 8.96 ms。返回结果相同 |
| 扫描 | 枚举和读取元数据时每 128 次检查点调用或时钟经过 100 ms 检查暂停、取消和续租。每 1,024 项排序并按原键归并 | 300 项目录可在首个文件入库前取消。模拟每项耗时 20 秒、租约 60 秒，4 项扫描成功。2,502 个名称跨块顺序一致 |
| 缓存清理 | 已有 storage clean 负责孤立产物。首次遇到到龄产物才在独立连接上为规范化 URI 建 SQLite 临时索引，涵盖全部元数据状态。索引异常时相关文件不列为可清理，返回 partial。删除前仍逐项查当前引用、文件身份与 RAW 保护，保留停机确认及双锁 | 32 个候选从 32 次引用表扫描降到 1 次。5,000 行引用、200 个文件，盘点 4 次去掉首轮，中位数 374.92 → 53.51 ms，100 个候选逐项相同。盘点后新增引用能阻止删除 |
| 备份 | 逐目录按原路径次序遍历，增量写出 JSON 清单和 CLI JSON。保留源摘要、整批复制完成后的复读、成员返回值和原子发布。拒绝链接、联接及备份目录嵌套到被复制目录，兼容可选根是普通文件 | 实际创建两份隔离备份，各 2,401 个成员，清单逐项相同。tracemalloc 单次 Python 峰值 5,935,675 → 3,140,498 字节，耗时 5.74 → 5.80 秒。另有独立恢复和损坏拒绝用例 |

事件仍需组装并序列化完整快照，单次系统调用、完整校验或 JSON 编码期间无法立即暂停。目录仍保留当前目录项，备份仍保留成员列表。清理首次建临时索引需遍历全部产物元数据，可能使用临时磁盘，真正删除仍有每批至多 1,000 项的实时复核。计时包含本地环境噪声，仅为合成观察，不证明真实慢盘、大库、SQL 75 ms 或发布性能达标。

## 回归与复核

- 初始 5 项复现，补充发布取消后 6 项修复通过。独立 gpt-6.2-sol / low 复核发现可选根是文件的兼容问题并建议补测。修正可选根和渲染后取消，增加跨块顺序、嵌套拒绝、索引故障与事务回滚，11 项通过。
- 首轮扩大组合 589 通过、2 失败，退出 1。两项均在 51653ac 复现。快扫自 6ce7e53 保留未变化文件的已确认创建时间，更新测试同时验证无哈希保留及实际替换后重哈希、清除旧值。存储 UI 测试给 Node 虚拟环境补 window 绑定，原 DOM 断言不变。
- 强化事件水位验证时，真实更改时间使预览中间项从 25 变为 1，初次沿用旧预览的 3 项断言失败。改为核对精确新预览和更高水位。读取候选、更新水位、渲染三处取消时均验证旧快照与旧水位不变，重试成功。两项历史用例及三项取消均复验通过。独立复核再次核对通过。

最终受影响组合一次运行 596 项全部通过，无失败、错误或跳过，退出码 0，见 test-results/review-fixes-c/final.xml。另有合成对照 3 项通过，见 cost.xml、peak.xml。改动的 Python 文件 Ruff 与 git diff --check 通过。

## 复现

~~~powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:PYTHONPATH="$PWD\src;$PWD"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$env:HF_HOME="$PWD\.tmp\qwen-query-hf"
$env:HF_HUB_OFFLINE="1"
$events=Get-ChildItem tests/unit/test_photo_events_*.py | ForEach-Object { $_.FullName }
uv run --no-sync python -m pytest -q --tb=short --disable-warnings --junitxml=test-results/review-fixes-c/final.xml --basetemp=.pytest-tmp/review-fixes-c-final tests/integration/test_catalog_scan_streaming.py tests/integration/test_catalog_scan.py tests/integration/test_p4_02y_fast_scan.py tests/integration/test_p4_02y_library_refresh.py tests/integration/test_p4_02y_i_source_build.py tests/integration/test_p4_library_video_exclude.py tests/unit/test_refresh_pause.py tests/integration/test_p4_source_build_pause_face.py tests/unit/test_p4_05_backup_restore.py tests/integration/test_p4_05_backup_restore.py tests/integration/test_p4_storage_gc.py tests/integration/test_p4_storage_gc_b.py tests/integration/test_p4_storage_ui.py tests/unit/test_p4_storage_ui.py tests/integration/test_photo_events_api.py tests/integration/test_photo_events_enrichment.py tests/integration/test_photo_event_locations.py $events
~~~

原始失败、JUnit 与临时测量脚本在 test-results/review-fixes-c/。计时使用基线 git show 或 .tmp/review-c-51653ac/ 下从该提交取出的原模块。未做全仓、Windows 打包、真实图库或浏览器测试，未执行真实清理。
