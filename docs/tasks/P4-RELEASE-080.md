# P4-RELEASE-080 — 0.8.0 个人源码预发布

- 日期：2026-12-05；基线：本地 `master`，含 P4-WINDOWS-RELEASE-OPTIMIZATION-A。
- 目标：统一包、锁文件本地项目项、应用/API、README 和更新日志版本，创建 0.8.0 tag 与 GitHub Pre-release。
- 边界：仅发布源码归档，不上传 Windows ZIP、地点包或模型；不修改迁移、依赖、业务行为；既有验收未完成项不因版本发布关闭。
- 性能：PERF-N/A；仅版本标识和发布说明，不改变运行路径。复用优化任务已测冷/热构建证据，不新增性能承诺。
- 验证：版本接口及 Windows 发布定向测试、`uv lock --check --offline`、Python 编译、Ruff 定向文件、`git diff --check`；不运行全仓回归或重新打包。
- 发布定位：个人源码预发布，不代表 Windows 安装包或公开分发许可已验收。保留 P4-WINDOWS-RELEASE-OPTIMIZATION-A 的正式入口故障注入待完成状态。
- 交付：见[执行报告](../reports/P4-RELEASE-080.md)。
