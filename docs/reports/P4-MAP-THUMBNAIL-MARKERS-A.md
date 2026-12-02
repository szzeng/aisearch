# P4-MAP-THUMBNAIL-MARKERS-A 执行报告

状态：IMPLEMENTED / ACCEPTANCE PARTIAL（2026-12-02）。用户明确要求不等待其他任务。初始工作区干净，本地及远端 master 为 `656a5c503fa7a23b9463a3626192e44a19a4f9df`。

## 实现

地图照片和网格 feature 添加 `cover_asset_id`，复用原 SQL 的资产 ID 和网格合并的最小 ID；不增加查询，不改聚合、成员及分页协议。PointLayer 先用已有圆点或内存命中显示，用户后续取消 48 个封面上限；每次视野最多处理现有 1000 个 Feature 的封面，请求并发最多 4，成功图片按资产与成员版本缓存、最多 128 张，绘制后的图标保留在当前视野。旧视野排队任务失效，在途结果仅在当前视野和版本仍匹配时生效；失败保持原圆点。图片完成按 250ms 合并重绘，并复用已转换坐标。缓存命中须在提交 PointLayer 数据前确定候选。

## 验证

- 真百度 SDK 独立本地合成点探针：同一 FeatureCollection、不同图标 ID 的 Canvas 重提交，观察红色变绿色，探针无坐标转换。之后真实应用观察缩略图载入和数量角标。
- 隔离 catalog 副本保留 40 条合成 GPS 记录；其他照片记录仍在 catalog，但地图候选仅 40 项。浏览器正常一次性会话：观察聚合封面和 40 角标；点击聚合显示 40 个成员，打开一张预览并关闭返回；放大到多个聚合。首次发现放大后缓存命中显示圆点，修正候选初始化顺序后复验封面保留。通过照片信息深链定位并观察多个封面；600px 窄屏观察到地图和标记。后续扩展至 50 条合成 GPS，其中单张标记点击打开对应照片 #70 并返回；49 张聚合显示首批 48 张，点击加载更多后显示 49 张。未测缩小重新聚合、窄屏点击及长时间内存趋势。
- `uv --cache-dir .uv-cache run --no-sync pytest -q tests/unit/test_p4_map_thumbnail_markers.py tests/unit/test_baidu_map_engine.py tests/integration/test_p4_place_map_api.py tests/integration/test_baidu_map_grid_sizes.py tests/unit/test_p4_ui2_map_photo_hover.py --basetemp=.pytest-tmp/P4-MAP-THUMBNAIL-MARKERS-A-r3 --junitxml=test-results/P4-MAP-THUMBNAIL-MARKERS-A-r3.xml`：18 passed，退出 0。Fake Image/PointLayer 覆盖请求总量、并发、超 128 项后的淘汰、失败、旧响应、缓存命中与坐标转换次数；后端测试覆盖封面与成员、网格父级最小 ID。早先 r2 与首轮均 18/18；缓存命中问题来自真实浏览器观察，修复后增加回归。
- Ruff、Node 语法、Python compileall、`git diff --check` 通过。局部 API 字段与地图 UI，未变更依赖、schema 或聚合协议，不触发全仓测试；未测 30 万或性能延迟保证。

独立 Sol High 复核已完成；上述浏览器验收仍未完整，不能标 PASS。未访问真实图库；测试 AK 已从两个隔离数据根清除，临时探针已移除；未提交、推送或发布。

## 2026-12-02 独立复核及用户调整

独立 GPT-6.2 Sol High 全受影响面复核发现暂时失败持久缓存与 SDK 首次提交失败仍允许旧点点击两项 P2，已修复；失败仅当前视野不重试，后续视野可恢复；提交成功后才开放点击。

用户要求不再限制 48 个封面，并让缩略图覆盖地图文字。现按最多 1000 Feature 调度、并发 4、图片缓存 128、当前视野 Canvas 按标记数有界，并按 250ms 合并重绘；百度 PointLayer `renderStage: poi` 层级高于地图 POI、低于 SDK Marker。50 合成 GPS 的真实浏览器中，原先覆盖缩略图的地名不再覆盖，单照片标记可点击。1000 个冷缓存封面可能触发大量按需生成；真实大数量网络/解码开销和长期内存趋势未测，不能由 150 项模拟推断。

