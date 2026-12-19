# P4-MAP-REVERSE-GEOCODE-LITE-A

状态：IMPLEMENTED / VALIDATION PENDING。仅本地修改；不提交、不推送、不发布。浏览器由用户验收；用户确认已完成的独立 Sol low 复核足够。

地图常规页及聚合叶分页批量投影现有 CN 成员规则及明确人工城市/国家，沿用当前数据身份、人工控制和排除；去重，拒绝把 GeoNames 附近城市建议当成精确行政区。查看器和地图悬停复用页面级百度 Geocoder 调度：稳定 1500ms 才发起、单请求在途、仅保留当前目标；切换、关闭及离开使旧结果失效，同次查看刷新不重复请求。地图及坐标转换原路径保留。百度结果只在当前展示内存中，不持久化。

百度 [JSAPI 4.0 官方示例](https://lbsyun.baidu.com/docs/jsapi/jsapi4/guide/lbs/geocoord)展示结果回调，未找到可可靠区分额度耗尽的 Geocoder 状态；空结果/异常按普通失败显示，未实现未经证实的额度耗尽判断或自动恢复。若 SDK 从不回调，在途请求会占用唯一请求槽，直到回调或页面重载；不通过超时释放槽来制造并发。MapLibre 不加载百度 SDK，显示本地位置；仅百度地图配置下调用百度。没有可信本地行政区时留空，不能从附近城市推测。香港、澳门、境外实际数据覆盖及百度真实 SDK 行为待用户确认。

验证（Python 3.12 / 项目虚拟环境、合成夹具，不访问真实图库）：

- `pytest -q tests/integration/test_p4_place_map_api.py tests/integration/test_baidu_map_grid_sizes.py tests/integration/test_p4_place_cn.py::test_map_manual_foreign_city_and_no_nearby_city_guess tests/integration/test_p4_place_cn.py::test_cn_current_members_manual_exclusion_and_cursor tests/unit/test_photo_view_info_ui.py tests/unit/test_p4_viewer_address.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_p4_map_selected.py tests/unit/test_p4_map_cluster_preview.py tests/unit/test_p4_map_virtual_grid.py tests/unit/test_p4_map_thumbnail_markers.py tests/unit/test_p4_map_stall.py tests/unit/test_p4_map_open_race.py tests/unit/test_p4_map_focus_retry.py tests/unit/test_p4_map_first_page_reuse.py tests/unit/test_p4_perf_map_paging.py tests/unit/test_p4_perf_map_grid.py tests/unit/test_baidu_map_engine.py tests/unit/test_maplibre_map_engine.py --junitxml=test-results/map-reverse-complete.xml --basetemp=.pytest-tmp/map-reverse-complete`：89 passed，退出码 0。
- 随后修复触屏取消悬停时的位置文字，重跑悬停、虚拟网格及缩略图标记 11 项通过（`test-results/map-reverse-touch.xml`）。89 项与 11 项为基线加增量证据，不称最终版本单次全组合。
- 受影响 Python 文件 ruff、两个 JS 文件 `node --check` 及本任务文件 `git diff --check` 通过。无依赖、迁移或不可界定的公共基础变更，不触发全量回归；没有容量延迟结论。
- 初次 35 项有 1 失败和 3 错误（旧详情即时查询断言及旧地图桩缺接口）；修复后 37 项中 2 失败（资源版本断言及计时器桩），再修复后 37 项通过。新增境外夹具首轮 1 失败为未启用东京数据，调整夹具后 36 项通过；最终 89 项复测包含这些范围。原始 XML 在忽略的 `test-results/`。

必需待办：用户实际检查查看器与悬停的本地显示、1500ms、切换/关闭、地图交互、两引擎及真实百度结果；用户确认采用已完成的独立 Sol low 复核。未确认的视觉、真实图库、额度与 SDK 行为不计为通过。

## 独立复核与修复

用户指定的独立 GPT-6.2 Sol / low 复核了本任务改动、直接调用链及测试证据，发现百度底图不可用时卡片悬停可能仍构造 SDK 坐标，以及汇总文字截断时无法从卡片悬停读取完整地址。已增加活动地图、SDK 与生命周期检查；在当前卡片提供完整文字的原生悬停提示并恢复原有标题。复核者复看修复，未发现剩余阻断问题；后续补测已有标题恢复和地图替换失效。受影响悬停、网格、标记及地图回归 16 项通过（`test-results/map-reverse-review-fix-final.xml`，退出码 0）。工具桩不能替代实际浏览器对提示及窄窗口的验收。独立 Sol low 复核不等同 DS-H 完整工程主审；用户随后明确确认本任务采用 Sol low 复核。

## 用户反馈调整

用户要求移除照片卡片旁的浮动位置提示，保留页面地址显示；已取消向卡片写入位置 `title`，不改变卡片原有提示。页面位置文字、查询时机和失效保护不变；长地址在页面中仍可能截断。悬停、虚拟网格和标记定向 11 项通过（`test-results/map-reverse-no-card-tooltip.xml`，退出码 0），`node --check` 与相关 diff-check 通过。该调整未重新做独立审查或浏览器验收；用户确认 Sol low 复核足够，浏览器验收待完成。

## 详细位置替换与换行

用户要求百度查询成功后直接替换本地行政区，不显示“百度位置”前缀；地图相册位置文字过长时换行。查看器和地图悬停均已调整；查询中或失败保留本地行政区，查询时机和并发限制不变。地图位置栏允许任意长内容换行。定向查看器、悬停、网格、标记及选择回归 25 项通过（`test-results/map-address-replace-wrap-final.xml`，退出码 0）；JS 语法与相关 diff-check 通过。真实百度 SDK、换行视觉及窄窗口由用户浏览器验收，尚未确认；此轮局部修改未单独独立复核。

用户反馈本轮浏览器测试没问题，未逐项说明覆盖范围；真实百度额度错误行为仍未确认。
