# P4-SOURCE-RESOURCES-A — 源码资源与准备说明

日期：2026-12-04。状态：本地资源与文档已准备；公开分发许可及独立复核 PENDING。

复制已处理地名包到 `resources/place-datasets/`，保留 manifest、许可、来源和数据原字节；通过 `.gitattributes` 禁止该包换行转换，暂存区九个文件与原始字节的 Git 哈希一致；README 链接数据及模型准备说明，说明 OCR、Qwen、Face、可选 Chinese-CLIP 和地图服务。没有复制真实图库、模型权重、数据库或 Key。包总计 9 文件、76,808,928 字节。

验证：`load_content()` 按当前 Schema 45 验证通过，`validate_pinned_package()` 核对完整文件、manifest 和固定摘要通过。全新隔离数据根中按文档复制后，经 `CatalogService.open()` 完成唯一包恢复，活动包 ID 正确、状态 ACTIVE；历史前驱不可用时数据库前驱为空。CLI `models prepare --help` 确认命令参数。`git diff --check` 通过。未下载或验证真实模型、未接入真实地图 Key。

初次尝试在空目录使用 `tools/places/manage_dataset.py import --activate` 失败，报 SQLite FOREIGN KEY constraint failed；manifest 引用不存在的历史前驱。已保留 `.tmp/source-resources-import.log`，说明改用经过验证的新数据根唯一包恢复路径。已有图库升级未测试，不建议覆盖现有包。

地名包公开再分发的复合来源许可与署名位置仍待核准；本地新增并不意味着已经完成公开发行审查。本次按用户要求随 0.7.0 源码更新推送；未修改真实用户数据。
