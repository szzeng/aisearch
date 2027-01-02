# P4-AUTO-TAGS-G3 · 按图库选择自动识别主题

基线 197b171f。承接 [G1/G2](P4-AUTO-TAGS-G1-G2.md)、[M1](P4-AUTO-TAGS-M1.md)、[试用范围](../plans/P4-AUTO-TAGS-FIRST-BATCH.md) 和 [UI 规范](../plans/P4-UI-VISUAL-TOKENS.md)。用户指定 Terra / high 编码，CLI 隔离验证，主代理亲自复核。禁止访问真实图库、模型和原图。保持自动识别默认关闭。

- 主题页原管理区按分类显示 56 项试用选择（含美女），另 10 项仅展示。未设置沿用 G2 范围，可全选或清空。允许先配置，保存本身不启动识别，不放宽试用、空间和时间条件。
- 复用 GET/POST /tags/recognition、写入锁和库内 metadata。保存实际变更时关闭日常增量，停选项隐藏机器结果，保留数据及人工决定。重新勾选需显式整理后才重新发布。未完成的整理须先完成或取消。按库校验、版本冲突、重放保护和失败回滚。

## 性能与验证

- 按[性能规范](../performance.md)和[模板](TASK-TEMPLATE.md)，沿用管理区按需读取和轮询上限，普通浏览不新增请求。避免轮询覆盖未保存选择。
- 管理读写仅限规则和配置，不逐图访问、不加载模型。首次与日常只计算选中项，继续使用既有合批、前台优先和发布保护。
- 依[测试规范](../testing.md)与 V3.1 §3.2/3.4 做受影响 API、状态、首次及增量、结果可见性、前端交互和打包契约定向验证，留 JUnit。无迁移、依赖或全仓触发项。出现误启动、越库、人工状态丢失、失效结果可见或无界读取即停修。CLI 不替代浏览器视觉验收。

## 2027-01-02 · 实施与复核

**已实施，CLI 验证完成，浏览器视觉验收待办。** 两位 Terra / high 分别实施识别服务和前端，主代理负责 HTTP 契约、打包检查、串联验证及最终复核。未改 Schema、模型、分数线或默认开关。未连接用户图库。

- 「主题 → 查看覆盖与管理自动识别 → 选择自动识别主题」支持分组勾选、全选、清空、还原草稿与保存。管理区才读取选项，运行时复用只读列表。原有任务动作与试用授权条件不变。
- GET 增加 selection，POST 以 select 和 selected_keys 保存。只接受固定试用清单，拒绝客户端参数越权、未完成任务中改动、错库、过期版本和同请求号不同内容。切换范围、撤销增量租约、停用相关试用发布和请求记录同事务提交。重复请求不会覆盖新选择或启动后台。
- 复核修正了草稿未保存仍可能按旧范围启动或重试的问题，并补齐已发布项停选后的搜索失效通知。检查了管理读取、首次和日常任务、旧结果及人工标注、搜索和智能合集依赖。合成库中两项停选一项再选回，补充整理只计算一项。仅选「美女」经真实 HTTP、前台写入器及工作线程，只编码一个合成文本请求。清空后后台退出。SQLite 读取记录确认选择操作不查照片、向量产物、人脸或逐图标签表。
- 初次服务测试因夹具写死发布前成员版本失败 1 项，改用发布后实际版本并复测通过，原记录见忽略目录 test-results/g3core.xml。后续 g3-affected.xml 486 项、g3-final.xml 162 项，两次退出 0，按 JUnit 类名及用例名去重 **490 项通过，0 失败、0 跳过**。含 API、写入和工作线程、隔离与回滚、标签消费链、Node 控制器、资源和发布契约。Ruff、Node 语法及 diff 检查通过。未做全仓、实际打包、真实识别精度和耗时验证。

### 核心复跑命令

```powershell
$env:UV_CACHE_DIR="$PWD\.uv-cache"
$env:TEMP="$PWD\.tmp"
$env:TMP=$env:TEMP
uv run --no-sync python -m pytest -q tests/integration/test_tag_selection.py tests/integration/test_tag_recognition_api.py tests/integration/test_tag_recognition_control.py tests/integration/test_tag_recognition_worker.py tests/integration/test_tag_personal_trial.py tests/unit/test_tag_recognition_ui.py tests/unit/test_tag_albums_ui.py --basetemp=.pytest-tmp/g3-focus --junitxml=test-results/g3-focus.xml
```
