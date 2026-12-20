# P4-RELEASE-085 发布报告

状态：**CONTRACT REVIEW PENDING / RELEASE BLOCKED**。完整回归基线 `c05228b`；随后主分支增加用户认可的地图修复 `cf021f2`。发布准备提交 `76b34f8` 已推送，之后主分支新增九个提交，契约修订已通过 `48f0708` 提交并推送；未创建或推送 0.8.5 标签、未发布 GitHub Release。最新代码完整回归已按用户要求中止，最终验证由用户自行执行。用户授权源码预发布，浏览器与最终 Windows 实包由用户负责；未访问真实图库或下载模型。

## 结果与阻断

当前配置的应用、Python 包及 API 版本为 0.8.5，Catalog Schema 51，API v1；版本、API、打包契约组合 **76 passed**。README 已重写为个人用户入口，模型切换和 OCR 重新识别说明保留在数据准备指南；CHANGELOG 标注待发布，真实日期留到发布时填写。`uv lock --check --offline --cache-dir .uv-cache`、Ruff、`git diff --check` 和 27 个受影响 JS/CJS 的 `node --check` 均通过。无依赖升级或 schema 修改。

**契约修订待审。** 用户于 2026-12-19 明确确认保留现行 5000 上限并修订契约。新增 [ADR-0021](../decisions/ADR-0021-search-authority-session-limit.md) 草案，保留 `99535a4^` 的 1000 原始 companion（原 SHA-256 不变），对照验证当前 companion 仅一处常量变化，并明确旧会话、普通内容搜索与当前独立 keyset 的不同边界；不改运行时代码或 schema。旧 `contract-r1.xml` 的两项失败保留；本次搜索、会话、人物、地点及两个冻结检查组合 `contract-r2.xml` **282 passed，exit 0**，覆盖 1000、4319、5000、5001、5005 项边界；个人纯条件 keyset、收藏和合集 `keyset-r1.xml` **27 passed，exit 0**；新增校验拒绝历史字节或非上限字段变化，和两项原冻结检查合计 `contract-r3.xml` **3 passed，exit 0**。具体命令见任务卡或原始 XML；不声称一次最终全量通过。独立只读工程审查覆盖历史冻结、旧会话和 keyset、分页失效、人物地点条件与权威复核，未发现阻断问题；审查核验已有 JUnit，未重新运行，实际使用当前模型，不是 DeepSeek 或 Sol。另一独立只读重点复核发现取消范围测试未运行模拟定时回调，无法证明自动搜索实际行为；已补充触发回调并检查自动更新次数、参数和取消后的范围，`scope-review.xml` 3 passed。2026-12-19 后续独立聚焦复核再次核对历史字节、权威统计和会话数的区别、截断和分页、内容候选权威复核，未发现范围内阻断问题；独立发布重点审查核对版本、打包脚本映射、数据安全测试及既有 JUnit，未发现已证实的数据安全缺陷，指出状态文档中的提交信息过时，现已更正。这些审查使用当前模型，并非 DS-H / Sol，且未逐行复审最近九个产品提交；指定模型审查门禁仍待完成。ADR 暂不标为正式冻结，源码发布保持阻断。

## 回归与安全证据

最新代码 `2ad6603` 的发布回归按用户要求在约 91% 时中止，未生成 JUnit 或完整结论；终端进度中出现 3 个失败标记，但未输出用例及错误详情，无法判断原因。原始未完成输出保存在 `test-results/release085/full-latest.log`。用户将在最终验收时自行运行验证。

2026-12-18 至 19，Python 3.12.10、项目 `.venv`、隔离数据运行 `python -m pytest -q tests/unit tests/integration --junitxml=test-results/release085/full.xml --basetemp=.pytest-tmp/release085-full --durations=20`：**4597 项，4443 passed、102 failed、52 skipped、0 errors，exit 1**。原始 XML 和日志保留在忽略的 `test-results/release085/`。跳过包括 23 项缺少 Face 权重、19 项缺少 OCR 权重、5 项缺少 P0-03 资源、2 项无符号链接权限、1 项未启用 CUDA、1 项缺少指定地名包、1 项收集级跳过；不是通过。未调整 ACL 或下载权重。

