# 照片时间轴返回定位与局部恢复

状态：IMPLEMENTED / VALIDATION PENDING。用户自行浏览器验收待完成；按用户指定独立 Terra High 全受影响面复核及修复复看已完成，不得标 PASS。

原回收策略以最新加载页为中心，回收页从活动列表移除且合并占位区丢失中间页身份；查看器最终目标不在 DOM 时直接 `reset(anchor)`，导致整轴清空与重新请求。

回收改按视口距离优先并临时保护查看器目标，保留最多 64 页的轻量 ID/anchor、分组边界和高度。连续占位合并时保留各页片段；更老的无描述占位合并为匿名高度。已存活照片直接定位，已知回收页以首 anchor 获取并核对完整 ID、anchor 和 revision，再在原位置拆开占位、只插入该页；续页 cursor、页号、分组和筛选不变。页面邻接时处理跨页分组标题，恢复时校验 generation、revision 及页面身份；版本失配暂停续页。未知/过期描述继续按 anchor 安全回退。记录查看器目标位置并在窗口未改变时补偿，改变时滚动到可见范围。自动接近恢复未实现，保留原有手动重新定位。8 活动页、10 明细页、64 描述页及一个恢复请求的上限未上调；不改后端、数据库和地图。

## 验证

`$env:UV_CACHE_DIR='.uv-cache'; uv run pytest -q tests/unit/test_p4_ui_photos.py tests/unit/test_photo_view_info_ui.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_p4_ui2_place_album_nav_a.py --tb=short --junitxml=test-results/P4-PHOTO-TIMELINE-RETURN-OPTIMIZE-FINAL.xml --basetemp=.pytest-tmp/timeline-return-final`：47 passed，exit 0。新增 Node 合成测试以 50 项/页执行 30 页与 70 页，覆盖中间页拆分、直接返回不请求、续页游标、相邻同日标题、模拟 17px 补偿、64 描述回退、revision 变化、scope 切换迟到响应、恢复请求去重及活动数限制。它不是实际滚动布局或真实图库性能测试。

首轮 22 失败；基线原代码复跑同样 22 失败。旧测试的模拟未提供当前 `AIPhotoTime`、AbortController 和预览 Blob 接口，补齐模拟且保留原断言；最终 47/47 关闭这些节点，原 JUnit 与中间失败保存在 `test-results/`。Node 对产品脚本及新增测试语法检查、`git diff --check` 通过。未跑全仓、模型、GPU、打包，不访问真实图库。

## 待验

- 用户实测首页、人物、地点和普通合集，长时间轴下翻、连续翻图关闭、向上浏览及继续续页；检查是否跳位、重图、漏图、重复日期标题和原有地点历史返回。
- 同一窗口实际布局误差 ≤16px、窗口变化后可见性、窄窗口和真实页面性能均未测。原合成页面首次尝试因既有测试页缺少 `AIPhotoTime` 而失败，不计为产品通过；按用户要求后续浏览器由用户自测。
- 用户指定的独立 Terra High 复核已完成；自动恢复为可选项，本次未做。

## 独立 Terra High 复核与修复（2026-12-10）

用户指定独立 Terra High 全受影响面复核。复核发现局部恢复等待期间并发续页可能合并并移除所持有的占位节点，或在超过 64 页时淘汰在途描述，分别导致恢复失败或误报版本变化。现已在响应后重新定位当前占位节点，并在淘汰时保护一个在途描述，描述总数仍不超过 64。新增合成交错测试明确验证原占位节点被合并删除、以及请求在途跨越 64 页。首轮新测试的版本失配目标恰被前一场景恢复，因测试状态冲突失败；改用另一回收目标后通过，原 JUnit 保留。

修复后受影响四文件 JUnit 47/47，`test-results/P4-TIMELINE-TERRA-FIX-FINAL.xml`，exit 0；Node 语法与 diff-check 通过。独立 Terra High 复看确认并发问题关闭、未发现本修复新增确定问题，独立重跑 47/47，`test-results/P4-PHOTO-TIMELINE-RETURN-TERRA-FOLLOWUP.xml`，exit 0。用户自行浏览器验收和真实位置精度仍待完成，状态仍为 IMPLEMENTED / USER VALIDATION PENDING。

## 用户验收

2026-12-10 用户反馈检查没有问题，并授权提交。用户未逐项说明检查的入口、窗口或位置误差，故不将该反馈写成 16px 测量或完整场景逐项通过；不推送。
