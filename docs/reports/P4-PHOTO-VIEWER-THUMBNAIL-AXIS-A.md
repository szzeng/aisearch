# P4-PHOTO-VIEWER-THUMBNAIL-AXIS-A 报告

状态：IMPLEMENTED / VALIDATION PENDING（2026-12-13）。基线 HEAD `50bb644`；叠加 P4-PHOTO-BROWSE-RESOURCE-LIFECYCLE-A 的未提交改动。用户已授权两项改动一同提交推送。

## 实现与边界

公共查看器缩略图竖向滚轮复用已有切图、忙状态、写入保护和舞台共享节流；修饰键和主要横向滚轮保留原行为。缩略图轴独立于大图，21 项初始窗口、最多 10 项续载、最多 31 个 DOM，向相反侧回收；按仍可见节点的实际位置补偿，程序滚动不触发连锁续载。普通导航按钮更新不重建独立窗口，当前大图离开窗口时重新定位。关闭取消续载，重复结果拒绝，临时失败可重试。

时间轴使用与主导航记录分离的有界游标窗口，校验范围及 revision；PhotoWindow 复用现有邻居、页面恢复和游标，并有限保护缩略图边界及行走节点，首次锚定页面之前支持反向分页。首页、收藏、搜索、人物、地点、地图、普通/智能合集及随机批次接入对应窗口或既有有效列表。地图聚合起点反向空页不再误请求首项。无后端 API、schema、新媒体或原图加载改动；无真实图库访问。仅有已加载范围、不能可靠分页的旧特殊列表只展示其已知范围。

## 验证

- 最终定向：`uv run pytest -q tests/unit/test_p4_ui_photos.py tests/unit/test_photo_window.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_photo_view_info_ui.py tests/unit/test_baidu_cell_paging.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_photo_resource_lifecycle.py --basetemp=.pytest-tmp/thumbnail-axis-final9 --junitxml=test-results/thumbnail-axis-final9.xml`，退出码 0，92/92（含与当前工作区生命周期变更的重叠面）。
- 最终扩大组合追加搜索、搜索人物入口、地点 UI：134 项中 126 通过、8 失败，退出码 1（`test-results/thumbnail-axis-final8.xml`）。同八项在隔离的 HEAD `50bb644` 源码与测试下复现（`thumbnail-axis-baseline.xml` 与 `thumbnail-axis-baseline-location.xml`）：搜索筛选页计数断言 1、人物搜索预览文案 4、人物页测试桩缺少 `showCachedVersion` 2、搜索地点投影静态断言 1。未修改或隐藏这些失败，不称扩大组合通过。
- 较早本任务测试中的版本引用、模拟时间轴 `resume` 和人物窗口 `setThumbnailEdges` 桩失败已按当前接口修正并在最终定向组合复跑通过；初始 JUnit 保留。
- 合成探针覆盖滚轮上下、共享节流、修饰键、跨多页及顺序、DOM 上限、左右补偿、失败重试、取消、版本/范围失效和远距选中；地图聚合首边界单独验证。JS `node --check` 与 `git diff --check` 通过。

## 待完成

用户反馈简单浏览器测试 OK，未逐项说明首页时间轴、搜索或人物、地图或普通列表三条路线的覆盖；未验证真实图库规模延迟。用户接受独立 Terra High 全受影响面工程审查；审查发现初次及边界续载无可靠重试、范围失效未传播、切图取消及并发迟到提示等问题，均已修复并经同一审查者复看，已检查范围内无剩余阻断性发现。独立审查者复跑两个 Node 探针通过，未独立复跑完整组合；该审查不是 DS-H。用户未逐项说明浏览器测试覆盖，不声称完整逐项验收；对上一项生命周期改动的独立验收状态不作推断。原始 JUnit 在忽略目录 `test-results/`，隔离基线在 `.tmp/`。

## Terra High 复核后的验证

修复后受影响组合 `uv run pytest -q tests/unit/test_p4_ui_photos.py tests/unit/test_photo_window.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_photo_view_info_ui.py tests/unit/test_baidu_cell_paging.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_photo_resource_lifecycle.py --basetemp=.pytest-tmp/thumbnail-axis-terra-final --junitxml=test-results/thumbnail-axis-terra-final.xml` 退出码 0，92/92；包含重试、失效、取消及范围变更迟到网络错误的合成覆盖。单一请求约束适用于缩略图初始读取和续载共享的请求槽，时间轴主导航既有预取可与其并发。此前扩大组合的 8 项基线失败仍保留，不称扩大组合通过。

2026-12-16 跟随修复：切换当前资产时，已加载且处于视野外的当前缩略图滚动到最近的可见边缘；可见时不移动，手动滚动本身不触发回跳，程序滚动沿用原有抑制逻辑，隐藏后重新显示时恢复当前缩略图可见。未改变分页或窗口上限。定向 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_resource_lifecycle.py tests/unit/test_photo_window.py tests/unit/test_person_preview_navigation_ui.py --basetemp=.pytest-tmp\strip-follow-final --junitxml=test-results\strip-follow-final.xml --tb=short`：74 passed，退出 0；Node 语法和 diff-check 通过。用户自行浏览器验证滚轮、键盘与手动拖动；未访问真实图库，独立工程复核待完成，状态 IMPLEMENTED / VALIDATION PENDING。

用户反馈测试可以，授权提交和推送；未逐项说明入口及操作覆盖。独立复核仍待完成。
