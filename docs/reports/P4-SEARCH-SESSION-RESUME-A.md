# P4-SEARCH-SESSION-RESUME-A — 搜索现场恢复

状态：IMPLEMENTED / VALIDATION PENDING。历史返回无关快照回退已修复；用户反馈浏览器测试没问题（逐项覆盖未说明），独立 Sol / low 复核仍待完成。

## 实现

普通入口原先只按当前历史条目 token 查找快照，跨栏目后无法关联；搜索开始时还会删除当前快照。现以 sessionStorage 保存最近成功快照的 token、相似搜索参考资产和离页滚动位置，沿用原快照、历史条目、容量限制及会话/结果窗口验证。搜索成功且快照保存后才更新目标；失败或存储失败保留之前目标。历史条目、明确关键词/范围/相似入口优先；普通跨栏目恢复不打开查看器。共享顶部搜索框空提交进入普通入口，带词提交保持原有行为。新增“新建搜索”清除关联并取消待处理请求，不影响关键词历史；无新增后端/数据库操作。

滚动只在 pagehide 写小型关联，不在每次滚动时序列化；有效缓存复用现有轻量验证，不触发完整语义搜索。旧式纯筛选无窗口快照仍沿现有安全降级路径。上传二进制不持久化。真实图库、规模性能及设备未验证。

## 自动化与证据

- 使用项目 Python 3.12 环境运行 `pytest -q`，覆盖 `test_search_session_resume.py`、`test_p4_ui2_closeout_flow.py`、`test_p4_ui_search_entry.py`、`test_p4_search_similar_asset_ui.py`、`test_search_text_mode_ui.py`、`test_photo_window.py`、`test_p4_search_nl_ui.py`、`test_search_ux_simplify.py`、`test_api_frontend.py`、`test_search_history_unify_ui.py`、`test_search_place_nl_ui.py`、`test_search_person_album_link_ui.py`；288 passed，退出码 0，JUnit：`test-results/search-session-resume-final-2.xml`。之后仅扩展存储失败断言，单独增量 1 passed，退出码 0，JUnit：`test-results/search-session-resume-incremental.xml`。这是组合证据，不是全仓全量回归。
- 首轮 5 失败：旧测试要求提前删除快照、查看器返回受错误抑制、两个隔离桩缺新增变量、运行中换行符导致静态切片失败；修复后定向组合通过。新增边界测试首次变量重名，改名复跑通过；失败 XML 保留在 `test-results/`。
- `ruff check src tests tools`、`git diff --check` 和受影响 JS `node --check` 通过。无依赖、后端、迁移或无法界定的公共基础变动，未触发全量回归。

## 浏览器反馈与待验收

用户反馈“测试没问题”，并确认保留“新建搜索”按钮；未逐项说明所测路线、异常、网络请求或性能覆盖，因此不将这些具体项目单独标为已验证。独立 Sol / low 受影响面复核仍待完成，不能标 PASS。

## 实现会话自查（非独立复核）

当时结论：FAIL，以下问题已在后续修复并回归；该检查发生在实现会话，不冒称独立 Sol 复核。

1. `restoreOrStartSearch()` 在历史条目无 token 或最近 token 已缺失时仍调用默认键恢复；若默认键保存了其他结果，会恢复无关搜索。用真实函数和 sessionStorage 模拟复现两条路径，原有 probe 只断言调用 stub，没有检查实际默认键。
2. `boot()` 在绑定搜索操作后等待 capabilities/sources，完成后无条件启动恢复；等待期间用户提交的新搜索可先完成，再被旧快照覆盖。使用真实 UI 测试 harness 延迟 capabilities 复现：恢复前结果为 new，初始化完成后变为 old；复现脚本 `.tmp/search-resume-review-race.cjs`。
3. `restoreValidatedSearchSnapshot()` 排队的 requestAnimationFrame 没有检查请求代次；新搜索或清空之后仍可能执行旧位置滚动、保存或打开旧查看器。使用真实函数延迟回调复现旧 scroll 和 preview；当前 UI harness 同步执行动画帧，未覆盖此竞态。

