# P4-AUTO-TAGS-DIRECTORY · 主题分类排序与收起

基线 61297f92。承接 [D1](P4-AUTO-TAGS-D1.md) 和 [主题目录设计 §4](../plans/P4-AUTO-TAGS.md)。沿用[现有网格与视觉规范](../plans/P4-UI-VISUAL-TOKENS.md)。仅调整系统分类，按照片数降序、同数沿用词库顺序。收起显示一行非空卡，展开显示全部。按浏览器和图库记住各组状态。查找时展示全部匹配，保留常用的置顶顺序和我的标签分页。

## 性能与验收

- 依[性能规范](../performance.md)及[模板](TASK-TEMPLATE.md)，检查首开、变宽变窄、切换分类、搜索和从详情返回。
- 复用已有计数与 CSS 网格。尺寸变化只调整可见卡，不请求目录、不重新统计、不启动识别。每库仅保存展开分类名。
- 按[测试规范](../testing.md)与 V3.1 §3.2/3.4 验证前端控制器、工作区隔离和资源契约。若漏项、跨库串状态、重复拉取或影响原导航则停修。无后端、迁移和全量回归触发项。仅更新隔离预览，浏览器由用户检查。

## 实施与验证

- 系统主题按已有照片计数降序显示，同数沿用目录顺序。收起时读取现有网格的列数，只创建一行非空卡片。调整窗口宽度时保留仍可见的卡片，按需增加或移除末尾卡片。点击「查看全部」可查看零照片的主题。
- 展开状态按图库保存在浏览器本地。搜索显示全部匹配，结束搜索后恢复原分类状态。浏览器禁用存储时仍可在当前页面操作展开与收起。
- Node 控制器、工作区隔离、前端资源、目录 API 共 121 项通过，0 失败，0 跳过。测试覆盖同数排序、空分类、窗口变宽和变窄、缩放无请求、跨库隔离、刷新记忆和搜索返回。JUnit 位于忽略目录 `test-results/themes-directory.xml`。
- 隔离服务原端口提供新版脚本，自动增量关闭且无识别任务。CLI 使用模拟网格列数验证控制器。用户查看浏览器隔离预览后反馈「差不多了」，未逐项说明覆盖的窗口宽度和交互。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
uv run --no-sync python -m pytest -q tests/unit/test_tag_albums_ui.py tests/unit/test_tag_recognition_ui.py tests/unit/test_workspace_isolation.py tests/unit/test_api_frontend.py tests/integration/test_auto_tags_browse.py --basetemp=.pytest-tmp/themes-directory --junitxml=test-results/themes-directory.xml
```
