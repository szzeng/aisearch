# Repository guidance

- Prefer CLI for tasks it can reliably complete to reduce token use; retain required browser-based UI acceptance.

- For an implementation task, first read `docs/development-status.md` and the current task card named there.
- Read only the sections of `个人图片搜索系统_V3.0_开发主架构.md` and `个人图片搜索系统_V3.1_Codex_DeepSeek_开发执行策略.md` listed by that task card, plus the directly related implementation, interfaces, and tests.
- Read both current architecture/strategy documents in full only for initial architecture alignment, a missing or repository-inconsistent task card, an architecture-wide or cross-module protocol/data-semantics decision, or an explicit architecture audit. Starting another subtask or phase does not by itself require a full reread; read the relevant phase sections instead.
- Model routing is advisory only. The user manually switches GPT/DeepSeek models and reasoning levels inside Codex. Never attempt or claim an automatic model switch, never require a separate agent/client for DeepSeek, and when the next task recommends a different model, stop after generating the next task card and remind the user to switch manually.
- Review model routing: from 2026-12-19, use an independent **Sol / low (Sol L) subagent** by default for reviews, including engineering review and high-risk review; do not route reviews to DS-H or DeepSeek max by default. This supersedes conflicting review-model assignments in V3.1 and existing task cards; historical results remain as recorded. Keep the risk-based review scope, independence, evidence, invariants, and acceptance requirements: high-risk contract/state/data work still needs a full affected-surface review, and bounded reviews must expand when their triggers occur. Any different review model requires the user’s explicit decision; report the actual reviewer and do not claim a model or reasoning level that was not used.
- Default session boundary: one independently accepted task per new Codex conversation. Within that task, keep the same conversation and model through implementation, debugging, tests, fixes, and re-tests whenever possible. Only recommend a mid-task model switch when a V3.1 escalation condition is actually met; otherwise do not reopen conversations or rotate models just for cache, speed, or experimentation.
- At task end, update its report/card and replace the relevant entry in `docs/development-status.md`; keep that page a concise current summary, not an accumulated log. Move completed tasks out of the current section, retain the latest 5 completion summaries (up to 10 when useful), and keep unresolved items until reliable closure evidence exists. Read archived status/history only when relevant. New conversations recover context in the stable order `AGENTS.md` → `docs/development-status.md` → current task card; reuse the same report/card for repairs and reruns.
- Work on one accepted task at a time; create modules only when that task needs them.
- Before implementing any task, complete its short performance section using [docs/performance.md](docs/performance.md) and [the task template](docs/tasks/TASK-TEMPLATE.md). Identify the affected user flow, work bounds, budget source, evidence and stop condition before coding; pure documentation may record a justified `PERF-N/A`. Existing cards acquire this section when next activated, without rewriting historical acceptance. Review must check the affected execution path and result/state invariants; a required performance check left pending blocks PASS. Do not claim latency guarantees from small fixtures, SQL counts or API timings alone, or require a new full benchmark for every task.
- For this personal library, default to three short performance lines (flow/risk, approach/bounds, validation/stop), reusing existing budgets. The eight-item checklist is an expansion aid, not mandatory paperwork. Query changes alone do not require a 300k benchmark; expand only for evidenced scale risk or explicit capacity acceptance. Unclaimed capacity/release checks may remain unverified without blocking a scoped feature PASS; existing required checks, data integrity and truthful evidence remain mandatory.
- For every task, select validation by risk and the complete affected surface under V3.1 §3.2/3.4 and [docs/testing.md](docs/testing.md). Reuse verifiable evidence for unchanged code and dependencies; documentation, resource cache versions, test fixtures/expectations and local UI fixes do not automatically require another full suite. Shared fixtures and behavior changes require all affected consumers; data/state changes also require the relevant fault and recovery checks. Broad merges, dependency/runtime or migration-semantic changes, unbounded shared changes and formal releases require full regression, with the reason recorded. A semantics-preserving schema calculation cache still needs affected migration/compatibility/refusal/invalidation checks; the filename alone does not require full regression. The historical personal-album grouping in §9.4 remains useful, but evidence reuse is not restricted to that task list.
- Baseline plus incremental validation may establish current node coverage when code/environment identity and every affected node are reconciled. Label it as combined evidence, never as a single final full-suite pass. Preserve original failures and actual exits/JUnit; close each affected failure with an explained fix and rerun. Do not hide failures by deleting coverage, weakening assertions or adding skip/xfail. Independent review and identity/manual-state/migration/recovery invariants remain required where applicable; user-operation undo is removed under P4-UNDO-SIMPLIFY-A, while system transaction rollback remains required.
- For SQLite schema/migration changes, follow [docs/database-migrations.md](docs/database-migrations.md): freeze migrations already committed or used by a non-disposable database, use the next version, and run the three minimal isolated checks (new database, upgrade from a pre-change old database, failed-migration rollback). Keep existing strict validation and human data intact; ordinary non-schema tasks need no extra migration tests.
- Never scan, modify, move, or delete a real photo library without explicit user authorization.
- Keep application data outside the install directory. Do not add cloud services, Docker, Redis, or a second vector backend without a documented architecture decision.
- Use Python 3.12.10 and `uv`; update `uv.lock` whenever Python dependencies change.
- For backend changes, record the required affected validation and any full-suite trigger in the current task card using V3.1 §3.2. Older blanket B/D rerun wording does not override this risk-based rule. Prefer quiet summaries (`pytest -q`) on success; inspect detailed logs only for failures. A task cannot be marked PASS while a required validation is pending or a failure within its acceptance scope remains unresolved.
- Keep purpose, implementation, reproducible commands, final results, and material unverified items in a concise task report. Store raw JUnit/JSON, screenshots, intermediate failures, per-run hashes, and review transcripts in ignored `test-results/` or `.tmp/` (CI artifacts when available); preserve them for local evidence reuse without adding them to Git by default. Keep regression tests and reusable benchmark code in Git. Keep `docs/development-status.md` at or below 150 lines when practical, with only the latest verification summary and report link; preserve the complete pre-compaction text in one dated same-directory snapshot and do not add snapshots during ordinary task closeout.