独立复核进一步发现 Canvas 绘制抛错会中断队列及无节制逐帧重绘的 P2；已加圆点降级、finally 继续队列和 250ms 合并，并经复看关闭。新增缓存命中在 SDK 延迟绘制前被新图片淘汰的 P2，已预绘缓存命中图标并复看关闭。独立复核最终无其他可操作问题。最新定向 JUnit `test-results/P4-MAP-THUMBNAIL-MARKERS-A-review-r5.xml` 18/18，覆盖 150 个模拟图片、淘汰后保留图标及前四次绘制失败继续调度；窄屏点击和缩小重聚合仍 PENDING。

最终代码的真实 SDK 页面复验：两张封面可见，49 张聚合可点击，地名未覆盖缩略图。独立虚拟时钟探针模拟 1000 图、每 20ms 一图完成：并发最多 4、转换一次、共 78 次 setData（含初次），相邻异步提交间隔至少 250ms，1000 个各自 Canvas 可用；这是 stub 工作量证据，不是实际 SDK 性能或内存测量。AK 再次从隔离配置清除。

## 用户反馈：加载占位及可见范围

取消加载中的圆点：仅向 PointLayer 提交已经加载、失败或没有封面的点；加载失败仍保留原圆点，迟到点击按视野 generation 拒绝。独立 Sol High 指出透明占位可拾取及失败图标淘汰后消失，改为提交已完成子集后复看无剩余可操作问题。最终真实百度 SDK 观察聚合封面及点击 49 张成员。`test-results/P4-MAP-THUMBNAIL-MARKERS-A-no-placeholder-r5.xml` 18/18、退出 0；早先 `no-placeholder.xml` 和 `no-placeholder-r4.xml` 各 1 个 Node fixture 断言失败，分别修正选中状态复位和首次提交为空的错误假设后复跑通过。

列表范围：`candidateBounds` 在地图边界外扩 0.1°，已知会包含屏幕外候选；既有北京实测视野边界与图库 GPS 坐标系不同。删除外扩会造成边缘误选或漏选，且正确的逐照片裁剪必须与聚合、总数、排序、分页和坐标转换一致；本卡禁止改坐标及成员协议，因此此项未修复。参见 [百度地图报告](P4-PLACE-MAP-BAIDU-A.md)。未访问真实图库；测试 AK 清除。

## 聚合照片预览翻页

在聚合列表打开照片后复用公共查看器上一张/下一张及方向键；显示当前位置，只在尾部有游标时加载下一批 48 项。请求复用同聚合/游标在途工作，并校验视野、成员版本与数量；关闭或切换聚合后的迟到结果不改变查看器。临时错误允许重试，游标 422 提示重新选择并停止翻页。

独立 Sol High 复核发现 422 失效误提示重试和列表/查看器并发续页竞态，修复并复看通过；无剩余已确认问题。`uv --cache-dir .uv-cache run --no-sync pytest -q tests/unit/test_p4_map_cluster_preview.py tests/unit/test_baidu_cell_paging.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_photo_view_info_ui.py tests/unit/test_p4_map_virtual_grid.py --basetemp=.pytest-tmp/P4-MAP-CLUSTER-PREVIEW-r4 --junitxml=test-results/P4-MAP-CLUSTER-PREVIEW-r4.xml` 15/15；Node 语法、Ruff、diff-check 通过。r2 一例静态断言因更新 map.js 缓存版本失败，已更新对应资源期望并在 r3/r4 复跑通过。

复核修复前的隔离真实浏览器：49 张聚合前后翻页、48→49 跨页、反向返回及 600px 窄屏下一张可用；修复后的浏览器续页由用户自行验证，记录 PENDING。未访问真实图库；无全仓、规模或正式发行结论。测试 AK 已从隔离配置清除。

## 附近候选范围预览翻页

