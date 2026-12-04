# P4-RELEASE-070 — 0.7.0 个人源码预发布

日期：2026-12-04。状态：版本更新完成，独立有界审查 PENDING；不是正式发行验收。

将包、锁文件本地项目项、应用/API/OpenAPI 和直接断言统一为 0.7.0，README 及更新日志说明主要变化和升级注意事项。Catalog Schema 45、API v1；不修改迁移和依赖。GitHub Release 为个人源码预发布，不附 Windows 安装包或地点数据包。

验证：`uv lock --check --offline` exit 0；`python -m pytest -q tests/integration/test_api_access.py tests/unit/test_release_windows.py --junitxml=test-results/release-070.xml --basetemp=.pytest-tmp/release-070` exit 0，38 项通过；`git diff --check` 通过。测试在项目内隔离临时目录运行。版本断言仅更新预期版本，保留 API 能力/OpenAPI 一致性检查。

未运行完整回归或构建安装包；未验证真实图库、真实模型/GPU、跨电脑或容量。独立审查未完成；既有功能的待验项仍以[状态页](../development-status.md)和各任务报告为准，百度地图边界等存在已知限制。升级前停止应用并备份数据根、原图和模型权重；升级后的数据库不能直接供旧版使用。
