# P4-UI-FLAT-ICON-THEME-A 实施报告

日期：2026-12-18。状态：**IMPLEMENTED / VALIDATION PENDING**。CLI 定向验证及 Sol 有界独立展示层复核已完成；用户浏览器验收仍待完成，不能据此标 PASS。

## 目的与范围

沿用已确认的 A 方案，对原有图形作原位平替，保留桌面布局、导航位置、控件尺寸、业务含义和现有交互；全相册增加浅色、暗色与跟随系统外观。未改数据库、API、图库数据、地图瓦片、第三方地图控件或媒体内容，也未执行 30 万张专项测试。

## 实施

- 从 `docs/mockups/aisearch-flat-a/` 复制 sprite、图标、Logo、favicon 与 app icon SVG 至 `src/photo_search/web/assets/`，统一以同源 sprite `<use>` 使用图标。五页侧栏八入口与 favicon、品牌符号、图库维护分组、指南展开符已替换。
- 查看器/搜索预览已有找相似、收藏、加入合集、关闭、前后导航、缩放、播放/媒体角标；搜索历史时钟/删除；地图设置/定位；人物返回与确认图标均已切换为 A 方案资源。动态收藏仍按权威状态展示空心/实心心形，保留 aria 状态、键盘与操作标签。仅改提示文案中的旧星形符号为“收藏”。
- 五个 HTML 页面在首个样式表前同步加载 `theme.js`。`photosearch-appearance` 只存 system/light/dark；system 模式按系统实时解析，显式模式不会被系统变化覆盖。管理页面现有内容中加入紧凑原生“外观”选择，没有新增导航或业务请求。存储不可用/非法值回退 system；系统变化同步更新根主题属性、CSS 和本地 favicon，不调用业务接口或重建媒体列表。
- 主题色在 `styles.css` 集中定义为浅色根值和暗色根选择器；页面专属样式优先使用 `--fg`、`--panel`、`--bg`、`--line`、`--accent`、`--tint`、`--danger`、`--favorite`、`--warn-*`、`--error-*`。主要文本/背景对比度抽算：浅色主文字 11.31:1、次文字 4.92:1（选中色 4.63:1）、强调色 5.24:1；暗色主文字 13.37:1、次文字在背景/面板 7.36/6.20:1、强调色 7.28:1。人物目录原选中蓝底/蓝边改为语义 tint/accent；查看器收藏原金色改为 favorite 色，避免跨主题冲突。
- 未接入 Windows ICO 或修改打包设置：当前 A 方案仓库仅有 SVG 权威源，卡面 Windows 图标集成是可选项。本任务未作 Windows 实包验证。

## CLI 验证

最终定向命令使用项目 Python 环境、项目本地 pytest 临时目录和 JUnit：

```powershell
$env:PYTHONUTF8 = "1"
& .\.venv\Scripts\python.exe -m pytest -q `
  tests/unit/test_api_frontend.py::test_packaged_assets_are_readable `
  tests/unit/test_p4_ui_shell.py `
  tests/unit/test_p4_favorites_ux_b_ui.py `
  tests/unit/test_photo_view_info_ui.py `
  tests/unit/test_search_history_unify_ui.py `
  tests/unit/test_p4_map_cluster_preview.py `
  tests/unit/test_p4_ui_people_d.py `
  tests/unit/test_p4_ui_photos.py `
  tests/unit/test_p4_ui_flat_icon_theme.py `
  tests/unit/test_person_inbox_confirm_ui.py `
  tests/unit/test_person_rematch_ui.py `
  --junitxml=test-results/p4-ui-flat-icon-theme-a-final.xml `
  --basetemp=.pytest-tmp/P4-UI-FLAT-ICON-THEME-A-final
```

结果：**50 passed，0 failed/skipped，exit 0**。JUnit：`test-results/p4-ui-flat-icon-theme-a-final.xml`。`node --check` 覆盖改动 JS；`git diff --check` 通过。新增主题测试验证 system/light/dark、显式模式与系统变化、非法值/存储异常回退、实时 favicon 更新、五页入口、sprite 引用闭合/ID 唯一性、主题代码不发请求、资源读取及 SVG XML 合法性；追加的动态 UI 探针覆盖人物成功确认图标、查看器打开/切换合集图标及搜索历史 SVG 严格模式。

### 扩大探索的静态回归

另跑完整 `tests/unit/test_api_frontend.py` 时有 **16 项失败**。失败来自该模块更宽的静态断言；不属于本任务定向验收集合，未计入 50 项通过数。未为通过旧断言回加过时文案或改动无关搜索/数据契约。扩大探索 JUnit 为 `test-results/P4-UI-FLAT-ICON-THEME-A/final-20261218-131453-082.xml`；本报告不把该扩大套件称为通过。

## 独立展示层复核

Sol 按 V3.1 §2.4 完成有界只读复核，最终 **PASS**。复核修复了人物页返回/确认 SVG 辅助函数缺失、搜索历史 SVG 只读 `className` 赋值、查看器加入合集按钮在就绪/切换态丢失图标、指南箭头无法继承主题、管理页语义状态确认勾缺失、窄屏导航图标尺寸覆盖，以及语义 `<dd>` 被替换和指南边框使用浅色回退值。对应回归已加入/更新并包含在最终 50 项 JUnit 中。复核确认五个产品页的受影响 CSS 缓存版本已更新；独立滚动测试夹具 `timeline-test.html` 不属于产品页面，无需扩展缓存修改。

## 待验收

用户按仓库确认流程自行进行浏览器验收：

1. 1440×900 与 1024×768，抽查窄视口；浅/暗主题下检查相册时间轴/随机、回忆、收藏、合集、人物及整理、地点及整理、地图、搜索与图库管理，并检查照片/视频查看器和弹窗。
2. 核对卡片、面板、边线、输入/下拉、按钮、菜单、提示、警告/错误/空状态及 hover/focus/disabled/loading 对比；查看 SVG 清晰度、裁切、对齐、溢出与首绘闪烁。
3. 在管理页测跟随系统、手动浅/暗即时生效，刷新、跨页和重开浏览器保存；系统切换只影响跟随模式；验证旧/非法存储或不可用存储回退。核对切换没有触发图库查询、重建列表、CSP/404 或第三方请求。
4. 检查收藏切换、查看器前后/缩放/关闭返回、找相似、加入合集、历史删除、地图设置/定位与键盘/禁用状态。受工具、数据夹具限制的项目记 PENDING。

用户自行完成浏览器验收后，将实际路线、交互/视觉观察及限制追加本报告。当前不保存或声称存在浏览器截图。
