# P4-RAW-FOREGROUND-PROMOTION-A 报告

状态：IMPLEMENTED / VALIDATION PENDING。基线 `8a89f7ec0b82aa1a22679b5c7ef2582c71c2229f`。用户负责浏览器验收；独立复核及修复后复看已完成。

## 问题与实现
后台地点封面占据同一图库、缓存目录及 `(kind, asset_id)` single-flight 后，可能等待后台媒体槽或 RAW 处理槽；前台先等待同一标记，无法进入 RAW 前台队列。现用任务记录共享提升信号和结果；前台等待者提升原任务，媒体槽尚未取得时切换到现有前台槽，持槽后正常释放；RAW 排队阶段移动原 ticket 到前台队尾，队列选择前处理提升，原前台 FIFO 和三次前台后的后台让行规则不变。已经解码的任务不被中断。发布后成功等待者直接返回，由路由复查产物；异常或取消后清理记录并允许等待者重新取得执行权。任务状态记录等待媒体、生成、等待 RAW、RAW 处理、处理后发布阶段和结束；它们用于观察，不替代发布协调或产物状态的权威检查。

保留既有媒体槽、线程池和 RAW 串行上限；不修改数据库、缓存版本或解码质量。RAW 处理中不强制停止；等待时定期检查 shutdown。前台提升唤醒 RAW 队列；媒体槽等待最多以原 100ms 轮询间隔察觉提升，未承诺真实设备延迟。队列提升按已进入前台队列的 FIFO 排在队尾，公平计数不重置。

## 验证
`UV_CACHE_DIR=.uv-cache uv run pytest -q tests/unit/test_media_generation_singleflight.py tests/unit/test_decode_resource_lifecycle.py tests/unit/test_place_cover_warmer.py tests/unit/test_p4_arw_media.py tests/unit/test_p4_cr2_media.py tests/unit/test_media_cache.py tests/unit/test_refresh_pause.py tests/integration/test_api_files.py --junitxml=test-results/raw-promotion-final-rerun.xml --basetemp=.pytest-tmp/raw-promotion-final-rerun`：125 passed，退出 0；覆盖同票据提升、后台媒体槽受阻、多个前台复用、运行中解码、失败重试、退出、地点封面、RAW 缓存发布及 FIFO/三次前台后后台进展。合成生成器与现有 RAW 测试验证去重，不构成真实图库解码计数或时延证明。ARW 故意损坏 EXIF 样本产生一条 Pillow warning。

首轮指定组合 33 passed。更宽的第一次最终组合 124 passed / 1 failed：新增测试释放解码前未确保第二个线程已加入等待，导致它可能在任务结束后才开始；修正为确认等待者加入后再释放，完整组合重跑 125 passed。原始 JUnit 保存在忽略目录 `test-results/`。Ruff、Python compileall 和 `git diff --check` 通过。无依赖、迁移、发布或无界共享改动，本任务不触发全量回归。

## 待完成
用户实际浏览器验收待完成。真实 RAW、硬件争用、真实退出和端到端性能未测；这些不由合成测试代替。若复核发现并发、缓存状态或退出问题，需在本任务内修复并复验；当前不声称已通过最终验收。

## 独立复核与修复（2026-12-22）

独立 GPT-6.2-Sol / low 只读复核及修复后复看，最终未发现阻断项。发现并修复：

- 提升与信号量获取竞争：获取后在 single-flight 锁下重新核对当前目标槽，过时的后台或普通前台槽立即释放并重新等待。
- RAW 票据提升与选择及 FIFO 竞争：在 RAW 调度锁内设置信号并移动原票据，提前提升的任务直接进入前台队列；不更改三次前台后让行规则。
- 正常返回并不一定代表有缓存：真实生成器根据结果区分已发布与未产出；未产出时允许前台接管，调用方仍复查权威产物状态。
- 已取消的等待者不再提升任务；single-flight key 加入图库及数据目录身份，防止同进程不同图库错误复用。

复核中先用确定性测试复现后台槽竞争，失败证据 `test-results/raw-promotion-review-repro.xml`；修复后增加 RAW 锁内提升、前台 lane 升级、未发布接管、不同图库、已取消等待者及提升票据取消释放覆盖。最终执行上节同一测试组合，改用 `--junitxml=test-results/raw-promotion-review-final.xml --basetemp=.pytest-tmp/raw-promotion-review-final`，**132 passed，退出 0**；Ruff、compileall、`git diff --check` 通过。独立复核为只读，测试由主执行者运行。真实 RAW、硬件争用和用户浏览器验收仍待完成。
