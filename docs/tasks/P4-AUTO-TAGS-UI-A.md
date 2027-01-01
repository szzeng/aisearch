# P4-AUTO-TAGS-UI-A · 自动标签使用流程验收

2027-01-01，基线 d813fa7e。按 [D1](P4-AUTO-TAGS-D1.md)、[D2](P4-AUTO-TAGS-D2.md)、[E1](P4-AUTO-TAGS-E1.md)、[M1](P4-AUTO-TAGS-M1.md) 的界面约定，按用户最新要求限定 CLI。仅使用项目内新建合成库，禁止访问真实图库。保留正式规则为空，自动识别关闭。测试桩只在独立临时用例中使用。

- 检查主题查找、打开与返回、选择、详情增删标签、个人标签管理、主题内筛选搜索、识别进度与禁用提示。发现问题做最小修正并复验。桌面和窄窗视觉待验。不扩大到识别质量或发布验收。
- 性能风险为查看器返回丢位置、每卡重复取详情、识别关闭时轮询。沿用 D1/D2、E1、M1 的分页、按需加载与取消规则。
- 按[性能规范](../performance.md)和[测试规范](../testing.md)记录实测与边界，检查状态一致性和窄屏可用性。若有修复，按 V3.1 §3.2/3.4 跑相关 CLI 回归并留 JUnit。误启用、错误写入、越库或请求无界即停修，不推断大库性能。

## CLI 验收报告

- 用户改为 CLI 前，仅通过正常启动器进入项目内 96 张合成图的图库，随后关闭服务。未做页面交互或视觉验收。未接触真实图库，未开启该库的自动识别。
- 修正未发布规则的系统主题详情误称包含自动结果。读取已有 searchable 标志，保留仅人工、个人标签、模型不兼容、已发布范围的原有提示与操作，不新增请求。更新脚本缓存版本。新断言修复前复现 1 项失败（tag-ua-before.xml），修后通过。
- 最终定向 80 项通过，含 Node 控制器、查看器返回邻项和筛选保留、管理禁用、编辑与搜索失效、智能合集、人物地点与回忆相关用例。另以临时合成库用例串联认证、确认管理关闭、查询海边、新建个人标签、批量加入 3 张、移除 1 张、移除余下 2 张。目录计数、详情归属、时间轴成员及固定主题搜索结果一致，结束仍无任务，1 项通过。两次退出 0，无跳过。独立 Sol / low 静态复核无阻断。未改服务端或打包契约，未跑全仓、打包、实机性能或模型准确率。

在仓库根目录使用 Python 3.12.10，临时跨流程用例与 JUnit 仅本地留存。

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
$env:PYTHONPATH="$PWD\src;$PWD\tests;$PWD"
$tests=(Get-ChildItem tests/unit/test_*tag*_ui.py,tests/unit/test_memory_themes_ui.py,tests/integration/test_tag_*.py,tests/integration/test_album_tag_*.py,tests/integration/test_auto_tags_edit.py,tests/integration/test_auto_tags_browse.py).FullName
uv run --no-sync python -m pytest -q @tests --basetemp=.pytest-tmp/tag-ua-final --junitxml=test-results/tag-ua-final.xml
uv run --no-sync python -m pytest -q .tmp/test_tag_ua_flow.py --basetemp=.pytest-tmp/tag-ua-flow --junitxml=test-results/tag-ua-flow.xml
```
