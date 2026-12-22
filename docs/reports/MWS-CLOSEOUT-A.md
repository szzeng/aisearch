# MWS-CLOSEOUT-A 报告

状态：IMPLEMENTED / VALIDATION PENDING。基线 `b55595e70f111ba329214a67775a93b70f86ccde`。浏览器由用户验收，未访问真实图库或下载真实模型。

## 已实施

- 主题使用全局浏览器设置并一次性兼容旧主题；启动页支持只改注册表的图库改名，缺失库给出离线提示。
- 使用现有 `resolve_model_data_root()` 和 `PHOTO_SEARCH_SHARED_MODEL_DATA_ROOT`：启动器向子进程传递共享根，登记/启动时在图库 runtime 记录受注册表校验的控制根，使后续独立 CLI 能定位自定义共享根；历史已登记图库需先用新版本启动一次以建立指针。图库配置、数据库、向量和业务状态仍归各图库。
- OCR、Face 和语义模型的安装、下载及状态清单使用共享根。共享安装租约串行化写入，图库绑定租约防止登记期间改变安装目标；Qwen 显式确认下载，检查固定清单的完整语义，避免已有有效模型重复下载。状态报告实际模型路径。
- 语义模型从校验的暂存发布；已有目录修复期间以模型目录租约和持久恢复标记保护读取，异常退出后要求重试恢复。旧图库内的语义模型在共享模型缺失时只读回退；活动处理器有精确身份时按身份选择，旧文件不自动移动、复制或删除。Face/OCR 保持原共享读取规则，未新增图库内回退。
- 检查非规范 Windows 路径、链接、保留目录和其他模型的目录冲突。模型下载与真实硬件未测试；旧版本的独立进程不遵守新租约，不在并发保护范围内。

## 验证

- `pytest -q tests/unit tests/integration --junitxml=test-results/mws-p1-full-v2.xml --basetemp=.pytest-tmp/mws-p1-full-v2`：5,114 passed、15 failed、51 skipped，退出 1。15 个失败均在隔离的 `b55595e` 工作树基线复现（14 个 UI 测试桩/断言和 1 个快速扫描），原始记录 `mws-p1-baseline-ui-failures.xml`、`mws-p1-baseline-fast-scan.xml`；不称全量通过。全量完成后小幅修改了服务模型状态身份匹配，采用下述增量复验，不称最终版本一次全量通过。
- 受影响组合 `mws-p1-v14.xml`：203 passed；更宽直接调用链 `mws-p1-wide.xml`：125 passed、1 skipped。最终服务状态/精确身份及启动/语义集成增量 `mws-p1-final-exact3.xml`：51 passed；最终模型状态 `mws-p1-final-status.xml`：40 passed、1 skipped。合并证据仅覆盖已列范围。
- 合成验证包含自定义控制根的独立 CLI、双图库根与向量路径隔离、跨进程安装争用、进程在文件替换后强制退出及恢复、模型目录隔离与 Windows 路径拒绝。首次失败和复测 XML 均保存在 `test-results/`。非真实权重，不证明真实模型加载或大文件资源表现。
- Ruff、`git diff --check` 通过。打包冒烟脚本已检查，未实际构建或执行冻结包；浏览器交给用户，窄屏、交互及真实图库待验。没有新增容量或性能保证。
- 独立 GPT-6.2-Sol / low 多轮受影响面复核指出的问题已修复并复看；最终对处理器/generation/space 状态复核未发现新增阻断。真实多进程大模型操作、进程终止的实际磁盘状态与权限环境仍待用户环境验证。
