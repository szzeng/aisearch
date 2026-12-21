# 资产统一时间与接口

每个资产最多有一个派生时间：可信 `EXIF_ORIGINAL`、`EXIF_DIGITIZED` 或 `VIDEO_CONTAINER` 优先；否则在已确认有效文件位置的创建与修改时间中取最早有效值。临时离线保留已确认记录，成功扫描确认位置消失后重算。`EXIF_ROOT` 保留为参考，不作为统一时间。文件时间先比较真实时间值，再按首次初始化时持久化的图库固定 UTC 偏移转换为 civil 排序键；原有拍摄时间时区含义不变。元数据未完成与无有效时间是独立状态。

Schema 52 新增 `asset_effective_times`、时间和来源索引、`effective_time_backfill` 与 `effective_time_pending_locations`。启动取得数据根锁后使用已有可暂停的低优先级队列分批回填；回填完成前不发布不完整结果，相关页面使用原规则并提示整理中。扫描、文件绑定、来源删除及照片/视频时间事实变化时维护相应资产；无需专门重读原图。回填完成后通过已有 revision 刷新相关结果。

API v1 保留 ADR-0011 的 `capture_from` / `capture_to_exclusive` 与 `capture_desc` 严格语义。统一时间是加性能力：

- `/timeline/assets`、`/timeline/periods` 使用 `time_basis=effective`、`effective_from` 与 `effective_to_exclusive`；左闭右开，时间类型包括 `capture`、`estimated`、`unknown`、`pending`，未知和待处理不按日期范围过滤。
- `/search/place-aware` 的普通自然日期默认包含推定；明确要求真实或原始拍摄日期保持严格。手动筛选通过 `manual_time_override`、`manual_time_basis=effective`、`manual_capture_status` 以及 `effective_from` / `effective_to_exclusive` 表达；历史严格计划仍按原严格范围执行。
- 搜索会话时间分页使用 `basis=effective`；地图使用 `effective_time_asc` / `effective_time_desc`，收藏、智能相册及人物照片分页使用 `effective_desc`。旧排序和游标不重解释；已知时间按时间及资产 ID 排序，未知时间在尾部。
- 统一时间结果包含来源和值，待处理没有可用时间时不伪装成已确认未知；相应版本变化会使不再适用的分页位置失效。

人工浏览器验收、真实图库及容量与性能边界仍待验证，见[报告](reports/P4-PHOTO-EFFECTIVE-TIME-A.md)。
