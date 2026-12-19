# P4-MAP-BAIDU-ONLY-A — 实施报告

状态：**IMPLEMENTED / VALIDATION PENDING**。独立工程复核及问题复看已完成；用户反馈修复后的浏览器测试可以，具体覆盖未逐项说明；境外真实 SDK 验收尚未确认，不能标 PASS。

地图相册和查看器统一百度地图；移除引擎切换、MapLibre 专用加载与原生聚合、天地图设置与接口及其 JS/CSS/worker/许可证资源。百度地图的网格聚合、分页、排序、查看器定位与视野恢复继续使用原有路径。旧偏好读取时归一化为百度并保留有效百度视野，正常保存时收敛；旧天地图配置文件不读取、不删除。无 AK/SDK 不可用时使用现有 GPS 照片列表降级；底图 12 秒未收到首图事件时仅在地图设置中显示状态未确认，不再在地图页面提示检查网络；SDK 或授权明确失败时保留原有降级提示。

保留 WGS84 查询、百度坐标缓存与候选范围、成员/坐标版本、转换调度及有界资源机制；没有修改 schema、原始照片、缓存或实际图库，也没有重扫或重新建库。`src/photo_search` 除第三方 vendor 外净减少 613 行（新增 93、删除 706，按 Git numstat）；删除 vendor 目录 1,226,207 字节和独立引擎文件 9,685 字节。代码统计不包括本任务文档和测试。

## 验证

- 主组合 163 项通过，退出码 0，JUnit `test-results/p4-map-baidu-only-final.xml`。后续底图事件清理和旧接口拒绝等相关变更的 51 项、25 项增量通过，分别见 `p4-map-baidu-only-followup.xml`、`p4-map-baidu-only-final-increment.xml`；不能称为最终版本单次全量通过。另有接口增量 3 项、无 AK 降级增量 6 项及最终地图查询增量 31 项通过。
- JS 语法、受影响 Python ruff、`git diff --check` 通过；对 map、index、persons、places、search 页面内 `/web/` 资源逐项验证存在；运行时/打包脚本搜索未发现 MapLibre/天地图残留。发布脚本单元测试包含在主组合，未实际构建发布包。
- 初始兼容测试的 16 项失败经旧引擎断言与夹具迁移后复跑；一次试删原生聚合产生 4 失败及 8 错误，恢复后复测并重新清理，当前相关组合通过；此前一次焦点夹具失败适配百度后通过。原始 JUnit 均保留于 `test-results/`。删除的断言仅覆盖已移除的原生聚合或专用接口，保留百度网格成员、同坐标浏览、分页、排序、焦点及过期响应覆盖。
- 分级 B / PERF-BOUNDED；改动限地图运行时与配置，不改数据库、依赖或迁移语义，未触发本卡的全量回归。未做 30 万容量测量或性能保证。

复现主组合（项目根目录，独立临时目录）：

```powershell
$env:UV_CACHE_DIR='.uv-cache'
uv run pytest -q tests/unit/test_baidu_sdk_loader.py tests/unit/test_baidu_conversion_scheduler.py tests/unit/test_baidu_map_engine.py tests/unit/test_baidu_map_tile_timeout.py tests/unit/test_baidu_map_region_search.py tests/unit/test_baidu_cell_paging.py tests/integration/test_baidu_map_provider_api.py tests/integration/test_baidu_map_grid_sizes.py tests/integration/test_p4_place_map_api.py tests/unit/test_p4_map_selected.py tests/unit/test_p4_map_stall.py tests/unit/test_photo_view_info_ui.py tests/unit/test_map_init_race.py tests/unit/test_p4_place_map_review_ui.py tests/unit/test_personal_album_b_map_controls.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_p4_map_first_page_reuse.py tests/unit/test_p4_map_open_race.py tests/unit/test_p4_map_focus_retry.py tests/unit/test_p4_map_virtual_grid.py tests/unit/test_p4_map_thumbnail_markers.py tests/unit/test_map_engine_preferences.py tests/integration/test_map_engine_preferences_api.py tests/integration/test_map_engine_preferences_lifespan.py tests/integration/test_map_bootstrap_identity.py tests/unit/test_baidu_map_provider_config.py tests/unit/test_p4_map_cluster_preview.py tests/integration/test_p4_map_stall_diagnostics.py tests/unit/test_release_windows.py tests/unit/test_api_frontend.py::test_frontend_reaches_data_only_through_the_protected_api --junitxml=test-results/p4-map-baidu-only-repeat.xml --basetemp=.pytest-tmp/p4-map-baidu-only-repeat
```

