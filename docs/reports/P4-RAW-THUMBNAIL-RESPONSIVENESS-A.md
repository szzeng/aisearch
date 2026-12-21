# P4-RAW-THUMBNAIL-RESPONSIVENESS-A 报告

状态：IMPLEMENTED / VALIDATION PENDING。基线 `771d6228f74db50e8977ea352470d3339bcf5403`；不提交、不推送，浏览器由用户最后验收。

## 实施与入口审计

- CR2、ARW 共用进程内 RAW 槽；完整图像解码、渲染/推理及关闭期间最多持有一张。前台/后台分别 FIFO，前台最多连续三次后让等待中的可运行后台通过；暂停后台暂时不参与选择，取消和退出可在等待时检查。正在运行的解码不强制中断。
- 按需缩略图、预览与人脸裁剪走前台；建库、地点预热、人脸、OCR、语义编码及格式探测默认为后台。详情尺寸/人脸几何探测的交互路径设为前台；CR2 尺寸也接入槽。普通媒体和 RAW 在 API 的异步准入及媒体生成槽分开，按实际候选遇 RAW 时可重新进入 RAW 通道；排队不无界占用线程。客户端断开及关闭会通知等待者，已执行的线程结束后才释放许可。单次磁盘/LibRaw 调用本身不可强制中断。
- 成对生成一次解码两种 JPEG，图像关闭后在槽外发布及维护成功标记；为保留取消时不消耗历史格式恢复机会，一次性格式恢复 claim 仍在取得槽且复查后执行。按产物路径短期协调正在发布或记录失败的生产者；等待后重查已发布缓存，失败或取消释放协调状态。保留现有媒体 single-flight、缓存版本及失败恢复。
- 查看器补完整 RAW 生命周期保护；预览缓存等待后复查，选中缓存后消失则按原来源重试并核对身份。普通 JPEG/HEIC 不进入 RAW 槽。未修改 schema、解码画质、版本或真实图库。

## 自动化验证

- 媒体、CR2/ARW、API 文件及缓存：`test-results/raw-combined-20261221.xml`，108 通过、退出码 0。包含发布期间其他 RAW 可取得槽、同产物等待及客户端断开。
- 刷新暂停、人脸、OCR、HEIC 和解码：`test-results/raw-affected-refresh-face-ocr.xml`，296 通过、退出码 0。
- 最终受影响详情尺寸、取消关闭、人物图片、建库暂停和 RAW 调度组合：`test-results/raw-api-dimension-refresh-final.xml`，196 通过、退出码 0。RAW 生命周期最终增量 `test-results/raw-scheduler-final.xml`，24 通过；API 通道重入 `test-results/raw-api-reroute.xml`，1 通过。API 重入使用注入的重新分流信号及 JPEG，生成器层另验证 RAW 拒绝/重入；不是实际 RAW 端到端证据。
- 最终修改的 Python 文件 ruff、`git diff --check` 通过。上述为重叠的组合与增量证据，不相加、不声称最终一次全量回归。无依赖、迁移语义、发布或无法界定的基础设施变更，不触发完整套件。
- 中间 `raw-pair-stage.xml` 一项失败暴露发布错误被错误吞掉，已恢复原异常语义并在 `raw-pair-stage-fix.xml` 复跑；`raw-api-dimension-refresh.xml` 三项失败包括测试桩签名和请求上下文不匹配，修正后 `raw-api-failure-fix.xml` 暴露全部 asyncio 任务取消时过早释放槽，改用不可被全任务取消直接标记完成的 executor future 并保留 drain，`raw-api-failure-fix2.xml` 及最终组合复跑通过。原始失败 XML 保留。

复现：项目根目录设置 `$env:PYTHONPATH="$PWD;$PWD\src"`，使用 `.\.venv\Scripts\python.exe -m pytest -q` 加上上述 XML 对应的测试文件、独立 `--junitxml=test-results/<名称>.xml --basetemp=.pytest-tmp/<名称>`；完整调用范围见本次工作记录和 JUnit。测试仅访问隔离合成数据。


主要组合复现（设置 `$env:PYTHONPATH="$PWD;$PWD\src"` 后，使用不同的 XML 和 basetemp 以保留既有证据）：

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/unit/test_decode_resource_lifecycle.py tests/unit/test_media_generation_singleflight.py tests/unit/test_place_cover_warmer.py tests/unit/test_p4_cr2_media.py tests/unit/test_p4_arw_media.py tests/integration/test_api_files.py tests/integration/test_catalog_media.py tests/integration/test_p4_heic_pipeline.py --junitxml=test-results/raw-repro-media.xml --basetemp=.pytest-tmp/raw-repro-media
.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_core_api_responsiveness.py tests/integration/test_p4_person_image_frames.py tests/unit/test_p3_persons_read.py tests/integration/test_p3_face_thumbnail.py tests/unit/test_refresh_pause.py tests/integration/test_p4_02y_library_refresh.py tests/unit/test_decode_resource_lifecycle.py --junitxml=test-results/raw-repro-refresh.xml --basetemp=.pytest-tmp/raw-repro-refresh
```

## 独立复核与待验

独立 GPT-6.1-Sol / low 静态复看调度、后台进展、发布失败、API 分流及关闭，没有发现新增代码阻断；复核者未自行运行测试。API 重入为注入信号，不代表真实 RAW 全链路。

未获明确授权扫描真实图库，未取得优化前后相同硬件和 50–100 张真实 RAW 的 CPU、峰值内存、磁盘、页面 API P95、缩略图、查看器、单张/总时间和暂停延迟，也未确认浏览器主线程是否是主要瓶颈。用户负责最后浏览器验收；其和真实压力测试均为原卡必需项，P95 ≤ 空闲基线 2 倍尚未验证，不能标记 PASS 或宣称体验目标达成。真实退出、长时连续竞争和真实 CR2/ARW 解码质量/性能仍待验证。