附近候选列表支持查看器上一张/下一张和方向键，按默认或拍摄时间顺序浏览；跨页按现有游标按需请求，并与列表加载共用同一在途请求。结果按视野、排序、版本和列表快照失效；刷新时清游标并暂停续页。恢复旧列表前校验排序一致，避免旧顺序混入新列表；失效游标提示重新选择，临时错误允许重试。候选列表仍不是精确可见范围。

`uv --cache-dir .uv-cache run --no-sync pytest -q tests/unit/test_p4_map_cluster_preview.py tests/unit/test_baidu_cell_paging.py tests/unit/test_p4_ui2_map_photo_hover.py tests/unit/test_photo_view_info_ui.py tests/unit/test_p4_map_virtual_grid.py tests/integration/test_p4_place_map_api.py tests/integration/test_baidu_map_grid_sizes.py --basetemp=.pytest-tmp/P4-MAP-NEARBY-PREVIEW-r7 --junitxml=test-results/P4-MAP-NEARBY-PREVIEW-r7.xml`：25/25，退出 0；Node 语法、Ruff 和 diff-check 通过。r5 有两项失败：旧顺序游标仍被额外验证、静态断言未适应排序校验；修复并在 r6/r7 复跑通过。

独立 Sol High 复核发现旧排序续页和旧快照恢复混入新排序问题，修复并对主要修复复看；审查代理因工作区额度限制中断，最终清理后的完整复核结论 PENDING。用户要求自行验证界面，最终浏览器验收 PENDING。未访问真实图库、未作规模性能保证。

## 减少缩略图重叠

用户反馈缩略图重叠较多。仅百度强制世界网格的级别由 zoom+2 调整为 zoom+1，每轴格宽加倍，使一部分相近标记提前聚合；默认照片及旧网格接口不变，成员查询仍以实际返回的 cell_id/grid_zoom、bbox 和版本确定。无新 SQL 或坐标转换。网格边界两侧仍可能重叠，最高级受原有 20 级上限约束，不能保证按屏幕像素碰撞聚合；真实视觉效果待用户自验。

`uv --cache-dir .uv-cache run --no-sync pytest -q tests/integration/test_baidu_map_grid_sizes.py tests/integration/test_p4_place_map_api.py tests/unit/test_baidu_cell_paging.py tests/unit/test_p4_map_cluster_preview.py tests/unit/test_baidu_map_engine.py tests/unit/test_p4_map_thumbnail_markers.py --basetemp=.pytest-tmp/P4-MAP-THUMBNAIL-OVERLAP --junitxml=test-results/P4-MAP-THUMBNAIL-OVERLAP.xml`：17/17，退出 0。新合成测试验证一组邻近点在 zoom 10 合并、zoom 11 拆分，成员两页完整且默认照片模式不变；Ruff、编译及 diff-check 通过。独立 Sol High 复核无可操作问题，合成内存 SQLite 对 zoom 0–22 和世界边界校验父格、数量和最小封面；不代表真实 SDK 或图库效果。未访问真实图库。

此前附近列表预览的 Sol High 审查代理因额度中断，后续恢复并完成最终复看：排序切换、旧快照及游标验证无剩余可操作问题，r7 25/25；真实界面仍由用户自行验收。

## 2026-12-03 重叠仍未聚合的边界排查

用户反馈降一级后仍有相互覆盖的照片没有聚合。现有世界网格按固定边界分别输出 feature；在 zoom=10、grid_zoom=11 的合成反例中，纬度位于同一边界两侧仅相差 0.00002° 的点分别归入 y=1274 和 y=1275。继续整体放大网格无法消除边界问题，不称为屏幕碰撞聚合。

真正按屏幕重叠聚合跨格结果，需要可靠的地图屏幕投影，并让一个可点击聚合代表多个原网格；原成员 API 仅支持一个 cell_id，需同时设计成员总数、稳定顺序和游标失效，且覆盖多网格跨页及缓存/视野竞态。原任务卡明确禁止改成员协议并要求越界停止；本轮没有修改产品代码。此前 zoom+1 候选仍在工作区；用户反馈实际页面仍有重叠，屏幕碰撞聚合尚未实现。未访问真实图库。
