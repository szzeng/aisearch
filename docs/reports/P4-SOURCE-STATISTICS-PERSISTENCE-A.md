# P4-SOURCE-STATISTICS-PERSISTENCE-A 实施报告

状态：IMPLEMENTED / VALIDATION PENDING。代码、定向测试及用户指定的独立 Sol / low 复核已完成；用户浏览器和真实应用退出/现场验收待完成，不能标 PASS。未访问真实图库；用户后续授权提交、推送，不发布或创建 Tag。

## 问题与实现

旧实现的 LocalStorage 恢复依赖路径和浏览器指纹；批量统计失败后没有同一状态的常规退避重试。完整缓存也可能因重取建库进度触发全量统计。这是代码层面确认的缺口，不能证明现场故障的唯一原因。

快照保存在 `<data_root>/catalog/catalog.db` 的既有 `metadata` KV，使用版本化键保存结构化统计、来源路径绑定、活动 profile、模型清单绑定、时间和失效信息；没有 Schema 迁移或独立文件。删除来源时清理对应快照；扫描、建库、清理、人物详情任务及模型绑定变化触发或检测失效，共享图库保守失效。扫描、清理及人物批次水位提供补充保护。计算复用只读一致性快照与有界明细队列；保存走已有写协调，短事务校验来源、profile、失效版本、任务水位及各来源的新旧顺序，并保护建库和人物任务生命周期；不持有长写锁计算。失败或取消保留旧快照，保存失败时当前计算结果仍可显示。持久化未完成的请求留下待更新标记。

管理页独立读取后端快照，缺失或过期时逐图库串行读取，临时错误最多重试两次（2 秒、5 秒）；页面离开取消读取及定时器，手动刷新继续可用。历史读取失败时，路径仍匹配的会话内结果保守保留为过期；无法核对身份时不显示旧结果。删除了旧 LocalStorage 模块、浏览器路径指纹及其恢复流程；未迁移或删除其他浏览器设置。快照仅用于显示；建库状态检查独立读取权威 `/sources`，统计请求和保存失败不改变建库资格。刷新不扫描原图或启动 AI 推理；真实规模、磁盘竞争及退出耗时未测，不作延迟保证。

## 验证

- 独立复核修复后：`review-fixes-6.xml` 150 项、`review-fixes-7.xml` 71 项通过；覆盖事务竞态屏障、来源并发、人物生命周期、历史请求逆序及建库资格与统计隔离。建库集成补测另见 `review-refresh-final.xml`。这些是按影响选取的组合证据，不是单次全量回归。
- 提交前更新 `app.js` 资源版本以避开旧浏览器缓存；前端定向 `commit-ui.xml` 116 项通过。
- 定向组合：`tests/unit/test_source_statistics_cache.py tests/unit/test_api_frontend.py tests/unit/test_api_refresher_queue.py tests/integration/test_source_statistics_persistence.py tests/integration/test_api_sources_assets.py tests/unit/test_release_windows.py`，197 项通过，JUnit `test-results/source-statistics-persistence/final-6.xml`。随后仅调整了页面隐藏时的错误恢复，受影响前端集 `ui-final-1.xml` 116 项通过；当前结论为组合证据，不称最终版本单次全组合通过。
- 扫描、清理、建库及后台任务组合 `data-2.xml` 208 项通过；后续刷新 worker 调整后，建库及刷新集 `refresh-final.xml` 97 项通过。明细读取与断连 `detail-final.xml` 15 项、退出组件 `shutdown-final.xml` 12 项分别通过。证据为按影响复用的组合结果，不是一次全套运行。
- 故障注入覆盖来源/数据根隔离、损坏版本、旧请求、扫描水位、写入失败、取消前提交回滚、读取失败及退避。`node --check`、Ruff、`git diff --check` 通过。已同步源码包冒烟检查，未构建或运行 Windows 实包。
- 中间 `final-4.xml` 的扫描并发测试因扫描先结束而未观察到重叠，`overlap-rerun-2.xml` 单节点通过，最终 `final-6.xml` 同节点也通过。`shutdown-1.xml` 合并运行有两项日志捕获为空；拆开后 `shutdown-final.xml` 两项及其余节点通过，组合运行顺序/日志交互原因未确认。

复现：设置 `UV_CACHE_DIR=.uv-cache`，使用 `.venv/Scripts/python.exe -m pytest -q` 加上上述路径、`--junitxml=test-results/source-statistics-persistence/<名称>.xml --basetemp=.pytest-tmp/<名称>`。原始 JUnit 保存在忽略目录。

## 未验与风险

- 用户需在真实浏览器验证：已有/无快照启动、清除浏览器数据或更换浏览器、单图库刷新与失败重试、建库后的历史显示、模型切换及窄屏；实际 Ctrl+C、重启和个人图库体验仍待现场确认。未获授权，不扫描真实图库。
- 用户指定独立 Sol / low 替代原推荐的 DS-H。独立复核先发现建库竞态、缓存故障影响建库资格、跨图库请求互相废弃及人物批次失效缺口；修复复看又发现建库资格隔离、历史请求乱序和按钮标签问题。均已修复并补定向测试；最终短复看未发现必修项。浏览器与真实退出仍未验，不以审查替代。
- 失效覆盖以建库、扫描、清理、模型和持久水位为边界，并非全库逐事件跟踪；在缓存元数据不可写且发生水位无法反映的其他变化时，无法保证历史值立即标记过期。手动刷新可重算，统计不参与数据安全判断。未验证 30 万规模、真实 GPU 或 Windows 正式包。
