# 多图库工作空间

状态：IMPLEMENTED / VALIDATION PENDING。用户要求以个人使用为准，保留必要保护，浏览器验收由用户进行。

## 功能

启动后先选择图库；现有默认图库首次登记原来的数据根目录。新图库使用单独目录，创建空数据库，不复制或扫描原图。运行时只激活一套图库；更换前须正常退出应用并等待后台工作结束。可以从列表移除或重新登记已有图库，移除不删除图库文件或原图。共享模型留在原数据根，图库数据库、缓存、向量和任务状态使用各自目录。

已登记数据库缺失时拒绝创建新库；注册表异常保留数据并提供 `photo-search workspaces recover --data-root <控制目录>` 恢复入口。活动图库使用数据根租约，普通应用启动和同一图库的 catalog CLI 避免同时进入。保留原有任务恢复和延迟释放锁的机制。

## 验证

- `python -m pytest tests/unit/test_workspaces.py tests/unit/test_workspace_startup.py tests/unit/test_workspace_isolation.py tests/unit/test_workspace_catalog_open.py tests/unit/test_workspace_maintenance.py tests/unit/test_workspace_shared_models.py tests/unit/test_media_cache.py tests/integration/test_workspace_launcher.py tests/integration/test_api_server.py tests/integration/test_catalog_scan.py tests/unit/test_catalog_migrations.py tests/unit/test_p4_storage_ui.py tests/integration/test_p4_storage_gc.py tests/integration/test_p4_storage_ui.py -q --junitxml=test-results/mws-personal-final.xml`：158 项中 157 通过、1 失败。失败 `test_p4_storage_ui.py::test_batch_result_dom_renders_actual_per_item_cleanup_metrics` 的 Node 测试桩缺少 `window`，在独立 HEAD 基线同样失败，见 `test-results/mws-baseline-17.xml`。
- 独立复核后修复离线模型切换或维护异常阻断进入图库的问题，并恢复模型切换结果状态。修复后针对启动、选库、锁、维护与退出的组合 `test-results/mws-personal-review-fix.xml`：59 项通过；包含真实进程注入模型切换异常的回归。与前述证据有重叠，不相加称为全量结果。
- 之前实际全量 `test-results/mws-final-full.xml`：5,159 项中 5,090 通过、18 失败、51 跳过，运行期间源码及 HEAD 发生变化，不能称为最终版本全量通过。18 项中 15 项在隔离 HEAD 同样失败，两项退出测试单独重跑通过，一项由本次 `photo-info.js` 引入的问题修复后通过。原始 JUnit 保存在 `test-results/`。
- 静态检查：Ruff、`node --check src/photo_search/web/photo-info.js` 和 `git diff --check` 通过。真实进程合成夹具覆盖旧图库启动、第二实例拒绝、两库重启与旧页面请求拒绝；不是用户真实图库或浏览器验收。
- 为个人项目简化：不再遍历向量目录，也不对每次缩略图读取递归检查文件路径；没有新增此方面的延迟开销。更深层目录被用户或外部程序手动替换为跨图库链接不在本次保证范围内。

## 待确认

独立复核：GPT-6.2-Sol / low 对个人桌面主路径只读复核，发现离线任务失败兼容问题；修复及复看后未发现其他桌面阻断。用户反馈简单测试可以，但未说明布局、创建、切换、返回和退出的具体覆盖；真实图库完整性、真实 Windows 冻结包和大图库性能尚未验收。图库目录发生移动或替换时需要重新登记；不能在一个应用进程中切换。低级独立 CLI 在不同控制目录并行运行的全局互斥尚未统一，且不会检查其他图库的来源重叠；正常使用桌面入口，勿对不同图库同时手动运行建库命令。

选择页视觉调整：复用相册现有样式、控件及明暗主题，保留各入口和操作流程；独立 GPT-6.2-Sol / low 复核发现的悬停对比度和主题回退已修复并复看。启动页资源和原有选库流程最终 8 项通过（`python -m pytest tests/unit/test_workspace_startup.py tests/integration/test_workspace_launcher.py -q --junitxml=test-results/mws-chooser-style-final.xml`），脚本语法和静态检查通过。用户反馈简单浏览器测试可以，窄屏与主题等具体覆盖未说明。
