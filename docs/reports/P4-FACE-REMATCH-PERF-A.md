# P4-FACE-REMATCH-PERF-A 执行报告

状态：PASS（本任务限定范围；用户接受独立 Terra High 复核）。基于本地 master；未提交或推送。保留原索引发布与确认流程，仅允许跳过无调用者使用的统计；API 不返回统计，CLI 和默认服务调用仍返回完整内容，尾部仅扣预算的发布不生成统计。

在细节兼容开启、预算未耗尽的空任务合成用例中，原调用链执行 6 次完整统计：前置普通、细节、视频各一次，尾部各一次。API 现在为 0 次；默认 CLI/服务为 3 次，保留前置结果。预算耗尽、细节未兼容或零资产上限时实际次数会减少。跳过的每次完整统计避免 generation/entries/outbox/candidate 计数读取及代表人物候选读取、人工保护筛选和向量构造；正常关联仍会读取候选。不宣称端到端加速比例。

合成测试覆盖空队列计数、待发布确认、普通人脸匹配及人工保护、默认完整返回、API CSRF 与分页、细节自动恢复及共享发布预算、视频异常后恢复和人工控制、版本/并发/中断保护；不改变队列、锁、预算及算法。非 Windows 跨进程互斥未重新验证，原任务既有界限保留。

验证（Python 3.12.10，项目隔离数据）：

```powershell
$env:PYTHONPATH="$PWD;$PWD\src"; $env:PHOTO_SEARCH_DATA_ROOT="$PWD\.tmp\rematch-perf-default2"
.venv\Scripts\python.exe -m pytest -q tests/integration/test_p4_person_rematch.py tests/integration/test_p4_person_match_b.py tests/integration/test_p4_video_person_face.py tests/integration/test_face_candidate_snapshot.py tests/integration/test_p4_source_build_pause_face.py --junitxml=test-results/P4-FACE-REMATCH-PERF-A-final.xml --basetemp=.pytest-tmp/rematch-perf-final
.venv\Scripts\python.exe -m ruff check src/photo_search/face/service.py src/photo_search/api/routes.py tests/integration/test_p4_person_rematch.py tests/integration/test_p4_person_match_b.py tests/integration/test_p4_video_person_face.py
git diff --check
```

最终组合 62 passed，0 skipped，pytest exit 0；Ruff 和 diff-check 通过。先前组合 59 passed、16 skipped，跳过项是缺少 buffalo_l 权重的真实模型测试，原 XML 保留 `test-results/P4-FACE-REMATCH-PERF-A.xml`；最终 XML 不包含该模型测试，不把跳过项计为通过。未下载模型、访问真实图库、做真实图库性能/30 万或全仓回归；没有全量触发条件。用户指定并接受独立 Terra High 受影响面复核：核对全部生产 diff、任务卡与报告、全部直接调用者、统计和发布路径、API/CLI 契约、共享预算、人工控制、并发与恢复及 JUnit；未发现本次变更新增的确定问题。审查未独立重跑测试；真实模型、真实图库与非 Windows 跨进程限制不因复核消除。
