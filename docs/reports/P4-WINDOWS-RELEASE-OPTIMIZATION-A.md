# P4-WINDOWS-RELEASE-OPTIMIZATION-A 执行报告

**状态：IMPLEMENTED / ACCEPTANCE PARTIAL。** Release 优化实现、定向测试、实际冷/热构建和冻结 Smoke/ZIP 校验已完成。独立 Terra High 有界打包审查通过；正式 Release PowerShell 端到端失败注入仍待完成；不代表 GitHub 发布。

## 基线

2026-12-05 开始前检查 `master` 干净，HEAD 与 `origin/master` 一致：`12d4508b3340af3ad69e758118b70b0c27a7de61`。任务卡原先不存在，按用户提供内容新建。未改业务代码、API、数据库、依赖或模型。

## 改动

- 发布 staging 仅在本次 `New-Item` 成功后标记归属；finally 检查其在 releases 下且两级目录不是 Reparse Point，再尝试删除。路径不可信或删除失败则保留并警告。发布产物分步移动和失败回滚保持原逻辑。
- 新增身份化 PyInstaller `workpath` 与独占文件锁。身份由 Python/PyInstaller、uv.lock、`build_onedir.py`、release helper、pyproject、FFmpeg/地点清单及构建配置生成。未知/不匹配 marker 产生新目录，不删旧 cache。`-CleanBuild` 使用新的 UUID cache；`distpath` 仍每次唯一。
- Release JSON 加六个阶段计时、缓存身份/复用状态和包体 inventory。统计在原 `archive_entries` 遍历内采集。
- Bundle 校验必需 `Setup-AI-Models.cmd`，逐项核对 manifest FFmpeg SHA，并强制七个 FFmpeg DLL；release 入口执行冻结 `ffmpeg.exe` 与 `ffprobe.exe -version`。
- 定向测试扩展到 launcher/FFmpeg/cache/inventory。
- `-PlaceDatasetDir` 改为可选，默认从 release pin 读取 ID 并使用 `resources/place-datasets/<id>`；显式参数仍保留用于其它同 pin 本地副本。`docs/windows-release.md` 已同步，不再要求用户手填默认路径。

## 验证

| 检查 | 结果 |
|---|---|
| `tests/unit/test_release_windows.py` | 最终 JUnit 33/33，通过；Terra High 指出 inventory 测试曾未经过归档路径，已改为验证 `create_zip()` 实际结果；随后 PlaceDatasetDir 默认定位变更后复跑，XML 位于 ignored `test-results/P4-WINDOWS-RELEASE-OPTIMIZATION-A/place-default.xml` |
| 失败 staging / 历史目录 / cache lock harness | PASS：本轮 staging 清理、历史目录保留、并发锁拒绝。未执行正式 Release 脚本的完整故障注入 |
| Python `py_compile` / 修改文件 Ruff | PASS |
| PowerShell AST | PASS |
| `uv lock --check --offline` | PASS |
| `git diff --check` | PASS |
| 冷构建 | 203.8 秒，独立 onedir dist，首次 PyInstaller Analysis |
| 热构建 | 89.4 秒，同 workpath 新 dist，约快 56%；增量证据是本机一次同环境对照，不作普遍耗时承诺 |
| CleanBuild | 独立 UUID workpath，完整 onedir 构建 exit 0，424.2 秒，未复用既有 Analysis |
| Frozen bundle / FFmpeg | 热构建和 clean-build bundle manifest 校验通过；两个冻结 FFmpeg 版本命令通过 |
| Packaged API Smoke | `status=ok`，`problems=[]`，隔离合成目录 |
| ZIP | 16,079 项、6,185,741,005 bytes；CRC、地点数据内容哈希和整 ZIP SHA 验证通过，PowerShell SHA 与 helper 相同 |
| Inventory | onedir 11,919,466,246 bytes；最大 `_internal/torch/lib/dnnl.lib` 2,325,850,314 bytes |

完整冻结包 ZIP 和 Smoke JSON 仅在 ignored `test-results/P4-WINDOWS-RELEASE-OPTIMIZATION-A/` 保留。原始成功日志也在该目录。

全仓 Ruff 检查失败于未修改文件 `tests/unit/test_person_group_batch_confirm_ui.py:2`（F401: `re` 未使用）；任务文件自身 Ruff 检查通过。初始定向测试暴露 helper 返回结构回归，已修复；原始失败 JUnit 未覆盖。

## 独立 Terra High 有界打包审查

结论 **PASS**。审查覆盖 staging 清理与回滚保护、缓存身份/锁/CleanBuild、FFmpeg 文件/摘要/版本检查、Inventory 产物路径及 ZIP 完整性证据。唯一问题是原 inventory 测试断言独立 helper，未验证归档返回结构；修复为调用 `create_zip()` 并断言其 `bundle_inventory` 后，目标 JUnit 33/33。审查者未重跑冷/热构建。

## 未完成项

正式 Release PowerShell 有强制 clean-worktree gate。本任务禁止提交，故未绕过该门禁；直接调用 `build_onedir.py` 完成冷/热/CleanBuild，最终包通过完整 API Smoke、FFmpeg、地点数据、ZIP CRC/SHA 检查，但正式入口的所有 JSON 字段及 staging catch/finally 串联仍待干净 checkout 实测。

没有清理历史 stage 或 cache，没有推送或发布 GitHub Release，也没有访问真实照片库或下载模型。用户随后授权本地提交。地点数据包仍标为个人候选，许可证公开分发复核不属于本任务验收。