`cf021f2` 的地图加载、共享窗口、取消及恢复在该任务最终组合 `test-results/p4-map-sol-main-final3.xml` 为 **148 passed**，用户认可 Sol low 审查并反馈浏览器测试可以，逐项范围未说明；报告见[地图修复](P4-MAP-LIST-STALL-FIX-A.md)。本发布工作区随后调整的共享窗口测试包含在下述改动组合中。该补充提交不在最初完整回归里；组合覆盖仍需独立审查核对，不能说当前 HEAD 单次全量通过。

对首轮失败逐项分类：**98 项同名节点后续通过，2 项按现行规则更名并通过；2 项冻结契约失败已按用户确认的有限修订重测通过，修订待审**。主要调整旧 UI 断言、隔离测试的 DOM/依赖替身、Schema 及现行 OCR/视频语义；不通过 skip/xfail 掩盖。此前发布准备中修改的 Python 测试文件及相关 JS 夹具消费者组成的组合 `changed-r1.xml`：**648 项，636 passed、1 failed、11 skipped，exit 1**；另一项契约失败位于未修改文件。此为**基线加增量验证**，不能称为最终版本一次全量通过。

核心数据安全及发布契约组合（新库、Schema 46 升级、失败迁移回滚、备份恢复、旧授权保护、新授权关联隔离、搜索候选与发布脚本）：`pytest -q tests/unit/test_catalog_migrations.py tests/unit/test_p4_05_backup_restore.py tests/integration/test_release_050_data_safety.py tests/integration/test_p4_retention_associated_cleanup.py tests/integration/test_search_candidate_recheck.py tests/unit/test_release_windows.py tests/integration/test_api_access.py --junitxml=test-results/release085/core-r1.xml --basetemp=.pytest-tmp/release085-core-r1`，**149 passed、0 skipped，exit 0**。实际 API 加入时间降序、同时间并列及跨页测试 `tests/integration/test_api_time_order.py` **4 passed**。版本和打包组合 `version-r1.xml` **76 passed**。各组合有重叠，不应相加。

旧智能合集排除测试改为验证旧授权的阻断，新授权目标资产清理和其他资产隔离由关联清理测试覆盖；历史旧撤销数据、真实图库和历史引用单独保护仍有未验边界。搜索候选测试更新为包含已确认的 MP4 人物成员，保留独立期望与有界/集合查询断言。静态只读复核指出存储和人物 ALL 的断言覆盖不足，已补全并由复核者复看；其余测试、版本和文档作了有界只读审查。该复核**不是 DS-H，也未执行测试或浏览器**；共享查看器全部请求输入未因局部静态检查而被证明。

## 其他边界

2026-12-19 补充独立只读复核：搜索历史无快照时不恢复无关结果，启动及动画帧有代次保护；查看器地图慢响应、焦点重试和拖动保护在所检查范围未发现可确认的阻断缺陷。后续地图坐标任务已补部分旧报告列出的行为测试，真实百度 SDK 图层、视野边界及逆地址坐标解释仍未证实。复用已有 JUnit，不表示本次重新运行；审查使用当前模型，不冒称 Sol。详见[搜索恢复](P4-SEARCH-SESSION-RESUME-A.md)与[地图交互](P4-VIEWER-MAP-INTERACTION-A.md)。

用户此前已反馈整体浏览器使用情况，具体覆盖范围未逐项确认；沿用原任务报告的实际证据，不追认全页面 PASS。发布工作区未再修改可见产品交互，未自行使用浏览器；候选提交中的地图交互有上述用户反馈。用户反馈已测试可以用脚本生成 Windows 发布包；尚未提供本次产物对应的源码提交、版本和具体冒烟结果，因此不能据此确认最终 0.8.5 实包全部验收。真实图库、30 万容量、真实 GPU 和干净主机未验证；源码预发布与 Windows 验收分别记录。Issue #9 的后续现场显示旧积压不能视为当前实时结论，根因未确认；未访问用户图库。历史清理相关任务仍有其原报告所列的独立 DS-H 和真实历史数据证据缺口。
