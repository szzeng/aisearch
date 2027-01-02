# P4-BUILD-FACE-REPLAY · 大图库重复建库的人脸处理

2027-01-02 · [任务卡](../tasks/P4-BUILD-FACE-REPLAY.md) · 基线 `c70bf55c`。另一台电脑的「在路上」扫描复用 7,782 个文件，人脸阶段显示候选 4,683、本轮执行 0、一个多小时没有进度。类型累计成功 28,398、失败 73 不代表本轮工作量。后台线程存活也不能证明有进展。无法从截图确定现场唯一原因。

## 修复范围

- 原图人脸重复建库逐张查已发布结果。原查询缺少产物类型，可能逐张遍历历史发布记录。照片、视频修复及相关查询现按完整键定位结构化结果。索引就绪检查只找待处理或正在提交的事件。
- 已授权且当前版本、输入、产物、索引条目、向量和归组均有效时跳过重发，已有归属队列仍处理。未归组或涉及跨版本人工信息的照片继续核对。损坏或过期的结果重新确认前撤回就绪状态。取消或 GPU 忙时也复用已有工作。未完成发布须精确匹配事件和版本才能接续。
- 已归组或空结果无需读取全库代表人脸。仅清除一行队列且版本未变时沿用有效快照，其他写入保持失效规则。视频按帧分组时取消外层丢弃的统计，保留执行、发布和人物归属。
- 后端分别上报照片核对、索引发布、人物关联和再次发布。沿用页面的「已遍历资产」「已处理索引队列」和模型执行计数。跳过或推迟处理不算推理成功。修正归属阶段读取错误计数字段的问题。无前端、数据库结构、模型或依赖改动。

## 隔离结果

| 场景 | 结果 |
|---|---|
| 24 张已处理照片，半数带脸 | 修复前后均无模型任务。新增发布事件 12 → 0，全库代表集读取 26 → 0 |
| 23,761 条资产、21,085 条画面结果、23,761 条已确认历史事件 | 4,683 张均无脸及每张均有已归组人脸两组，均遍历到 4,683，不推理、不新发事件、不重做归属。一次测量分别约 0.20 和 0.27 秒，含索引查询探针 |
| 恢复与人工数据 | 覆盖缺项、向量损坏、策略过期、提交后崩溃、未完成事件、旧机器结果、晚到人工指定、取消、资源繁忙和混合队列 |

以上是合成数据和本机 SQL 工作量，未计入读取原图、解码和真实模型耗时。不能推断用户电脑耗时。

## 同类问题排查

另用 5,000 和 23,761 条合成 JPG 资产，固定 4,683 张为一页。通过 SQLite 进度回调每千条指令采样，用测试 `test_semantic_backlog_cost._seed` 建库，加同数量 OCR 待处理和历史人脸事件。以下是查询工作量，单次诊断在本地 `test-results/face-replay-audit2.log`。

| 检查点 | 观察 |
|---|---|
| 来源分页、缩略图目标、RAW 筛选 | 两种规模分别约 9.3 万、20.5 万、10.3 万步，固定页开销稳定 |
| 拍摄时间、GPS 目标、逐张视频地点事实查询 | 分别约 10.3 万、4.6 万、9.8 万步，未见历史量放大 |
| 人脸、OCR 目标和 OCR 当前页任务筛选 | 分别约 7.9 万、10.3 万、21.5 万步。OCR 执行循环仍反复更新当页任务集合，以发现 GPU 转 CPU 的任务，未测试整页真实推理 |
| 人脸已发布结果查询 | 23,761 条资产下查 32 个不存在的结果，旧查询约 337 万步，补全产物类型后不足一次千步采样 |
| 画面统计、视频筛选、来源进度 | 全来源汇总随条目数增长。23,761 条画面统计约 366 万步，仍为 21,085 已确认、2,676 失败。视频筛选仅测无 MP4 的来源。六阶段来源统计约 1,516 万步 |
| 文件扫描、动态照片及缓存 | 代码检查了增量复用、分批读取和缓存判定。Apple 配对仍需探测同名 MOV，实际磁盘、网络盘、解码和大批视频未测 |

**仍有风险**。首次发布或真正修复人脸时，分配下一事件版本的 `MAX(projection_revision)` 仍扫历史。32 次查询从约 80 万增到 380 万步。不能在缺失条目或历史不连续时直接猜测版本，本次未做索引迁移。不同世代有未完成事件时也可能增加查找成本。实际写入人物建议、人工映射或新增归属后需要重新读取代表集。大批此类照片不适用上述时间。未认定所有阶段均无卡顿。

## 回归与独立复核

Python 3.12.10，项目内缓存和临时目录。定向回归 469 通过、23 跳过。随后将大页测试扩展为两组，重跑本文件 16 通过。替换旧版同文件结果后合计 **470 通过、23 跳过**，两次退出均为 0。23 项因缺少指定 buffalo_l 权重跳过。Ruff 及差异空白检查通过。无真实图库、跨机、真实模型、浏览器或完整发布验证。

- 原始复现退出 1。混合测试初次失败是相同向量触发了真实建议写入，追踪后分别断言无写入读取 1 次和有写入读取 3 次。大页初次构造无照片扩展名且误用新推理任务数代表遍历数，补全 JPG 并分别核对实际遍历数和零新增任务。保留本地 JUnit、日志及退出记录 `test-results/face-replay-*`。
- 独立 Sol / low 复核先发现授权、资源繁忙、快照失效及产物查询问题，修复后复核通过稳定重复建库局部范围。复核时大页为空脸版本，带脸大页为后续补测。真实图库与首建吞吐不在此结论内。

在仓库根目录复现最终定向范围，使用新目录保留原始证据。仅重复大页用例时可在 pytest 后加 `-k repeat_large_page -s`。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONPATH="$PWD\tests;$PWD\src"
$i = 'build_face_replay face_candidate_snapshot p3_face_correction_lifecycle p3_face_lifecycle p3_person_lifecycle p4_02y_library_refresh p4_02y_i_source_build p4_person_detail_b p4_person_face_upgrade p4_person_match_b p4_person_regroup p4_person_rematch p4_source_build_pause_face p4_video_person_face face_resilience_recovery p3_face_cli p3_face_redetection_mapping p3_face_redetection_hold p3_face_redetection_restart p4_person_source_detail p4_video_media semantic_backlog_cost p4_person_ignore_state p4_person_semantic_repair'.Split(' ')
$u = 'face_candidate_identity_batch ocr_background_slot refresh_pause build_status_accuracy face_resilience refresh_progress_state p3_face_association p4_person_match_policy'.Split(' ')
$files = @($i | ForEach-Object { "tests/integration/test_$_.py" }) + @($u | ForEach-Object { "tests/unit/test_$_.py" })
uv run --no-sync --frozen python -m pytest -q -o 'addopts=' --basetemp=.pytest-tmp/face-replay-rerun --junitxml=test-results/face-replay-rerun.xml @files
```