## Windows Codex Environment Rules

### Project Location

- All project files must remain under:
  `D:\SZ\project\aisearch` (the current repository location, corrected and authorized by the user on 2026-12-26)

- Do not create or modify project files outside the project directory unless explicitly requested.

### Filesystem Rules

- Do not use junctions or symbolic links for `.codex` or project management directories.

- Do not use user-level cache directories for project dependencies, builds, or temporary data.

- Prefer project-local temporary directories.

### Python / uv Environment

- uv cache must use:
  `.uv-cache`

- pytest temporary files must use:
  `.pytest-tmp`

- Avoid using `uv run` for simple single-file syntax validation.
  Prefer direct interpreter checks when no project environment execution is required.

### UI Browser Acceptance (default for UI tasks)

- All tasks that change UI layout, CSS, controls, dialogs, or typography follow the user-confirmed UI 2.0 demo and [visual tokens guide](docs/plans/P4-UI-VISUAL-TOKENS.md). Small alignment, spacing, color, and copy fixes may proceed directly. Before a major structural rearrangement or moving an important entry point, state the target layout and ask the user when the choice has material tradeoffs.
- Use the Codex built-in browser on the real app bound to `127.0.0.1`, with project-local isolated synthetic data; reuse existing fixtures. Do not access the user's real photo library or require external browsers/drivers.
- Start without `--open-browser`. Open the launcher's fresh, single-use session link once in that same browser and confirm authenticated API access before testing. Never reuse the link, expose its credential in reports, or bypass browser/session/CSRF protections.
- After changes, actually observe affected pages in the built-in browser. Check alignment, whitespace, spacing, control sizes, text wrapping/overflow, visual hierarchy, and a narrow window; verify essential click, selection, navigation, and return flows. If a clear visual defect remains, make a focused correction and inspect again. Passing code tests alone is not visual acceptance; mark anything that could not be observed as PENDING. Scope checks to the size of the change; small fixes do not require full-site screenshots or extra browser tooling.
- Distinguish product failures from browser-tool restrictions and missing fixture states; record a blocker instead of repeatedly attempting a prohibited action.
- Save genuine browser screenshots to ignored `test-results/screenshots/` when export is supported. Summarize routes, actions, observations, and interaction/visual/performance limits in the final report; do not add per-step screenshots or logs to Git. Untested/tool-limited items remain PENDING; narrow viewports are not proof of native 200% zoom.
- Follow the task card's test scope. API/static tests and mockups do not replace real browser evidence, and pending required checks cannot be marked PASS.
- Minimize browser tool/token use: reuse fixtures and verified setup; for a small UI fix usually check 1 key flow, for a routine UI task 2–3, with only essential screenshots (typically 0–1 or 1–2 respectively). Avoid step-by-step screenshots, rechecking unaffected paths, repetitive blocked attempts, and dumping full logs into the conversation; use short summaries and inspect details only on failure. These are defaults, not caps: expand for real defects, affected regressions, or any required task-card acceptance.

