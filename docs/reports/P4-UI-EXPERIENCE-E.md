# 个人相册优化第四批 · 遗漏收尾

2026-12-29 · IMPLEMENTED / VALIDATION PENDING · [任务卡](../tasks/P4-UI-EXPERIENCE-E.md) · [逐页方案](P4-UI-EXPERIENCE-A.md)

## 八项处理结果

1. 随机浏览在换批旁标明实际抽取量和已跳过量。抽取失败提示重抽，摘要读取失败可重试同一批。空批与失败分开，保留上一批时明确说明。
2. 有勾选时提示浏览模式、来源和筛选范围变化的影响。收藏说明排序和日期条跳转，搜索说明重新搜索、排序和筛选。沿用既有清空时机。
3. 修改未提交的关键词时，无结果只提示提交。有旧结果才标明显示范围，仍具备保存条件时再区分排名候选、筛选结果与搜索规则。没有改搜索解析、提交或凭据。
4. 地点空态提示切换层级或查看整理地点，保留省份索引缺失的可能性。
5. 待整理页解释已分组待命名和未识别人脸的区别。
6. 模型卡分列文件准备、启用及索引状态。说明运行环境在此未验证，图库覆盖继续按需核验。不触发模型加载或额外检查。
7. 批量按钮明确清理失效记录，确认列出关联影响、原文件保留及不可撤销。数据库备份入口和完成提示说明包含人工整理、不含原图、外部向量库、人脸外部文件及模型。保留目录校验、自动清理和保护门禁。
8. 地图三项旧测试适配现用多格接口、共享窗口和返回校验。补测发现接口把每页条数绑定到游标。回收不足 48 项的首尾页后，原先用剩余条数请求会被拒绝。仅地图启用固定页长，保留短页独立边界，从靠近列表内部的一端向外读取，核对两端游标和条数。保留版本、范围与并发校验。其他窗口默认逻辑不变。

## CLI 结果

- 以 4839448 加前三批工作区为起点。beforeE 共 296 项，293 通过、3 失败，退出 1。两项调用已移除的旧聚合函数，一项仍按无参数返回函数和旧中心点代码截取源码。三项保留原测试名和目标。共享窗口验证单请求、独立取消信号与顺序，旧式回退请求另验同条件共用与不同条件隔离。
- quickE 共 42 项，41 通过、1 失败，退出 1。真实合成多格接口用 48 项游标请求 7 项得到 422。edgeBefore 在共享窗口重现错误页长 7，退出 1。修复后验证 391 项列表回收两端各 7 项的场景。接口另验同页长的双向、无效锚点和版本失效，保留改变页长应被拒绝的断言。
- expandedE **375 项通过，零失败、错误和跳过**，覆盖全部原始 296 项。进一步用合成图库定位第 36 张，回读前 35 张并以 48 项游标恢复，headE 1 项通过。细化搜索保存提示与随机重试断言后 lastErun 44 项通过。后两轮均是子集，三轮退出 0。最终按 JUnit 用例名去重为 **375 项组合证据**。日志和 XML 位于 test-results/ui-finish/。
- 18 个工作区 JS 语法检查、变更测试 Ruff、资源版本与 git diff --check 通过。独立 gpt-6.2-sol / low 复核并复看地图修复。未改后端接口、打包入口、数据库或依赖，地图选用局部参数，已扩测共享消费者，无全量触发。
- 没有新增抽样、查询、滚动测量、模型核验或轮询。地图沿用一次最多 48 项、最多 8 个活动页的正常裁剪策略。未做真实图库规模与延迟测试。

## 复现

仓库根目录，Python 3.12.10 与现有项目依赖。

~~~powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONUTF8="1"
$env:HF_HUB_OFFLINE="1"
$env:HF_HOME="$PWD\.tmp\ux1229\hf"
New-Item -ItemType Directory -Force test-results/ui-finish | Out-Null
$cases = @(
    "tests/unit/test_p4_random_browse.py"
    "tests/unit/test_p4_ui_photos.py"
    "tests/unit/test_p4_favorites_ux_b_ui.py"
    "tests/unit/test_photo_folder_ui.py"
    "tests/unit/test_search_browse_return.py"
    "tests/unit/test_search_text_mode_ui.py"
    "tests/unit/test_p4_ui2_closeout_flow.py"
    "tests/unit/test_p4_ui2_place_album_nav_a.py"
    "tests/unit/test_p4_place_unified_ui.py"
    "tests/unit/test_p4_ui_people_d.py"
    "tests/unit/test_person_inbox_hide_ui.py"
    "tests/unit/test_person_inbox_confirm_ui.py"
    "tests/unit/test_person_inbox_create_ui.py"
    "tests/unit/test_p4_embedding_check_ux.py"
    "tests/unit/test_personal_album_c_management.py"
    "tests/unit/test_p4_storage_ui.py"
    "tests/unit/test_p4_ui2_copy_daily_ux.py"
    "tests/unit/test_p4_ui2_batch_select_unify.py"
    "tests/unit/test_p4_map_open_race.py"
    "tests/unit/test_p4_map_context_restore.py"
    "tests/unit/test_baidu_map_engine.py"
    "tests/unit/test_photo_window.py"
    "tests/unit/test_api_frontend.py"
    "tests/integration/test_p4_random_browse_api.py"
    "tests/integration/test_p4_storage_ui.py"
    "tests/integration/test_p4_place_map_api.py"
    "tests/unit/test_baidu_cell_paging.py"
    "tests/unit/test_p4_map_first_page_reuse.py"
    "tests/unit/test_p4_ui2_map_photo_hover.py"
    "tests/unit/test_photo_resource_lifecycle.py"
    "tests/unit/test_p4_map_focus_retry.py"
    "tests/unit/test_p4_map_stall.py"
    "tests/unit/test_smart_collection_frontend.py"
    "tests/unit/test_p4_browse_consistency_ui.py"
    "tests/unit/test_p4_memories_timeline_ui.py"
    "tests/unit/test_photo_events_ui.py"
    "tests/unit/test_photo_date_navigation.py"
    "tests/unit/test_p4_person_collection_ui.py"
    "tests/unit/test_photo_view_info_ui.py"
    "tests/unit/test_baidu_map_region_search.py"
)
uv run --no-sync python -m pytest -q --tb=short --disable-warnings @cases --basetemp=.pytest-tmp/ui-finish-recheck --junitxml=test-results/ui-finish/recheck.xml
uv run --no-sync ruff check (git diff --name-only -- tests | Where-Object { $_ -like '*.py' })
node --check tests/unit/fixtures/map_cells_window_probe.js
git diff --check
~~~

## 桌面待验

按用户要求没开浏览器，未访问真实图库。1920×1080 及以上重点看随机换批和重试，勾选后切换筛选和排序，首次输入与修改关键词时的保存提示，地点空态、人物待整理和管理页范围说明。地图可从聚合照片中段进入，滚动多页再返回首尾和大图原位置。仅核对维护提示无需实际清理。视觉、真实交互和地图服务连通性待验。
