# 照片浏览生命周期与资源释放

状态：IMPLEMENTED / VALIDATION PENDING；基线 `50bb644`。不提交、不推送；真实浏览器由用户手动验收。

时间轴复用现有取消、代次、观察器和恢复机制，临时隐藏时保留页面及游标，恢复后重连并重试中断的首次请求或摘要；首页、普通合集、人物相册实际隐藏切换接入。首页详情查看器使用中的窗口保持可用。PhotoWindow 的普通回收及 reset/restore/dispose 统一执行释放，回调异常不阻止图片和节点清理；收藏及搜索窗口解除缩略图观察、释放 URL，搜索切换时释放被替换的旧缩略图。地图保留原有回调；直接图片复用公共释放。入口脚本版本已更新。

修改：`src/photo_search/web/{photo-timeline.js,photo-window.js,app.js,search.js,persons-albums.js}` 及对应 HTML 缓存版本；测试 `tests/unit/{photo_window_probe.js,photo_timeline_auto_restore.js,photo_resource_callbacks_probe.js}`。

## 验证

- `uv run --no-sync pytest -q tests/unit/test_photo_window.py tests/unit/test_p4_ui_photos.py tests/unit/test_p4_ui_timeline_core.py tests/unit/test_p4_map_virtual_grid.py tests/unit/test_p4_map_thumbnail_markers.py tests/unit/test_p4_map_cluster_preview.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_p4_person_collection_ui.py tests/unit/test_smart_collection_frontend.py tests/unit/test_p4_favorites_ux_b_ui.py --junitxml=test-results/photo-resource-lifecycle-incremental.xml --basetemp=.pytest-tmp/photo-resource-lifecycle-incremental`：109 项通过，exit 0。运行期间最后追加搜索切换释放，搜索部分由下组覆盖。
- `uv run --no-sync pytest -q tests/unit/test_photo_window.py tests/unit/test_p4_search_similar_asset_ui.py tests/integration/test_p4_search_time_browse.py --junitxml=test-results/photo-resource-lifecycle-search-final.xml --basetemp=.pytest-tmp/photo-resource-lifecycle-search-final`：46 项通过，exit 0，与上组有重叠；均使用项目 `.uv-cache`。
- 四项 Node 探针 `photo_window_probe.js`、`photo_timeline_auto_restore.js`、`photo_timeline_local_restore.js`、`photo_resource_callbacks_probe.js`：exit 0；后者在最终搜索调整后单独复跑 exit 0。覆盖窗口清理、回调异常、宿主节点、暂停续页、首次请求及摘要迟到、实际缩略图释放回调。并不替代真实浏览器内存测量。
- 五个修改的 JS 文件 `node --check` 及 `git diff --check` exit 0；最终搜索/窗口修改后相应语法和 diff 再验 exit 0。未修改 Python 产品代码，不运行 Ruff。
- 扩大组合 `test-results/photo-resource-lifecycle-r4.xml`：119 项、117 通过、2 失败、exit 1；执行期间共享窗口代码继续修改，不视为最终单次完整结果。搜索旧测试期待“已显示 205 行”，人物封面旧 harness 缺 `showCachedVersion`；各自在原始 HEAD 文件上复现失败，基线 JUnit 分别为 `photo-resource-lifecycle-baseline.xml`、`photo-resource-person-baseline.xml`。首次组合中的三项搜索接线失败已修，后续相关 46 项通过。未删除断言或跳过测试。

## 未完成

用户实际浏览器：主页反复切换、深滚动位置及日期、收藏/搜索各 30 页、查看器连续翻图与返回、隐藏网络请求、JS Heap/DOM/图片资源稳态均未验证。独立 DS-H 完整受影响面审查未执行；本任务全部要求的边界覆盖与真实性能尚未证明，不能标记 PASS。未访问真实图库，未运行全仓、GPU、模型或打包测试。

## Terra High 独立复核（2026-12-13）

结论：**FAIL，修复待完成**。独立审查覆盖受影响面并报告三项：

1. `photo-timeline.js` 恢复被暂停的首次请求时向 `reset` 传入保存的参数，但 `reset` 在未单独传入锚点时删除其中 `anchor`；带锚点的首次加载可能回到第一页。
2. `persons-albums.js` 同范围恢复后仍调用 `reset()`；从搜索、封面或合集人员页切回可能失去已加载页面和深滚动位置。
3. `photo-timeline.js` 的 resize 定位 RAF 不受暂停取消或暂停代次保护；切换视图后回调仍可能改变滚动位置。

现有缩略图探针直接调用提取的回调，并非通过收藏/搜索窗口实际生命周期触发；地图悬停、人物与合集释放链路亦缺完整行为证据。独立审查执行四个 Node 探针及 `git diff --check`，均 exit 0，不覆盖以上问题。审查仅识别问题，未实施修复；浏览器和独立修复复核仍 PENDING。

