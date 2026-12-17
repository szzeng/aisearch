# P4-PHOTO-BROWSE-SIMPLIFY-A 实施报告

状态：**IMPLEMENTED / USER CHECKED**。用户反馈“测试了下还行”，未逐项说明覆盖，不将完整浏览器验收标记为 PASS。用户明确接受独立 6.2 Sol 轻审核，不再要求 DS-H 完整审查。

## 实施

- 全部照片保留时间轴和随机浏览；移除普通列表入口、专属窗口加载、查看器导航、旧排序及专属刷新。收藏继续使用独立窗口和排序。旧列表快照回落时间轴，兼容拍摄范围及可用视频条件，不沿用旧列表锚点；回忆链接保留精确时间边界。详情返回保存时间轴的日期状态、范围和定位信息。
- 高级筛选默认折叠，编辑与生效分离；支持单边日期、含当日结束、编码、秒数和分辨率，显示生效摘要及错误。应用视频技术条件时使用视频范围；选择照片清除视频条件。日期/年份切换、定位与日期状态沿用时间轴范围语义。
- `timeline/assets` 与 `timeline/periods` 使用同一视频谓词与可信拍摄日期条件；条件绑定游标和恢复锚点。视频技术参数变更更新已有 catalog filter revision；无变化发布保持幂等。日期统计、请求世代与取消逻辑沿用既有机制。
- 时间轴接入现有按资产 ID 的批量选择与收藏：全选和反选限当前呈现的有界项，回收后的已选 ID 保留，范围变化清除选择。复用 500 项上限及已有批量接口。
- 照片浏览、随机、收藏、搜索含时间浏览、回忆、普通和智能合集、地点与地图照片路径接入共享整卡点击；人物照片及人物/地点/回忆入口沿用已有按钮并调整基础反馈。人物合集入口也接入整卡默认操作。独立收藏、选择及合集操作仍使用自身控件。公共缩略图、媒体标识、焦点和溢出提示继续复用；普通照片缩略图采用 4:3，地图保留方形，人物头像与查看器缩略图保留特殊比例。时间轴、人物、地点、回忆及查看器缩略图悬停不再上浮或放大，并支持减少动效。
- 新增长期卡片维护约定；未修改数据库 schema、原图或真实图库，未引入新框架或服务。

## 验证

- 受影响主组合 JUnit `test-results/P4-PHOTO-BROWSE-SIMPLIFY-A-final.xml`：289 passed，0 failed，exit 0；后续针对返回状态、人物合集、筛选和共享点击等增量 `...-last.xml`：101 passed；空结果提示及查询计划增量 `...-final-delta.xml`：43 passed；批量收藏图标刷新修复后 `...-selection-final.xml`：23 passed。批次有重叠，属于组合证据，不称单次全仓通过。主要测试模块和结果保留在各 JUnit 中。
- `tests/unit/test_api_frontend.py` 最后运行 99 passed、11 failed（`...-api-static-last.xml`，exit 1）。隔离 HEAD 基线为 98 passed、12 failed（`...-head-static.xml`）；逐节点比较当前 11 项均在 HEAD 失败，无新增失败。基线独有的旧列表断言已按新时间轴条件重写并补相关行为覆盖；原失败和结果均保留。
- 期间扩大组合曾遇旧资源版本、旧列表断言、陈旧 fixture 及新增测试桩不完整；已更新确实过时的期望或修正测试桩，并在后续相关组合复跑。历史失败 XML 未覆盖。初次尝试的 `...-ui.xml` 因测试文件名不存在未运行，不算通过。
- 涉及文件 Ruff、Node 语法及 `git diff --check` 通过。查询计划探针确认无高级条件无视频参数探测，有条件按资产主键读取视频事实；不据此推断端到端延迟或真实图库规模能力。无需 30 万专项，未做真实图库性能测量。

复现最近的批量收藏与范围回归（在仓库根目录，使用项目本地 uv 缓存）：

```powershell
$env:UV_CACHE_DIR='.uv-cache'
uv run pytest -q tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_p4_ui_photos.py tests/integration/test_p4_favorites_core.py --junitxml=test-results/P4-PHOTO-BROWSE-SIMPLIFY-A-selection-final.xml --basetemp=.pytest-tmp/P4-PHOTO-BROWSE-SIMPLIFY-A-selection-final
uv run pytest -q tests/unit/test_api_frontend.py --junitxml=test-results/P4-PHOTO-BROWSE-SIMPLIFY-A-api-static-last.xml --basetemp=.pytest-tmp/P4-PHOTO-BROWSE-SIMPLIFY-A-api-static-last
```

## 待验与边界

- 按用户要求未操作浏览器，所有主要入口的实际视觉、窄屏、键盘、整卡点击、选择与独立按钮隔离、分页恢复、查看器及地图联动均待用户验收；自动化不能代替真实页面。
- 用户接受独立 6.2 Sol 轻审核替代原定 DS-H 完整受影响面审查；轻审核不等同完整审查，覆盖范围和局限见下文。全仓、真实图库和真实性能未验证。
- 未提交、未推送。

## 6.2 Sol 轻审核与修复

独立只读轻审核发现两项 P2：清除日期未同步外层范围缓存，重新应用相同日期可能继续显示旧结果；日期统计接口的时长参数缺少 SQLite int64 上限，超大整数可能导致 500。已分别使范围缓存失效，以及为两个时长参数增加上界；更新首页脚本资源版本。

回归命令：`uv run pytest -q tests/unit/test_p4_ui_photos.py tests/unit/test_p4_ui_timeline_core.py tests/integration/test_p4_video_media.py tests/integration/test_p4_ui_timeline_integration.py --junitxml=test-results/P4-PHOTO-BROWSE-SIMPLIFY-A-review-fix.xml --basetemp=.pytest-tmp/P4-PHOTO-BROWSE-SIMPLIFY-A-review-fix`，55 passed、0 failed、exit 0。使用项目本地 `.uv-cache`；Ruff、Node 语法及 diff-check 通过。相同独立审核者只读复看确认两项关闭，无确定新增问题，未独立重跑测试。用户接受该轻审核，未进行 DS-H 全受影响面审核；浏览器仍由用户验收，未提交推送。

2026-12-17 用户反馈浏览器“测试了下还行”，未逐项列出检查范围；用户授权提交推送。原本未逐项确认的视觉、异常与资源验证不追认完成。
