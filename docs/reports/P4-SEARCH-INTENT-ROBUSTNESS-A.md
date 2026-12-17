# P4-SEARCH-INTENT-ROBUSTNESS-A 执行报告

状态：IMPLEMENTED / VALIDATION PENDING，部分多地点与场景歧义仍未解决；用户浏览器验收待完成。基线 `668d213`，未访问真实图库、未提交推送。

- 根因：地点解析将没有目录命中的“X的照片/风景”和一般“在X拍”生成 unresolved，统一意图将其转为 unsupported，API 提前返回；旧提示还声称继续检索。现取消宽泛地点推断，保留已知地点、消歧、明确指代地点及否定条件的拒绝；未确认地点先于人物等消歧返回，提示改为可操作的改写或手动选择。
- 独立 GPT-6.2 Sol low 轻度复核（用户授权替代原建议的 DS-H）：发现普通场景后缀误判、无关命中或人物消歧掩盖未知地点、照片视频否定不一致及 OCR 引文误判。均先以合成测试复现，修复并由同一审查者复看；最后复看未发现其他明确阻断问题，但指出下述多地点缺陷。审查者未运行整套测试、浏览器或访问真实图库。
- 本轮修复：`在火星区或月球市拍的视频` 等带拍摄语境的两个行政形式名称，即使均无目录命中也提示不支持联合筛选，支持“或者”“或在”“与”“、”等表达；API 测试确认不再调用编码。未知地点和普通场景无法仅凭文字可靠区分，启发式仍有真实限制：`在农贸菜市或商业区拍的视频` 可能被误阻断；无目录匹配的短县名、三个地点并列或仅区名并列可能被当普通内容搜索。不能标整卡 PASS。一般无可靠目录依据的地名、普通场景及同名内容无法普遍区分；单纯行政后缀会误伤商业区等场景，故旧测试“火星区的照片”改为按内容处理，不声称能识别所有明确地点。真实图库语义质量与性能未验证。
- 最终 CLI：`python -m pytest -q tests/unit/test_search_place_nl_ui.py tests/unit/test_p4_search_intent_unified.py tests/unit/test_p4_search_nl_ui.py tests/integration/test_p4_place_unified.py tests/integration/test_p2_search_endpoint.py --basetemp=.pytest-tmp/intent-review-final5 --junitxml=test-results/intent-review-final5.xml`：164 passed；`tests/unit/test_p4_search_nl_parse.py tests/unit/test_p4_place_unified_ui.py tests/unit/test_search_history_unify_ui.py tests/integration/test_p4_search_nl_ux.py tests/integration/test_p4_search_collection.py`：28 passed（JUnit `test-results/intent-review-other3.xml`）。API 合成测试断言向量通道启用、编码一次、手动地点状态筛选保留及明确未知地点拒绝。Ruff、diff-check 通过。
- 初始普通内容 16 用例有 10 失败；复核各问题均先有失败 JUnit，再经上述最终测试复跑。中间遗漏 pytest import 导致一次收集失败，已修复。旧火星区断言与新规则冲突，曾导致一次组合失败，修改预期的原因及未解决风险如上；原始 JUnit 保留于 `test-results/`。未触发全量回归。
- 沿用有界候选及既有预算，无新增模型、依赖、表、后台任务或全目录扫描；未测规模延迟。浏览器由用户验证。

- 2026-12-17 多地点跟进：独立 Sol low 复核发现“夜市/集市”等普通场景误阻断，及并列词和重复“在”的遗漏；补失败用例并修复后复看确认已覆盖，仍有上面列出的未解决风险。最终 JUnit `test-results/multi-place-final3.xml` 180 passed；`test-results/multi-place-other-final.xml` 28 passed；Ruff 和 diff-check 通过。未做浏览器、真实图库或真实模型测试。
