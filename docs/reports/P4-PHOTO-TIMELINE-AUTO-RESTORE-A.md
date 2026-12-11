# P4-PHOTO-TIMELINE-AUTO-RESTORE-A

状态：IMPLEMENTED / VALIDATION PENDING；基线 `f65d448`。用户后续授权提交并推送。

公共时间轴默认监听 window，指定 scrollRoot 时监听该容器；滚动位置差判方向，RAF 合并检查。遍历有界占位明细并按实际视口边缘、累计高度选最近页；匿名段不自动请求。每次局部恢复一页，复用身份和 revision 校验、spacer 拆分、页回收；续页仍可并发，查看器返回优先。请求完成时重新核对视口，失败页暂停自动重试，其他页面仍可恢复并提供局部重试。8 活动页、10 明细页、64 描述页保持不变。

页面底部间距改为计入高度的 padding，spacer 使用 border-box 且无额外间距；转移标题时扣除接收页增加的高度。恢复记录可见照片位置，在下一帧按实际差值补偿，用户或浏览器已滚动时不叠加；无锚点且目标页在上方时按高度差补偿。窗口尺寸变化触发重新检查。未改变 API 或数据库。

验证：`UV_CACHE_DIR=.uv-cache uv run pytest -q tests/unit/test_p4_ui_photos.py tests/unit/test_photo_view_info_ui.py tests/unit/test_person_preview_navigation_ui.py --basetemp=.pytest-tmp/p4-auto-restore-final --junitxml=test-results/p4-auto-restore-final.xml`：39 passed，exit 0。新增 Node 探针覆盖 30 页后向上选中合并段中间页、失败停止、手动重试及指定滚动容器监听；原有局部恢复探针覆盖续页并发、合并和 scope/revision 变化。`node --check src/photo_search/web/photo-timeline.js`、`git diff --check` 通过。没有全仓、GPU、模型及打包测试。

待验：用户真实浏览器至少一次双向滚动、回到查看器、各入口、窗口缩放与 16px 位置精度；向下再次恢复、滚动期间反向、自动恢复与续页并发的完整真实流程尚未证实。用户接受 Terra High 作为独立工程审查；不声称性能或验收 PASS。未访问真实图库。

## 独立 Terra High 复核

独立复核完整受影响面发现三项问题：停止滚动后页面可能反复恢复和回收；单页失败阻塞其他页面；查看器返回等待期间切换 scope 后旧请求可能重置新范围。已分别按滚动批次限制恢复、隔离失败页，并在等待后核验 generation 与返回序号。新增反例覆盖 30 帧内最多 8 个不同页面、失败隔离和切换 scope。Terra High 复看认为原反例已关闭，无新增确定阻断；独立 Node 探针及语法检查通过。修复后同一受影响 JUnit 39/39（`test-results/p4-auto-review.xml`）、Node 语法与 diff-check 通过。用户接受该 Terra High 复核作为本次独立审查；浏览器验收仍待完成。
