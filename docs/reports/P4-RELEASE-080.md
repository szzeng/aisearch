# P4-RELEASE-080 — 0.8.0 个人源码预发布

**状态：** 源码预发布交付；不是 Windows 安装包或正式发行验收。

## 内容

- `pyproject.toml`、`uv.lock` 的本地项目项和 API `APP_VERSION` 更新为 0.8.0。
- README 和更新日志更新为 0.8.0；Catalog Schema 46、API v1。
- 记录 Live Photo 支持和 Windows Release 缓存、清理、阶段计时、包体统计及运行资源检查。
- GitHub 交付范围为源码归档，不附 Windows ZIP、地点包或模型权重。

## 验证

- `uv lock --check --offline`：通过。
- `tests/integration/test_api_access.py` 与 `tests/unit/test_release_windows.py`：JUnit 43/43 通过。首轮发现 OpenAPI 版本断言仍为 0.7.0，更新为 0.8.0 后完整重跑通过；初次失败保留在 `test-results/P4-RELEASE-080/release.xml`。
- 修改 Python 文件 `py_compile`、Ruff 和 `git diff --check`：通过。
- Windows Release 冷/热构建 203.8/89.4 秒、CleanBuild、冻结 API Smoke、FFmpeg `-version`、ZIP CRC/地点数据摘要/SHA：复用 [Windows Release 优化报告](P4-WINDOWS-RELEASE-OPTIMIZATION-A.md)中的既有证据；本次没有重新打包。

## 范围与限制

本次不运行全仓回归，不访问真实图库或下载模型。真实图库、GPU、干净机与容量验收仍按既有状态记录；公开分发许可仍未核准。Windows Release 正式入口 staging 失败注入仍待干净 checkout 验收。0.8.0 不附 Windows 安装包，也不代表这些待验项已关闭。

## 发布记录

- tag：`0.8.0`，GitHub Pre-release。
- 发布页：[Photo Search 0.8.0 — Personal Beta](https://github.com/szzeng/aisearch/releases/tag/0.8.0)。
- 发布页只提供 GitHub 源码归档，没有附 Windows ZIP。