### Testing Rules

- Test reports must be generated using JUnit XML format.

- Never infer test success or failure from missing terminal output.

- `pytest --collect-only` results only indicate test collection status.
  They do not indicate tests passed.

### Windows Permission Safety

- Do not modify Windows ACL permissions automatically.

- If permission changes are required, explicitly request confirmation before applying changes.

### Codex Tool and Sandbox Facts

- The `apply_patch` tool can hang in some sessions regardless of the patch content.
  After two consecutive no-result calls, stop retrying: use an equivalent explicit
  write (`Set-Content` / `Add-Content`), then read the file back or compile it to
  verify what actually landed.

- Sandboxed sessions can deny pytest's temporary directories (`WinError 5` on
  `listdir` / `rmtree`), reproduced for `.pytest-tmp` and for `--basetemp` under
  both `tmp/` and `%TEMP%`, at temp-dir creation and at session-finish cleanup.
  This is an environment failure, not a product or test failure: record it as
  such and re-run the required suite through the normal permission route.
  Never change ACLs to work around it.

### AI Model and Data Rules

- Do not store AI models inside source code directories.

- AI model files must use project-defined data directories.

- Do not download large model files without explicit confirmation.

- Generated indexes, databases, and embeddings must remain separated from source code.

### 照片浏览卡片

新增浏览入口优先复用公共卡片、缩略图、媒体标识、文字溢出提示和查看器。普通卡片提供手形指针、整卡默认点击、轻量悬停及明确的焦点和选中状态；独立控件保持自身操作。特殊页面仅扩展业务必需差异，并保持分页与资源释放有界。

普通照片浏览优先读取数据库和有效受管缓存，缓存命中时避免无必要探测原文件；真实文件操作保留安全核验。普通卡片不重复显示路径中的文件名及详情入口，筛选优先自动生效并按需防抖。

## 搜索功能维护约束

- 普通内容优先；仅可靠条件自动形成硬筛选，未识别普通内容不能阻断检索，明确条件不能静默丢弃。
- 自动解析、提示与实际执行一致，照片和视频遵循一致的意图识别原则；优先修复通用规则，避免叠加单词特例。
- 修改搜索解析、筛选、查询计划或协调器时运行相关搜索意图回归；新误判先建立可复现用例再修复根因。

### 个人相册界面授权

- 界面优化以用户实际使用习惯为准；允许简化文案、按钮名称和局部对齐，但不得改变业务含义。
- 未经用户明确确认，不隐藏原有信息、删除功能、移动重要入口、改变默认展开状态或增加操作层级；用户明确要求保留的内容优先。
- 已满足的功能不重复实现。图标按钮须有悬停提示、键盘操作及无障碍名称。
- 低频信息按需读取，避免重复查询和额外后台计算；修改后核对授权项、保护项和实际浏览效果。

- 新增、删除或调整 API、页面入口、数据库 Schema 及重要运行契约时，同步检查相关打包冒烟测试和发布验收脚本；优先在普通自动化测试发现契约不一致，不得仅为通过 Release 降低验收标准。普通修改无需因此执行完整 Windows 打包。