## 复核问题修复与复看（2026-12-13）

保留首次加载的原始锚点；人物相册从暂停状态返回同范围时保留页面，仍保留显式刷新和人脸变更刷新；尺寸调整 RAF 在暂停/销毁时取消并校验代次。补充实际收藏、搜索两种窗口的回收/重置/销毁资源释放及地图 hover 清理探针。

Terra High 首次复看确认原三项修复路径，同时发现人物合集迟到响应在适配器内部污染提示、首页恢复滚动 RAF 迟到两项竞态。现已分别在响应处理前验证请求取消和相册身份，在恢复滚动前验证 owner、视图、模式、暂停和代次。Terra High 对后续修复独立复看未发现新增确定问题；新增探针分别测试取消与范围变化，以及 owner、视图和模式变化。人物及普通合集默认图片释放沿用 PhotoWindow 通用资源清理，单独入口实际释放行为仍未完整测量。

最终受影响组合：`uv run --no-sync pytest -q tests/unit/test_photo_window.py tests/unit/test_p4_ui_photos.py tests/unit/test_p4_ui_timeline_core.py tests/unit/test_p4_map_virtual_grid.py tests/unit/test_p4_map_thumbnail_markers.py tests/unit/test_p4_map_cluster_preview.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_p4_person_collection_ui.py tests/unit/test_smart_collection_frontend.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_p4_search_similar_asset_ui.py tests/integration/test_p4_search_time_browse.py --junitxml=test-results/photo-resource-review-fixes-r2.xml --basetemp=.pytest-tmp/photo-resource-review-fixes-r2`，114/114，exit 0；复用项目本地 uv cache。七个相关 Node 探针及修改 JS 的语法检查均 exit 0。仓库全量 `git diff --check` 因并行另一任务的 `docs/development-status.md` 行尾空白 exit 2；本次修改的代码范围 diff-check exit 0，保留并行内容未改。

原两项基线失败及用户手工浏览器、真实 Heap/DOM 稳态仍待验，不标整任务 PASS。用户指定 Terra High 独立审查，不将其称作 DS-H；DS-H 审查要求仍未满足。用户已授权两项改动一同提交推送。

## 最终受影响面验证与独立审查（2026-12-13）

用户明确接受 Terra High 作为本次最终独立审查，不再另要求 DS-H；不将 Terra 冒称 DS-H。独立审查覆盖窗口清理、时间轴状态及并发、受影响入口和证据。审查指出日期摘要暂停未取消；新增 AbortController，暂停、销毁及同类新请求替换时中止。后续复看发现旧范围摘要链与当前范围冲突，以及摘要进行时切换分组影响月份；改用摘要独立请求代次，补连续暂停/恢复、旧范围重叠、选中年份下分组切换探针。Terra High 最终复看未发现新增确定问题，独立运行 auto/local 两项 Node 探针 exit 0。

实际挂载函数配合真实 PhotoWindow 和合成 DOM/网络测试人物封面、人物搜索、普通合集的页面回收、reset 或 dispose；同时覆盖收藏、搜索与地图 hover。此证据不证明浏览器真实图片资源或堆内存。新增 `tests/unit/test_photo_resource_lifecycle.py` 将四项生命周期探针纳入 pytest JUnit；`uv run --no-sync ruff check tests/unit/test_photo_resource_lifecycle.py` exit 0。

最终代码身份的受影响命令：`uv run --no-sync pytest -q tests/unit/test_photo_resource_lifecycle.py tests/unit/test_photo_window.py tests/unit/test_p4_ui_photos.py tests/unit/test_p4_ui_timeline_core.py tests/unit/test_p4_map_virtual_grid.py tests/unit/test_p4_map_thumbnail_markers.py tests/unit/test_p4_map_cluster_preview.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_p4_person_collection_ui.py tests/unit/test_smart_collection_frontend.py tests/unit/test_p4_favorites_ux_b_ui.py tests/unit/test_p4_search_similar_asset_ui.py tests/integration/test_p4_search_time_browse.py --junitxml=test-results/photo-resource-lifecycle-final-r6.xml --basetemp=.pytest-tmp/photo-resource-lifecycle-final-r6`：118/118，exit 0。JS 语法与本任务已跟踪代码 diff-check exit 0；全仓 diff-check 受并行任务状态文档及 photo-info.js 行尾空白影响（最新实际 exit 1），不改动该内容。早前扩大组合两项基线失败保留，不称全仓 PASS。

真实浏览器切换、深位置、查看器、收藏/搜索各 30 页、隐藏网络请求及 JS Heap/DOM 稳态由用户手动验收，仍 PENDING；未访问真实图库、未提交或推送。
