# P4-RELEASE-085 发布报告

状态：**RELEASE BLOCKED**。完整回归基线 `c05228b`；随后主分支增加用户认可的地图修复 `cf021f2`，当前 HEAD 与本地 `origin/master` 一致。工作区未提交；未创建或推送 0.8.5 标签、未发布 GitHub Release。用户授权源码预发布，浏览器与最终 Windows 实包由用户负责；未访问真实图库或下载模型。

## 结果与阻断

当前配置的应用、Python 包及 API 版本为 0.8.5，Catalog Schema 51，API v1；版本、API、打包契约组合 **76 passed**。README 已重写为个人用户入口，模型切换和 OCR 重新识别说明保留在数据准备指南；CHANGELOG 标注待发布，真实日期留到发布时填写。`uv lock --check --offline --cache-dir .uv-cache`、Ruff、`git diff --check` 和 27 个受影响 JS/CJS 的 `node --check` 均通过。无依赖升级或 schema 修改。

**发布阻断：搜索候选上限的冻结契约不一致。** `99535a4` 已将生产旧纯筛选会话及 companion 的 `MaxAuthorityPageAssets` 从 1000 改为 5000；该任务报告记录 4319/5005 合成分页边界。但 [ADR-0009 §7](../decisions/ADR-0009-person-place-combined-search-contract.md) 仍写 1000，ADR-0011 和 ADR-0013 将 P3 companion 标为历史冻结。两项 SHA-256 测试仍期望旧冻结内容；单独复跑 `contract-r1.xml` **0 passed、2 failed，exit 1**。不能只更改预期哈希或擅自决定历史协议。建议先由独立 DS-H 做完整受影响面工程复核，评估保留现行 5000 行为并以可追溯方式修订/继承契约的方案；审查结论需要依 V3.1 评估 Sol 聚焦终审。若选择恢复 1000，将改变现行分页行为，需要单独评估用户影响及相应测试。裁决后按完整受影响面修改、复测，再考虑发布。

## 回归与安全证据

2026-12-18 至 19，Python 3.12.10、项目 `.venv`、隔离数据运行 `python -m pytest -q tests/unit tests/integration --junitxml=test-results/release085/full.xml --basetemp=.pytest-tmp/release085-full --durations=20`：**4597 项，4443 passed、102 failed、52 skipped、0 errors，exit 1**。原始 XML 和日志保留在忽略的 `test-results/release085/`。跳过包括 23 项缺少 Face 权重、19 项缺少 OCR 权重、5 项缺少 P0-03 资源、2 项无符号链接权限、1 项未启用 CUDA、1 项缺少指定地名包、1 项收集级跳过；不是通过。未调整 ACL 或下载权重。

`cf021f2` 的地图加载、共享窗口、取消及恢复在该任务最终组合 `test-results/p4-map-sol-main-final3.xml` 为 **148 passed**，用户认可 Sol low 审查并反馈浏览器测试可以，逐项范围未说明；报告见[地图修复](P4-MAP-LIST-STALL-FIX-A.md)。本发布工作区随后调整的共享窗口测试包含在下述改动组合中。该补充提交不在最初完整回归里；组合覆盖仍需独立审查核对，不能说当前 HEAD 单次全量通过。

对首轮失败逐项分类：**98 项同名节点后续通过，2 项按现行规则更名并通过，2 项冻结契约仍失败**。主要调整旧 UI 断言、隔离测试的 DOM/依赖替身、Schema 及现行 OCR/视频语义；不通过 skip/xfail 掩盖。当前所有修改的 Python 测试文件及相关 JS 夹具消费者组成的组合 `changed-r1.xml`：**648 项，636 passed、1 failed、11 skipped，exit 1**；另一项契约失败位于未修改文件。此为**基线加增量验证**，不能称为最终版本一次全量通过。

核心数据安全及发布契约组合（新库、Schema 46 升级、失败迁移回滚、备份恢复、旧授权保护、新授权关联隔离、搜索候选与发布脚本）：`pytest -q tests/unit/test_catalog_migrations.py tests/unit/test_p4_05_backup_restore.py tests/integration/test_release_050_data_safety.py tests/integration/test_p4_retention_associated_cleanup.py tests/integration/test_search_candidate_recheck.py tests/unit/test_release_windows.py tests/integration/test_api_access.py --junitxml=test-results/release085/core-r1.xml --basetemp=.pytest-tmp/release085-core-r1`，**149 passed、0 skipped，exit 0**。实际 API 加入时间降序、同时间并列及跨页测试 `tests/integration/test_api_time_order.py` **4 passed**。版本和打包组合 `version-r1.xml` **76 passed**。各组合有重叠，不应相加。

旧智能合集排除测试改为验证旧授权的阻断，新授权目标资产清理和其他资产隔离由关联清理测试覆盖；历史旧撤销数据、真实图库和历史引用单独保护仍有未验边界。搜索候选测试更新为包含已确认的 MP4 人物成员，保留独立期望与有界/集合查询断言。静态只读复核指出存储和人物 ALL 的断言覆盖不足，已补全并由复核者复看；其余测试、版本和文档作了有界只读审查。该复核**不是 DS-H，也未执行测试或浏览器**；共享查看器全部请求输入未因局部静态检查而被证明。

## 其他边界

用户此前已反馈整体浏览器使用情况，具体覆盖范围未逐项确认；沿用原任务报告的实际证据，不追认全页面 PASS。发布工作区未再修改可见产品交互，未自行使用浏览器；候选提交中的地图交互有上述用户反馈。Windows 0.8.5 实包、真实图库、30 万容量、真实 GPU 和干净主机未验证；源码预发布与 Windows 验收分别记录。Issue #9 的后续现场显示旧积压不能视为当前实时结论，根因未确认；未访问用户图库。历史清理相关任务仍有其原报告所列的独立 DS-H 和真实历史数据证据缺口。