## 独立复核与修复

独立只读审查覆盖地图调用、坐标、旧配置、降级、分页、资源和测试；复看发现的偏好初始化临时失败无法恢复、无效返回快照遮盖有效保存视野、快照非数字值被强制转换的问题均已修复。偏好接口 503 每次页面加载最多通过现有 CSRF 接口尝试一次恢复，损坏文件不覆盖；合法返回视野优先，其次是持久化百度视野，再回退设备位置。独立复看最终修复未发现新阻断问题。审查者继承当前会话模型，未自动切换模型；工具不能证实具体模型或推理档位，不将其声称为指定 Sol low 运行。

修复后组合 42 项通过（退出码 0，`test-results/p4-map-review-verified.xml`）；另有 34 项中间增量通过，JUnit 均保留。验证覆盖配置 503 恢复、损坏文件拒绝并保留、正常和损坏返回视野、百度地图加载与列表降级。运行：

```powershell
$env:UV_CACHE_DIR='.uv-cache'
uv run pytest -q tests/unit/test_baidu_map_tile_timeout.py tests/unit/test_map_init_race.py tests/integration/test_map_engine_preferences_api.py tests/unit/test_map_engine_preferences.py tests/unit/test_baidu_sdk_loader.py tests/unit/test_baidu_conversion_scheduler.py tests/unit/test_p4_map_focus_retry.py tests/unit/test_p4_map_stall.py tests/unit/test_p4_map_cluster_preview.py tests/unit/test_p4_place_map_review_ui.py --junitxml=test-results/p4-map-review-repeat.xml --basetemp=.pytest-tmp/p4-map-review-repeat
```

## 底图误提示修复

用户反馈底图正常显示时，页面有时仍提示“底图尚未确认加载”。原因是页面提示只依赖 12 秒内是否收到 SDK 首图事件，事件未收到不能证明底图失败；此次没有确认事件缺失的具体原因。现移除页面上的超时提示，仅在地图设置中保留“状态未确认”；首图事件仍更新连接状态，SDK/授权失败提示和照片列表降级继续保留。地图实例和视野不会因事件缺失被销毁或重置。

定向验证 `uv run pytest -q tests/unit/test_baidu_map_tile_timeout.py tests/unit/test_baidu_sdk_loader.py tests/unit/test_map_init_race.py tests/unit/test_p4_map_stall.py tests/unit/test_p4_place_map_review_ui.py --junitxml=test-results/p4-map-baidu-tile-hint-fix.xml --basetemp=.pytest-tmp/p4-map-baidu-tile-hint-fix`：19 项通过，退出码 0；使用项目本地 `UV_CACHE_DIR=.uv-cache`。用户反馈修复后测试可以，具体覆盖未逐项说明。

## 待完成
- 用户反馈浏览器测试可以，但地图类型、拖动缩放、搜索/定位、聚合分页排序、查看器恢复及异常等覆盖未逐项确认。
- 使用真实百度 SDK 和少量已知坐标检查大陆、香港、澳门、日本及至少一处欧美的标准/卫星底图和两个入口坐标一致性。当前无实测证据，不声称境外通过。

用户要求将本任务提交并推送；不创建 Tag 或发布。原工作区已有发布文档改动保留。
