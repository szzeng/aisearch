# P4-HDD-GPU-RESPONSIVENESS-A

基线 `74720b52`。处理建库占用 GPU 时搜索长期等待，以及机械盘上的媒体访问阻塞 API 事件循环。

## 实现

- 前台模型适配器锁、优先标记和跨进程执行槽共享从首次进入模型等待路径起算的 60 秒额度，沿用后台等待上限。等待时最多每 100 毫秒检查一次请求取消。超时返回既有的 `RUNTIME_CAPABILITY_UNAVAILABLE`，附 `MODEL_RESOURCE_BUSY` 和 `retryable=true`。成功、超时和取消均清理相应标记与持有的锁。
- 媒体访问使用独立的两槽缓存访问队列，以及既有的原图检查、生成和裁剪队列。网格缓存缺失时只通过现有原图守卫，省去重复可达性探测。查看器详情使用媒体工作线程自有的只读 Catalog，保留原有 SQLite 快照及媒体状态。保留已有缓存命中、GET/HEAD、ETag、离线缓存与原图身份检查。
- 模型冷启动、已进入的推理和系统 I/O 保留既有执行与恢复策略。此次限制前台的锁等待，隔离阻塞性的媒体访问。未将人脸或 OCR 迁入子进程。
- 独立审查实际使用 GPT-6.2 Sol / low。按审查结论补齐跨阶段共享时限、适配器身份复核与查看器详情。复看无阻断。

## 证据

- 使用 Windows、Python 3.12.10 和合成图库。占用两个搜索线程后取消，无需 GPU 的后续查询在 GPU 槽释放前即可获得搜索线程。分别持有适配器锁、标记和执行槽，确认请求有限等待、返回可重试状态并能再次搜索。虚拟时钟验证各阶段共用额度。
- 暂停两个冷缩略图的原图检查，已缓存缩略图和健康检查返回 HTTP 200。慢缓存检查中的查看器详情也允许健康检查先返回。释放模拟 I/O 后请求完成。结论限于工作隔离和有界等待。
- 包装冒烟脚本中搜索、缩略图可用性头和离线缩略图已有契约覆盖，现有路线、字段和文件格式沿用。源码 CLI 检查受影响面。
- 浏览器由用户验收。待观察建库期间搜索忙碌及重试、网格缩略图和查看器打开。真实机械盘、GTX 1660、真实图库和 Windows 发布包未实测。

## CLI 复测

组合证据共 839 项通过、4 项缺少固定 OCR 权重跳过、1 项扩展用例在基线同样失败。各轮的实际记录如下。重复节点按最新一轮结果计算。

| 运行 | 通过 | 失败 | 跳过 | 退出码 |
| --- | ---: | ---: | ---: | ---: |
| 受影响组合 `hdd-gpu-affected-20261230-133234-324.xml` | 658 | 1 | 4 | 1 |
| 媒体及查看器复测 `hdd-gpu-media-final-20261230-133338-098.xml` | 248 | 0 | 0 | 0 |
| 搜索与候选索引复测 `hdd-gpu-search-final-20261230-133512-828.xml` | 92 | 1 | 0 | 1 |
| 等待、断开与资源清理复测 `hdd-gpu-wait-final-20261230-133556-356.xml` | 77 | 0 | 0 | 0 |
| 候选索引隔离基线 `hdd-gpu-baseline-20261230-145601-673.xml` | 0 | 1 | 0 | 1 |

受影响组合和单节点复跑 `hdd-gpu-http-check-20261230-133459-683.xml` 中，新加的 HTTP 断言误读错误响应层级。按现有顶层错误字段修正后，搜索复测覆盖了超时、可重试状态和释放后的成功请求。等待复测使用断开检测替换了直接取消任务的场景，验证 HTTP 499 和两个工作线程回收。

扩展用例 `test_candidate_rechecks_scope_when_scan_restores_a_skipped_position` 在源码修复前后均因同一断言失败。扫描恢复位置后筛选版本从 3 增至 4，用例期望版本保持 3，候选任务因此进入 FAILED。此项属于候选索引恢复的已有失败，扫描和筛选版本逻辑不在本卡变更内。

按[日常验证](../testing.md)设置项目内临时目录和隔离数据根后，可直接复跑关键流程。其他组可通过原始 JUnit 的 `testcase/@classname` 找到相应测试文件。

```powershell
.venv/Scripts/python.exe -B -m pytest -q tests/integration/test_api_files.py tests/integration/test_p4_perf_catalog_reads.py tests/integration/test_p2_search_endpoint.py tests/unit/test_ocr_background_slot.py --junitxml=test-results/hdd-gpu-local.xml --basetemp=.pytest-tmp/hdd-gpu-local
.venv/Scripts/python.exe -B -m ruff check $(git diff --name-only -- '*.py')
git diff --check
```

分开提交前，在仅含 P0 的隔离源码复跑了 8 项核心回归。首轮发现并发测试只等待一个后续查询就检查两个线程，偶发过早断言。调整为两个查询均获线程后再检查，复测 8 项通过，退出 0。原始记录为 `p0-commit-20261230-162521-333.xml` 和 `p0-commit-retest-20261230-162554-335.xml`。
