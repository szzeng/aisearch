# Changelog

## 0.8.5 — 待发布 — Personal Beta（个人源码测试版）

- 界面增加浅色、暗色和跟随系统外观，更新图标并改善不同窗口尺寸下的浏览；搜索条件选择、地点选择和多页面搜索历史更统一。
- 改进中文搜索意图识别与筛选一致性，避免误判地点或遗漏明确条件。
- 完善照片、视频和 Live Photo 浏览及统一查看器；改进时间轴恢复、缩略图导航、视频封面和播放，以及随机浏览。
- 改进按需照片回忆、连续照片时间轴、人物与地点相册、地图位置显示，以及收藏和合集操作；搜索结果在页面前进和后退时可恢复。
- 改进图库建库进度和暂停响应，保存来源统计；优化待处理人物加载、模型管理、人脸索引恢复及失效照片与视频维护。失效关联清理遵循确认和数据保护规则。
- 改进地图列表加载、超时重试与分页恢复，以及媒体资源释放、Windows 退出、缓存读取和后台处理稳定性；Windows 打包冒烟检查与失败诊断同步现有接口。
- 应用、API 和包版本为 0.8.5；Catalog Schema 51，API v1。

本版本拟以 GitHub 源码预发布，不包含 Windows 安装包或模型权重。升级前停止应用并备份数据根、原图及模型权重；升级后的数据库不保证供旧版使用。验证范围与已知限制见[发布报告](docs/reports/P4-RELEASE-085.md)。


## 0.8.0 — 2026-12-05 — Personal Beta（个人源码测试版）

- 增加 Live Photo 播放支持。
- Windows Release 复用 PyInstaller 增量构建缓存；本机同环境对照从冷构建 203.8 秒降至热构建 89.4 秒。发布报告增加阶段耗时、包体统计和最大文件清单，并补齐失败 staging 清理、模型准备入口与 FFmpeg 校验。
- 应用、API 和包版本为 0.8.0；Catalog Schema 46，API v1。

这是 GitHub 源码预发布，提供源码归档，不含 Windows 安装包或模型权重。Windows 包验证不等于公开分发许可核验；完整回归、真实图库、GPU、干净机和容量验收仍未完成。升级前停止应用并备份数据根、原图和模型权重；升级后的数据库不能直接供旧版使用。详见[版本更新记录](docs/reports/P4-RELEASE-080.md)和[当前状态](docs/development-status.md)。

## 0.7.0 — 2026-12-04 — Personal Beta（个人源码测试版）

- 支持双地图引擎及百度坐标准备，改进地图照片预览和分页；特殊区域与视野边界仍有限制。
- 照片查看器增加连续导航、缩略图轴与时间轴相邻页面预读；部分真实浏览器流程待验。
- 增加人物候选组批量确认、图库来源建库暂停/继续和统计缓存；各功能的完整验收状态见状态页。
- 增加随机浏览、回忆发现、中文地点整理及 ARW 支持，并改进并发、资源使用和恢复路径。
- 应用、API 和包版本为 0.7.0；Catalog Schema 45，API v1。

这是源码预发布，包含离线地名包，不包含 Windows 安装包；完整回归、真实图库、GPU、干净机和容量验收未作为本次发布结论。升级前停止应用并备份数据根、原图及模型权重，升级后的数据库不能直接供旧版使用。详见[版本更新记录](docs/reports/P4-RELEASE-070.md)与[当前状态](docs/development-status.md)。

## 0.6.0 — 2026-10-22 — Personal Beta（个人源码测试版）

- 新增 Qwen 1024D EXIF v2 试用配置；默认仍为 Qwen 512D，用户可在 UI 中自行体验和回切。
- 智能合集 COMBINED 规则采用明确的高度匹配策略身份，旧策略缓存需刷新后才可浏览或另存。
- OCR 支持按条件安排 PP-OCRv4 历史文本重处理，并保留历史文本供读取。
- 搜索、人物、地点和地图独立页面补齐照片合集导航入口。
- 应用、API 和包版本统一为 0.6.0；Catalog Schema 43，API 路径仍为 v1。
- 本次发布未按用户要求重新运行验证；Qwen 1024D 真实图库建库与切换仍待手工验收。详见[版本更新记录](docs/reports/P4-RELEASE-060.md)及相关任务报告。

## 0.5.0 — 2026-10-20 — Personal Beta（个人源码测试版）

- 统一照片时间轴、人物/地点浏览、地图、照片查看器和返回导航；增加照片收藏及收藏范围搜索。
- 普通照片合集支持保存搜索结果；智能合集保存筛选/搜索规则，支持刷新、排除与恢复、另存普通合集，并显示旧缓存、索引处理中及模型变化状态。
- 改进搜索条件、分页、立即保存、合集命名和地点词典查询；高度匹配统计识别 EXIF v2 模型身份。
- 照片查看器与完整详情可查看已保存的 OCR 原文；模型管理可检查覆盖率、安排建库及受控切换。
- 失效照片维护按持久候选分批复核，保留人工保护，支持中断恢复与失败后再次清理。
- 修复 Schema 40–42 下有效旧地点包被兼容上限误拒绝的问题；包文件、校验和、地点身份与人工归属保持原有规则。
- 当前 Catalog Schema 为 **42**，API 路径仍为 **v1**。应用、API 和包版本统一为 0.5.0。

这是 Windows 本机源码运行的个人测试版；提供 GitHub 源码归档，不提供已验收的 Windows 安装包。完整 CR2 人脸/OCR/语义建库链路仍属实验范围；真实图库 Qwen 性能、30 万容量 SLA、GTX 1660、干净机离线安装及部分浏览器边缘交互未认证，不作性能或正式发行承诺。已知轻微限制和本次验证结果见 [发布报告](docs/reports/P4-RELEASE-050.md)。

升级前停止应用并备份当前数据根，另行备份原图与模型权重；内置 Catalog 备份不包含它们。Schema 升级与软件版本独立，升级后的数据库不能靠检出旧 Git 版本降级；需要旧版时使用升级前的独立数据根备份。备份恢复要求与运行代码支持的 Schema 匹配，恢复命令本身不执行迁移。

## 0.3.0 — 2026-10-16 — UI 2.0 Personal Preview (draft)

- Introduces the UI 2.0 interface across photo timelines, people and collections, places and maps, search, photo viewing, and library maintenance.
- Adds face-level collection organization and applies collection membership consistently to photo counts, search scopes, and timelines.
- Updates photo viewing and navigation flows for the unified timeline experience.

Acceptance is still pending for the final face-collection browser write/read flow. Several UI browser, visual, and scale gates also remain pending. Catalog Schema is now 32; this preview is not a formal Windows release, and no real user catalog has been migrated as part of this preparation. Keep an independent backup of original photos and model weights; the built-in catalog backup does not include them.

## 0.2.0 — 2026-10-13 — Personal preview

- Local photo catalog with text and semantic search, uploaded-image search, and explicit model-profile and catalog-schema status.
- People, places, OCR, and collection browsing and management.
- Storage diagnostics, manual catalog backups, and bounded maintenance actions. Catalog backups do not include original photos or model weights.
- Video files are excluded from new photo scans and photo listings. Existing video-only records become missing after a successful refresh.
- People with no effective photo assets are hidden from person listings.
- Escape exits person batch management without discarding already saved operations.
- Pending-face suggestion cards now show the suggested person's reference avatar. This has synthetic UI test coverage; visual behavior on the user's library remains unverified.

This is a personal preview, not a formal Windows release. UI 2.0 and the unified photo timeline remain plans and are not included as delivered features. Real-library interaction checks and formal release gates remain separate.