报告的 288 项及增量 JUnit 数量经核对；这些问题不被通过数量排除。用户后来反馈浏览器测试没问题（逐项覆盖未说明）；独立复核仍待完成。

## 三项问题修复与回归

- 历史记录无快照、关联缺失或损坏时不回退到无关默认快照；仅带有效详情返回标识的旧式返回保留原有恢复。失效关联连同旧返回标识清理。
- 搜索历史初始化提前至表单可操作之前，异步初始化返回时检查请求代次，不覆盖已开始的新搜索。
- 恢复后的滚动、查看器和纯筛选回调检查请求代次；新搜索或清空后忽略旧动画帧。
- 首轮定向运行 3 失败，均为旧夹具依赖无关联默认快照；调整夹具以明确模拟详情返回，并保留对应验证。修复后组合 288 passed，JUnit `test-results/search-resume-repair-second.xml`；随后补充损坏/空关联处理，受影响 8 项增量通过，JUnit `test-results/search-resume-repair-final-3.xml`。为组合证据，不是全量回归。`ruff check src tests tools`、JS 语法及 diff-check 通过。
- 新增反例覆盖初始化期间新搜索、历史与失效关联不回退无关快照、延迟动画帧失效。用户后来反馈浏览器测试没问题（逐项覆盖未说明）；独立复核仍待完成，不标 PASS。

## 修复后自查（非独立复核）

当时结论 FAIL（后续已修复）：前进/后退的 `handleSearchHistoryPopState` 在历史条目有 `searchSnapshotSaveFailed` 而无 token 时仍调用 `restoreSearchSnapshot()`，后者读取默认键。该键存在其他有效快照时会显示无关搜索，而非提示重新搜索。基于真实搜索 UI harness 的反例 `.tmp/search-resume-popstate-review.cjs` 实际输出 `requested: requested shown: unrelated hits: 1`；现有探针仅验证启动入口，未覆盖此 popstate 分支。

已检查初始化期间先完成新搜索的代次保护与延迟动画帧代次保护，现有回归覆盖对应反例；原 JUnit 的 288 和 8 项通过数量核对一致，不能证明未覆盖路径正确。此自查与实现为同一会话，不计作独立复核。

## 历史返回修复

仅在历史条目带快照 token 时恢复；保存失败且无 token 时保留对应条件、清空结果并提示重新搜索，不读取默认键。保留有 token 的原有验证路径。真实 UI 测试先复现无关结果覆盖，JUnit `test-results/search-popstate-fix-red.xml` 1 failed；修复后搜索、历史、相似搜索、查看器及窗口组合 59 passed、0 skipped，JUnit `test-results/search-popstate-fix-green.xml`。`ruff check src tests tools`、`node --check src/photo_search/web/search.js` 和 `git diff --check` 通过。用户后来反馈浏览器测试没问题（逐项覆盖未说明）；独立复核待完成。

## 历史返回修复后自查（非独立复核）

复核历史条目无 token、保存失败、有 token 及恢复失效分支；本次修复未再发现该范围内的问题。先前真实 UI harness 反例复跑输出 `requested: requested shown: requested hits: 0`；搜索历史及恢复相关 16 项复跑通过，JUnit `test-results/search-popstate-self-review.xml`。原修复 JUnit 核对为 59 passed、0 skipped，原失败 XML 保留。该检查仍在实现会话，不是独立审查；用户后来反馈浏览器测试没问题（逐项覆盖未说明）；独立 Sol / low 复核仍待完成。

## 发布准备中的独立复核（2026-12-19）

独立只读检查 `0b4b879` 及当前启动、历史前后退、快照丢失/损坏和请求代次保护；无 token 的历史项不读取无关默认快照，过期动画帧与初始化结果被拒绝。核验既有 59、16、288、8 项 JUnit，均无失败或跳过；未重新运行测试或浏览器。本范围未发现阻断问题；使用当前模型，不称 Sol low 审查，用户浏览器反馈仍按原范围记录。
