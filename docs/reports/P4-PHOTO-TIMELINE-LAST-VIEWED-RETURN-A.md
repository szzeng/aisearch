# 关闭照片浏览后返回最后浏览照片

状态：IMPLEMENTED / VALIDATION PENDING。用户自行浏览器验收；用户指定的独立 Terra High 复核及修复复看完成。未提交、未推送。

此前公共 `viewerNavigation()` 统一管理上一张、下一张、滚轮、键盘和缩略图切换；首页、人物（包括人物合集）、地点及普通照片合集关闭回调先取得 `navigation.current()` 和有效性，再释放导航并对变化的目标调用局部恢复。公共查看器的关闭按钮、ESC、遮罩和历史 Back 均进入现有关闭事件。未翻图时这些入口不调用恢复。

实际缺口：切换至视口外或已回收照片时，原逻辑更新 asset_id 却保留上一张的 top。现在每次选择均重新采集该照片自己的 ID、anchor、scope 对应 generation/revision、窗口尺寸和有效 top；视口外或坐标无效时 top 为 null。恢复只在身份、generation、revision、窗口尺寸和有限坐标均匹配时按位置差补偿，否则调用原有滚动到可见区域及局部页面恢复。原照片直接关闭无额外恢复请求；导航历史 Forward 重新打开时重新采集当前照片位置。取消或无效导航清理位置，不增加持久化或缓存。原有 API、排序、资源限制与主动离开协议未改。

## 验证

`$env:UV_CACHE_DIR='.uv-cache'; uv run pytest -q tests/unit/test_p4_ui_photos.py tests/unit/test_photo_view_info_ui.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_p4_ui2_place_album_nav_a.py --tb=short --junitxml=test-results/P4-PHOTO-LAST-VIEWED-RETURN-FINAL.xml --basetemp=.pytest-tmp/photo-last-viewed-final-2`：47 项通过，exit 0。Node 对时间轴脚本和两份合成测试脚本语法检查通过，`git diff --check` 通过。

合成导航检查选择后的 `current()`、视口外目标不使用旧 top 而滚入可见区、视口内目标按自身位置补偿、窗口改变时可见性回退、已回收页按最后照片局部恢复及现有范围/revision 边界。共享查看器模拟覆盖上一张/下一张、滚轮、缩略图、左右键、关闭按钮、ESC、遮罩和 Back；检查关闭事件的最后照片与单次回调。各入口的已有关闭调用链已核对；合成测试不等同于逐入口真实浏览器验收。带新回归测试的 `3f2043d` 原始脚本实际失败于视口外照片未滚入可见区（JUnit `test-results/P4-PHOTO-LAST-VIEWED-BASELINE.xml`），修复后通过。

未访问真实照片库，未运行全仓、GPU、模型或打包。用户自验首页、人物、人物合集、地点与普通照片合集的连续翻图、关闭和返回；实际窗口变化与滚动位置依赖浏览器布局，仍待用户检查。

## 用户反馈：返回后此前照片消失

用户确认关闭后时间轴直接从最后照片附近开始。复现为：时间轴加载至第 100 张，在查看器翻至尚未加载的第 135 张；先前未知页面分支调用 `reset(anchor)` 清除原时间轴。现对查看器中向前翻到已加载范围以外的目标，沿原 cursor 串行续页直至目标出现，不重置 generation；每次最多 64 页，保持单页请求、8 活动页和 64 描述页上限。若未找到或请求失败，保留原时间轴并提示，不能保证超出这项边界的目标自动定位。向前续页响应增加 revision 核对；切换 scope 的迟到响应不得混入新范围。目标已在 DOM、已知回收页及旧有保守回退沿用原逻辑；特别是逆向超出已知范围或描述预算淘汰仍可能使用原 anchor 重置，不能宣称所有场景均无重建。

新增合成 100→135 回归在修复前因 generation 被重置而失败，原 JUnit `test-results/P4-PHOTO-RETURN-LOST-HISTORY-BEFORE-2.xml`；修复后验证第 1 张仍存在、目标出现、后续 cursor 和无重复，并覆盖 revision 变化及 scope 切换的迟到响应。首次测试准备发生 JS 重复声明语法错误，已修正；适配器探针最初仅等待 anchor 请求，后按现有续页请求行为扩展，原 JUnit 均保留。最终四文件 JUnit 47/47（`test-results/P4-PHOTO-RETURN-LOST-HISTORY-FINAL.xml`，exit 0），Node 和 diff-check 通过。用户真实浏览器复测、回收占位区向上浏览及独立 DS-H 复核仍待完成；不提交、不推送。

## 独立 Terra High 复核（2026-12-11）

用户指定独立 Terra High 全受影响面复核。发现两处：较早异步恢复可能覆盖后来关闭的目标；浏览器 Forward 重开在 B 后翻回首次打开的 A，入口仍按首次打开 ID 判断而跳过恢复。现用当前会话身份判断是否移动，并以恢复代次使旧请求失效；后续未加载目标等待在途请求后继续恢复。复看发现排队方法名称未绑定，已修并补充同页/跨页排队回归；独立复看无剩余确定问题。人物页原先疑似 Forward 无法恢复的判断，经核实 `onNavigationReopen` 会恢复导航引用，复核者已撤回。

最终定向四文件 47/47（`test-results/P4-LAST-VIEWED-REVIEW-VERIFIED.xml`，exit 0），独立复跑 47/47；Node 语法与 diff-check 通过。扩大五个关联测试文件得到 54 passed、4 failed（`test-results/P4-LAST-VIEWED-REVIEW-FINAL.xml`）；将对应源码临时切回 HEAD 单独复跑四个失败节点，4 项均仍失败（`test-results/P4-LAST-VIEWED-REVIEW-EXTENDED-BASELINE.xml`，exit 1），涉及既有测试模拟缺失 `AIPhotoTime` 与旧资源版本断言；未把它们计为通过，也未改写断言。用户浏览器复测、逆向未知页及此前列出的回收占位区和 64 页边界仍待验；不提交、不推送。

## 用户复测

2026-12-11 用户反馈测试没有问题，并授权提交及推送；具体入口、滚动距离和窗口条件未逐项说明，不据此追认未测边界。
