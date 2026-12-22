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

## 2026-12-22 用户反馈崩溃修复（中间过程）

用户报告取消选目录后搜索时退出，以及选目录开始导出后退出并显示 Failed to fetch；两次均记录 `Tcl_AsyncDelete`。隔离子进程可复现旧 Tk 选择器跨线程垃圾回收时的同类进程终止。此次移除进程内 Tcl，改为专用 STA 线程的 Windows Common Item Dialog，同线程释放 COM 对象；保留目录句柄授权、取消及续导契约。用户当次导出完成情况未知，保留原目标目录及清单。日志中的连接重置不能据此认定为同一原因。

修复回归：`python -m pytest tests/integration/test_native_folder_export_api.py tests/integration/test_photo_export_api.py tests/unit/test_native_export_files.py tests/unit/test_packaged_startup_diagnostics.py tests/unit/test_release_windows.py -q --junitxml=test-results/native-picker-repair-regression.xml --basetemp=.pytest-tmp/native-picker-repair-regression`：99 passed；`python -m pytest tests/unit/test_native_export_picker.py -q --junitxml=test-results/native-picker-final.xml --basetemp=.pytest-tmp/native-picker-final`：3 passed。后者在隔离 Windows 桌面实际打开并取消三次系统对话框，每次跨线程回收；接口合成测试分别覆盖取消、选择后真实写文件、继续访问、续导及安全边界。测试均使用项目内合成数据，无真实图库访问。

独立 GPT-6.2-Sol / low 复核发现取消定时回调释放竞态，已增加 Show 活跃期保护并独立复看。增强测试确保到达 Show 调用再取消，修复后 `native-picker-review-fix.xml` 为 20 passed、1 failed；随后两次诊断（`native-picker-trace.xml`、`native-picker-close-trace.xml`）均 60 秒超时，追踪显示 Close 返回 S_OK 后 Show 未返回。不能断定仅是隐藏桌面问题；如果交互桌面也受影响，等待线程和导出锁可能无法释放，且可能拖住应用退出。原生窗口取消/关闭稳定性是未解决阻断项，本修复不可标 PASS；实际选择、用户浏览器、真实导出/恢复及发布包均未验。此前 3 passed 是增强断言及回调保护前的历史证据，不能覆盖最终代码失败。

### 继续修复与日期命名

针对上面的取消阻断，系统窗口现在按需运行在独立 Windows spawn 子进程；取消时主进程终止等待中的选择器，子进程监视父进程退出。选择成功后子进程持有目录及所有祖先句柄，直到主进程获得同目录句柄并核对身份，随后才释放；清理失败时父进程释放授权。取消等待不保证同步重开目录时受文件系统 I/O 阻塞的耗时。旧的 Tcl 和 COM 定时取消路径均已移除。

用户追加要求导出目录及 ZIP 名称使用本地导出日期：新目录为 `YYYY-MM-DD`，同名文件或目录存在时原子尝试 `(2)` 等编号（最多 10000），绝不覆盖现有内容；ZIP 下载名称在任务创建时固定为 `YYYY-MM-DD.zip`，浏览器处理下载重名。既有目录清单仍可用于续导。

最终命令：`python -m pytest tests/unit/test_native_export_picker.py tests/integration/test_native_folder_export_api.py tests/integration/test_photo_export_api.py tests/unit/test_native_export_files.py tests/unit/test_photo_export.py tests/unit/test_photo_export_ui.py tests/unit/test_packaged_startup_diagnostics.py tests/unit/test_release_windows.py tests/unit/test_shutdown_server.py -q --junitxml=test-results/native-picker-date-final.xml --basetemp=.pytest-tmp/native-picker-date-final`；**148 passed，0 failed/skipped**。覆盖隔离桌面中 Show 调用边界后的三次取消、进程卡死时终止、父进程异常退出、交接身份及清理失败、同日文件/目录冲突、ZIP 名称、合成数据导出和续导；Ruff 与 `git diff --check` 通过。原来的隐藏桌面 Show 超时没有直接解决，而是由可终止的子进程隔离，之前失败记录保留。

独立 GPT-6.2-Sol / low 复核发现句柄清理异常及多余 COM 定时器，修复后复看未发现剩余代码阻断；日期命名复核未发现产品阻断，建议固定测试时钟并验证次日下载。两项测试修改后 `test-results/export-date-fixed-clock.xml` 为 2 passed；与前述组合为基线加增量证据，不能称为同一次最终全量运行。真实交互桌面窗口是否前台可见、手动选择与取消、用户浏览器、真实图库导出续导和实际冻结发布包中的 spawn 均未验；现有打包测试仅检查契约与能力，不证明冻结包内窗口运行。未做全量回归或正式发布。

用户后续反馈“实测可以了”，未逐项说明实际验证范围；冻结发布包和其他未明确覆盖项仍未确认。
