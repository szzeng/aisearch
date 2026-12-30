# 回忆按年自动加载与精选优化

2026-12-30 · [任务卡](../tasks/P4-MEMORIES-AUTO-A.md) · 基线 333a7e1 · 范围验收通过

## 使用效果与边界

- 「往年今日」「那年这个月」以前只在点击后读取下一批，重进从首批重置游标。现首批即显示，后续每隔至少 80 ms 串行接续，包括空批次。离开或切换时取消，陈旧游标自动重取一次，重复游标、持续冲突或其他错误停止并提供重试。修复历史返回时重复请求。
- 同一页面保留两个分类的卡片和进度，返回核对服务日期、图库过滤修订、收藏修订与时间规则后复用。整页刷新仍会自动分页。后端持久缓存从近 10 个日历年改为实际访问的年份，含空结果，沿用 32 项共享上限及 64 KiB 文件限制，超出会淘汰。新算法、数据库身份、相应日期或修订变化触发失效。旧合集不变。
- 月份先探测有照片的日期，日、月再按日期数量分成每天 2、4 或 8 段做索引取样。拥挤时段兼顾两端，两端各被连拍占满时补采中间。每年每类最多 240 个候选，收藏按主键批量读取。优先覆盖不同分钟和日期，均衡每个日期的入选数，优先覆盖不同的 6 小时时段，同等条件优先收藏，再考虑时间间隔。超过 24 天优先保留含候选收藏的日期并均匀抽取。首张兼作封面，其他按时间排列，最多 24 张。
- 收藏优先限候选范围。按分钟减少重复仍可能保留连拍，不评价画质、不做人脸或相似图推理。时间轴、全部照片、保存入口、事件、API 和数据库结构不变。核对打包冒烟脚本，无入口契约变更。

## 验证

在仓库根目录、Python 3.12.10、项目内临时目录执行以下命令。原始证据留在忽略目录 test-results/。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
uv run --offline --frozen python -m pytest -q tests/unit/test_p4_photo_memories.py tests/unit/test_p4_memories_timeline_ui.py tests/integration/test_p4_photo_memories_api.py tests/integration/test_effective_time_api.py tests/unit/test_p4_perf_timeline.py tests/unit/test_p4_browse_consistency_ui.py tests/unit/test_p4_favorites_ux_b_ui.py tests/integration/test_p4_favorites_core.py tests/integration/test_p4_photo_collections.py tests/unit/test_photo_events_ui.py tests/unit/test_p4_ui_flat_icon_theme.py tests/unit/test_p4_location_ui.py --basetemp=.pytest-tmp/mem-auto-final --junitxml=test-results/mem-auto-final.xml
node --check src/photo_search/web/app.js
git diff --check
```

- 首轮 mem-auto-initial 101 通过、1 失败，旧断言要求点击提示。改为验证自动续载提示及行为，保留无轮询和失败恢复断言。mem-auto-b 171 通过。独立 GPT-6.2 Sol / low 指出查询次数、前后连拍掩盖中间、收藏挤掉时段问题。改为分批索引查找，每年最多 4 批范围查询，每批有效时间分支 1 条或按可信来源各 1 条，每条保留取消和 75 ms SQLite 执行预算。补 SQL 数、计划、收藏、时段与补采断言。mem-auto-c 172 通过，复核再修补采满额时丢失尾部，验证首尾分钟。最终 mem-auto-final **172 通过，0 跳过，退出 0**。独立复看无剩余阻断。JS 和 diff 静态检查通过。性能用例有原有 record_property 与 xunit2 兼容提示。
- 内置浏览器在 127.0.0.1 使用项目内隔离副本和 26 张合成图，正常启动一次性会话并选择合成图库。桌面看到日分组从 10 组自动变为 13 组。切月也是 13 组。430×780 下控件、状态、两列卡片可见，无横向溢出。打开 2013 年 12 月同一天的 14 张精选，收藏首位，返回月分组仍为 13 组且恢复下方位置。切回日、刷新仍自动显示 13 组。日志确认首次日/月各两次读取，返回与切回各一次首批校验。截图已观察，未另行导出。浏览器验证后仅修正双端连拍补采边界，已由最终定向组合覆盖。
- 未测真实图库、容量、200% 原生缩放或打包。浏览器未实际创建合集，保存契约由定向测试覆盖。未执行全仓，不承诺大库时延。

## 精彩事件只读评估

现有日摘要增量更新、90 天日常过滤、常住地裁剪、人工封面及忽略/恢复值得保留。按 [入口](../../src/photo_search/api/context.py)、[日聚合](../../src/photo_search/api/photo_events_accumulator.py)、[规则](../../src/photo_search/api/photo_events_rules.py)、[过滤](../../src/photo_search/api/photo_events_routine.py)、[封面](../../src/photo_search/api/photo_events_enrichment.py) 与 [重放](../../src/photo_search/api/photo_events_simple_replay.py) 复核。以下为代码和合成规则探针结论，未统计个人图库的误判率。

1. **先改善自动封面。** 当前仅在预览的首、中、末三张里找收藏。合成 8 张预览仅第二张收藏，仍用了首张。建议对当前显示页最多每事件 24 张预览批查收藏，人工封面始终优先。仅变更展示选取即可，无需重新整理历史。
2. **再支持同日多场活动。** 普通单日窗口在 4 小时内至少 20 项、3 个十分钟段、跨度至少 20 分钟，只保留最密的一段，另有跨午夜逻辑。无 GPS 合成数据，上午 9 点起 32 张、下午 6 点起 36 张，分别每两分钟一张。两段独立均通过候选及质量检查，同日合并只产出晚间 36 张。建议保留间隔明显且各自符合条件的独立窗口，继续合并重叠及连拍。需验证跨午夜、旅行覆盖、事件身份和人工决定。
3. **有选择地补回小活动。** 同样间隔 18 张未达初筛，24 张能成为候选，但被标为 GPS 不足。先评估收藏、已有重要人物等信号能否保护小活动。按 90 天过滤后的候选可恢复，未达初筛的活动无法通过恢复找回。避免直接全局降门槛。
4. **旅行和性能暂不重写。** 连续日期、相邻拍摄间隔最多 36 小时、最长 14 天，旅行需至少两个可定位日、每个有效日至少 4 条 GPS、组内至少 8 条且日中心跨度至少 15 公里。先判旅行再裁剪常住地边界。断拍一天可能拆开旅行。保留现有判断，先抽样评估再决定是否桥接。增量只重扫变化日，但仍可能重放历史日摘要，发布阶段集中读取候选，前端按类别整组渲染。建议先测长历史下的整理和展示耗时，再决定是否分段发布或分页。

探针使用内存 SQLite 与真实规则函数 new_day、add_photo、activity_event、activity_quality、covers。复跑脚本保存在本机 .tmp/mem-auto-event-probe.py，输出在 test-results/mem-auto-event-probe.txt。未修改精彩事件逻辑。
