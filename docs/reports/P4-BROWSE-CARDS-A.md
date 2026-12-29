# P4-BROWSE-CARDS-A · 浏览卡片 P0 / P1

**IMPLEMENTED / VALIDATION PENDING** · d4b20f3 加已有工作区。仅 CLI，浏览器由用户验收。[任务卡](../tasks/P4-BROWSE-CARDS-A.md)

## 改动与边界

- 地点整理建议列出缓存缩略图、已有拍摄或文件时间、机器候选及排名、当前手动归属、将写入的本地名称和编号。首条未映射时标明真正可确认的候选，全部不可用时禁止单条确认。展开详情与批量操作仍保留。
- 仅建议列表请求 `include_suggestion_previews=true`，GET /assets 在同一快照内为本页批读可见候选，核对活动地名包、原有排除与人工锁。兼容旧包时按需复用已验证的索引。单项 PUT 传回 `suggestion_token`、明确目标、版本及操作 ID，在写事务内重查候选身份、名称、映射和版本。冲突拒绝，重放先核对原请求，旧客户端未传标记时沿用原契约。翻页中确认成功会丢弃旧响应并重读首页。
- 收藏按照片时间显示，最近收藏额外显示收藏时间。普通合集按收录顺序保留稳定的收录编号，计数用“项”，每页批读最多 50 项已发布照片时间。智能合集结果补时间，排除列表标注排除时间并固定显示降序，返回匹配结果沿用原排序。随机卡只在文件位置行提示其他位置，正常及已忽略事件时间轴按公共格式显示到秒。
- 未改数据库、排序键、游标、搜索语义和批量归属契约。检查 tools/diagnostics/packaged_api_smoke.py 及 tools/release_050_* 脚本，原资产列表及静态资源检查仍适用。未执行打包、全仓回归、真实图库或容量验收。

## CLI 验证

- 受影响组合 `test-results/cards-final.xml` 532 通过，最后对缩略图加载失败回退、提示和合集样式范围做了微调，UI 复跑 `cards-ui-final.xml` 287 通过。两次退出 0，无跳过，覆盖重叠。Node 语法、ruff 和 git diff --check 通过。
- 新增探针覆盖同一资产不同时间、推定与未知、排序切换、收录编号间隙、缩略图失败、真实目标绑定、重复点击和分页竞态。合成 API 验证当前映射、候选更新、冲突零写入、同请求重放、旧包校验分支、建议当页一条查询且计划无扫描、合集每页一次时间投影。旧包分支注入已验证 ID 集合，未模拟实际损坏包。SQL 次数不代表真实延迟。
- 首次 pytest 命令无法导入仓库内 tools、tests，改用 python -m pytest。509 项首轮中智能合集观察器测试桩缺排序控件，补齐并断言切换时禁用和恢复。聚焦用例修正模式与来源及重放标志的断言，模拟候选变化改用插入新解析记录，保留原有不可变约束。原 JUnit 与日志留在 test-results/cards-*。
- 独立 GPT-6.2 Sol / low 复核发现分页并发、手动归属提示、地名包映射问题，修复后增量复核未发现阻断。

## 复跑

在仓库根目录执行，使用 Python 3.12.10 和项目本地缓存。下列组合已含 UI 增量节点。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TMP="$PWD\.pytest-tmp"
$env:TEMP=$env:TMP
New-Item -ItemType Directory -Force .pytest-tmp,test-results | Out-Null
$unit='api_queries api_frontend p2_place_directory p2_place_contracts p4_ui2_place_album_nav_a p4_ui2_batch_select_unify p4_ui2_copy_daily_ux p4_ui2_closeout_flow p4_place_cn_ui p4_place_unified_ui p4_place_map_review_ui personal_album_b_place_picker personal_album_c_management p4_ui_photos p4_ui_shell p4_browse_consistency_ui p4_favorites_ux_b_ui p4_location_ui p4_random_browse photo_collections photo_smart_collections smart_collection_frontend photo_window photo_events_ui browse_cards effective_time_catalog effective_time_rules catalog_write_contention_recovery' -split ' '
$integration='api_sources_assets api_frontend_routes p2_place_page p2_place_dataset_api p2_place_api p2_place_resolver p4_place_unified p4_foreground_catalog_write_lane p4_favorites_core p4_favorites_ux_b p4_photo_collections p4_photo_smart_collections p4_random_browse_api photo_events_api p3_person_place_interleave' -split ' '
$files=@($unit | ForEach-Object {"tests/unit/test_$_.py"}) + @($integration | ForEach-Object {"tests/integration/test_$_.py"})
uv run --frozen python -m pytest -q @files --basetemp=.pytest-tmp/cards-rerun --junitxml=test-results/cards-rerun.xml
```

## 用户浏览器待验

1. 地点 → 整理地点 → 整理识别建议。核对照片、排名、上级地名和按钮目标。仅在测试库确认，检查刷新、当前归属、失效提示和分页。
2. 收藏切换最近收藏和按时间，检查分组、推定与未知时间。随机浏览检查多位置提示。
3. 普通合集检查收录编号与照片时间，智能合集检查时间、排名、排除与恢复后排序。
4. 精彩事件和已忽略事件核对时间，检查各页长文字、窄窗、打开与返回。
