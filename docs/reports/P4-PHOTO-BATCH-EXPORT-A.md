# P4-PHOTO-BATCH-EXPORT-A 实施报告

状态：**IMPLEMENTED / VALIDATION PENDING**。实施基线：`341d5170fb159d2b40170cc51183b9d32b33229a`；用户后续授权提交和推送，未发布。用户明确授权使用 Windows 原生目录选择窗口替代浏览器 File System Access API，并自行进行浏览器与真实图库验收。必要的实际界面验收尚未完成，不能标 PASS。

搜索结果、普通和文件夹时间轴及收藏复用原有最多 500 项选择；用户可预检查后选择文件夹导出或 ZIP。Windows 文件夹模式由应用打开系统选择窗口，浏览器不传入或接收本机绝对路径；每次新建独立目录，恢复时选择已有目录。任务串行按 256 KiB 读取并验证原始内容；Apple Live Photo 按物理静态照片位置核对配对，Google Motion Photo 导出完整原文件。ZIP 使用标准库、ZIP_STORED、ZIP64、单 worker、会话绑定和临时产物清理。

Windows 选择结果立即转为持有目录和祖先的授权句柄；子目录、目标读取、临时文件创建、备份查找及无替换重命名通过受控目录句柄进行，拒绝重解析点和目录身份变化。清单更新先独占读取并核对当前清单内容及文件身份，保留旧清单后再无覆盖提交新清单；若主清单在更新中断时缺失，恢复时从代次最高的唯一候选备份读取。已完成文件按大小和修改时间核对；上次处于 `WRITING` 且目标已出现时只对该文件校验内容。已更改或存在冲突的目标保留，可选择另存编号副本。取消和暂停保留清单及已完成文件。

## 验证

- Python 3.12.10。最后复核修复后核心组合 `test-results/native-export-final-core.xml`：**86 passed**；未受影响的原有媒体、Live Photo、视频及发布脚本组合 `test-results/native-export-existing-final.xml`：**118 passed**。均退出码 0、无跳过；合计 204 个不同节点，是分组验证，不称单次全量通过。
- 核心命令：`python -m pytest -q tests/unit/test_native_export_files.py tests/unit/test_photo_export.py tests/unit/test_photo_export_ui.py tests/integration/test_native_folder_export_api.py tests/integration/test_photo_export_api.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_p4_browse_consistency_ui.py --junitxml=test-results/native-export-final-core.xml --basetemp=.pytest-tmp/native-export-final-core`。原有组合包括 `tests/integration/test_api_files.py tests/integration/test_live_photo_discovery.py tests/integration/test_p4_video_media.py tests/unit/test_packaged_startup_diagnostics.py tests/unit/test_release_windows.py`。
- Windows 隔离文件系统测试覆盖传输中出现同名目标、持有选择目录时的重命名拒绝、持有后原地设置重解析点、根身份替换、Unicode、取消和写入阶段进程终止；接口测试使用模拟目录选择器及真实 Windows 文件操作，覆盖无路径输入、重启恢复、来源离线、Live Photo 仅补导失败配套、目标冲突及多重编号、文件/目录前缀冲突、清单篡改和并发编辑、暂停/关闭、会话隔离、幂等及 500 项 Live Photo 跳过记录边界。没有访问用户真实图库。
- 中间失败与修复：相对目录句柄经 Win32 重命名返回 WinError 87（`native-export-files-first.xml`），改为受控句柄路径后通过；标记删除状态下重命名返回 WinError 5（`native-delete-pending-first.xml`），提交前解除标记后通过；进程结束后异步删除尚未完成即断言（`native-process-exit.xml`），等待句柄清理后通过；为阻止原地重解析而禁止目录写共享造成 WinError 32（`native-directory-atomic-first.xml`、`native-nt-rename-first.xml`），改为句柄相对操作并实际验证重解析拒绝；相对创建缺少读取属性权限（`native-relative-handles-first.xml`），补权限后通过；路径分配器遗漏导入造成失败（`native-prefix-fix-first.xml`），补导入后通过。最终组合覆盖上述修复，原始 JUnit 保留于 `test-results/`。
- Ruff、JavaScript 语法检查和 `git diff --check` 通过。已检查 PyInstaller 打包 web 目录并更新发布冒烟脚本核对原生选择器能力；未构建或实际运行 Windows 发布包。没有依赖、运行环境、迁移语义或无法界定的公共基础设施变更，不触发完整全仓回归；未新增 30 万容量或延迟结论。

## 独立复核与未验边界

独立 GPT-6.2-Sol / low 对完整受影响面复核，提出并复看了目录选择授权身份、重解析点、重复冲突编号、清单路径前缀冲突、恢复过程取消及 500 项跳过原因上限等问题；修复后最终复看未发现剩余代码阻断。原生系统选择窗口的真实显示和关闭、浏览器交互、真实图库、跨浏览器及真实磁盘满/权限撤销仍待用户验收；模拟选择器不能代替真实窗口。不同文件系统若不支持受控句柄操作会安全失败，尚未做跨文件系统实机覆盖。

强制进程退出测试覆盖文件写入阶段；临时文件解除删除标记到最终重命名之间的极短崩溃窗口可能留下应用命名的 `.partial` 文件，但不会覆盖既有目标，未对该窗口作清理保证。必要的用户浏览器验收完成前不可标 PASS。
