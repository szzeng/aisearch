# P4-WINDOWS-RELEASE-OPTIMIZATION-A

**日期：** 2026-12-05
**状态：** IMPLEMENTED / ACCEPTANCE PARTIAL — 正式入口故障注入仍待完成
**基线：** `origin/master` 与 `master` 均为 `12d4508b3340af3ad69e758118b70b0c27a7de61`。用户在会话中提供本卡；原仓库没有该任务卡，已依其内容建卡。

## 目标与边界

降低 Windows onedir Release 的重复 PyInstaller 分析成本，确保失败清理只作用于当前 staging，记录发布阶段耗时及包体组成，并补齐 Setup-AI-Models 与冻结 FFmpeg 校验。

仅修改发布脚本、定向测试、Windows Release 使用说明、本卡、执行报告和开发状态。不得改变业务/API/schema、GPU/DLL 顺序、OCR 固定资源、地点数据、私密文件和 ZIP 安全、CRC、SHA、版本、工作树、磁盘空间或覆盖保护。禁止上传或发布 GitHub Release；不访问真实照片库、不下载模型、不提交/推送。

## 性能设计与验收（PERF-BOUNDED）

- 链路与风险：主要时间在 PyInstaller 首次分析/文件收集和 ZIP 压缩、CRC、地点数据校验及 SHA；大 onedir 失败会留下高占用 staging。
- 做法与边界：使用 PyInstaller 原生持久 `workpath`，身份包含 Python/PyInstaller、uv.lock、打包脚本/配置及清单；每次 dist 唯一，缓存独占锁，CleanBuild 建立全新缓存目录；归档同一次文件遍历累计统计。
- 验证与停止：同源码依赖冷/热构建及独立 clean 构建；保留 Smoke、ZIP CRC/SHA 和地点数据检查。若热构建未见收益，不继续增加缓存机制；不新增图库容量声明。

## 实施

1. `release_windows.ps1`
   - 本次 staging 创建成功后记录所有权；`finally` 中再次检查 releases 路径归属及 Reparse Point，安全确认后清理。无法确认时保留目录并警告。历史 `.release-*` 不枚举、不清理；现有发布文件回滚顺序保留。
   - 增加 `-CleanBuild`；普通构建将 workpath 放在 `build/release-cache/<identity>/work`，dist 仍为唯一 staging 路径。
   - 通过 `FileShare.None` 独占 cache lock 拒绝并发发布。身份不匹配/未知 marker 使用独立新目录，不覆盖、不删除旧缓存。
   - 报告记录 `preflight_seconds`、`pyinstaller_seconds`、`bundle_validation_seconds`、`packaged_smoke_seconds`、`archive_seconds`、`total_seconds`、缓存身份和复用情况。
   - `PlaceDatasetDir` 改为可选；默认按 `bundled-dataset-release.json` 的 dataset ID 定位 `resources/place-datasets/<id>`，保留构建器原有完整 pin 校验。
2. `release_windows.py`
   - 校验 `Setup-AI-Models.cmd`、manifest 指定的完整 FFmpeg 文件及 7 个必需 DLL 的 SHA-256；正式 Release bundle validation 执行冻结包 `ffmpeg.exe -version` 和 `ffprobe.exe -version`。
   - 归档目录遍历时统计 onedir/ZIP 字节、文件数、最大 20 个文件及扩展名体积占比；没有增加第二次目录遍历。ZIP64、CRC、地点包内容摘要和 SHA 检查维持原样。
3. `tests/unit/test_release_windows.py`
   - 增加 Setup launcher、FFmpeg 丢失/摘要/版本 smoke、缓存命中/未知身份隔离/CleanBuild、Inventory 覆盖。

## 验证结果（2026-12-05）

- 定向 JUnit：33 passed、0 failed、0 skipped；Inventory 实际归档路径修复后为 `release-terra-recheck.xml`，PlaceDatasetDir 默认定位变更后最终为 `test-results/P4-WINDOWS-RELEASE-OPTIMIZATION-A/place-default.xml`。首轮发现并修正地点摘要返回值兼容问题，初始失败保留在 `release.xml`。
- 修改文件 Ruff、Python `py_compile`、PowerShell AST、`uv lock --check --offline`、`git diff --check`：通过。全仓 Ruff 被未改文件 `tests/unit/test_person_group_batch_confirm_ui.py:2` 的既有 F401 (`re` 未使用) 阻断；未修改无关文件。
- 同一源码/锁/身份、独立 dist 的直接 `build_onedir.py` 冷构建 203.8 秒，第二次同 workpath 缓存构建 89.4 秒，降低约 56%。CleanBuild helper 创建唯一新 cache，真实完整 onedir 构建 exit 0，耗时 424.2 秒；未复用历史 Analysis。构建不改业务代码，使用仓库现有 PyInstaller、FFmpeg 与地名包。
- 最终热构建包及 clean-build bundle 均通过 bundle 校验与冻结 FFmpeg 两个 `-version`。热构建包 API Smoke `status=ok`、`problems=[]`。ZIP 16,079 项、6,185,741,005 bytes；CRC 与地点数据内容 SHA 验证通过，PowerShell Get-FileHash 与 helper ZIP SHA 相等。Inventory 总体积 11,919,466,246 bytes，最大文件 `_internal/torch/lib/dnnl.lib` 2,325,850,314 bytes。ZIP 保存在忽略目录 `test-results/P4-WINDOWS-RELEASE-OPTIMIZATION-A/portable.zip`，不是发布产物。
- PowerShell 清理/并发锁 harness：注入 staging 创建后的异常后只清理本轮 stage，保留历史 `.release-historical`；独占锁竞争被拒绝。该 harness 使用生产 `Assert-OwnedStageDirectory` 函数，但正式 Release 脚本本身未端到端触发故障。

## 尚待验收与限制

- `release_windows.ps1` 要求 Git 工作树干净；本任务按用户要求不得提交，因此未运行正式入口的完整发布流程。冷/热/clean 构建、冻结 API Smoke、bundle 检查及 ZIP/CRC/SHA 已通过独立调用验证。需要后续在干净且包含这些更改的 checkout 中做正式入口验收，重点确认 staging 失败后清理及 JSON 报告字段。
- 独立 Terra High 有界打包审查：**PASS**。审查发现原 inventory 测试只覆盖未被归档路径使用的 helper；已改为断言 `create_zip()` 实际返回的 inventory，并重跑上述 JUnit。其余检查未发现明确必修项。审查未重跑冷/热构建或发布入口。
- 后续用户指出地名包已经随仓库提供；现将 `-PlaceDatasetDir` 变为可选默认定位，并更新 `docs/windows-release.md`。此参数调整只需定向测试和 PowerShell AST，不触发重新构建包。
- 全仓 Ruff 上述既有错误未关闭；不属于本任务范围。

## 停止点

保留 build cache 供复用；原有及历史 `.release-*` staging 未清理。不推送、不发布，也不启动暂缓优化。当前为 ACCEPTANCE PARTIAL，正式入口失败后的清理/回滚串联仍待干净 checkout 验收。
