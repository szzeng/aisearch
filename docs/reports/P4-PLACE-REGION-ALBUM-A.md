# P4-PLACE-REGION-ALBUM-A 实施报告

状态：IMPLEMENTED / USER CHECKED；用户反馈浏览器测试可以，未逐项说明覆盖。未访问真实图库。

城市目录使用活动且可验证的 GeoNames 包中 `geo_dataset_place_refs` 的 `geonames-country-hk` / `geonames-country-mo` 识别地区，再按现有本地 country 身份及其 city 直接父关系归并已有成员行，返回 `country + place_key`。包不可用、身份不匹配或不存在时保留普通城市入口。仓库内置包包含 HK 325 个、MO 8 个 city，层级指向对应 country；未读取用户实际活动 catalog，运行时按活动包核验。目录为同一次成员读取分组，不新增整库聚合、缓存、后台工作或地理解析；原 country 查询、时间轴和范围搜索沿用原规则，其他分类不改。旧 city 深链通过目录查询的 `include_covered` 参数恢复，直接范围搜索仍可解析旧身份。封面继续使用现有封面预热。无 schema、地名包、Place 身份、GPS 或照片数据变更。

验证：
- `.venv\Scripts\python.exe -m pytest -q tests/integration/test_p4_place_region_album.py tests/integration/test_p4_place_unified.py tests/integration/test_p4_place_search_flow.py tests/integration/test_p4_place_cn.py tests/integration/test_p4_place_auto_flow.py tests/unit/test_p4_place_unified_ui.py tests/unit/test_place_cover_warmer.py --basetemp=.pytest-tmp/region-final --junitxml=test-results/p4-place-region/final.xml`：32 passed，退出 0。
- `.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_ui2_place_album_nav_a.py --basetemp=.pytest-tmp/region-nav --junitxml=test-results/p4-place-region/nav.xml`：9 passed，退出 0；两次为当前变更的组合验证，非一次全套通过。
- Ruff（改动 Python 文件）、`node --check src/photo_search/web/places-albums.js`、`git diff --check` 通过。
- 合成港澳样本覆盖多细分、国家直接人工归属、相邻城市、MP4、多文件、分页、时间轴范围、名称筛选、旧深链身份及缺少地区身份降级；其他自动解析、人工控制及搜索路径由相关既有定向测试覆盖。未单独模拟港澳自动解析排除、实际用户图库及浏览器完整导航、日期筛选和加载；用户反馈浏览器测试可以但未逐项确认覆盖，不作规模和延迟保证。
- 首次 pytest 因 `.pytest-tmp` 父目录不存在在 setup 失败，创建目录后通过；随后组合 41 项中 1 项旧版 JS 资源版本断言失败，该断言在 HEAD 已与实际资源版本不一致。按本次缓存版本更新断言后该文件 9 项通过，原始 JUnit 保留在 `test-results/p4-place-region/`。

未运行全量回归或真实模型；按用户明确要求不做多模型独立审核，不发布。
