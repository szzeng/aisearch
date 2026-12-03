# P4-PERSON-MATCH-THRESHOLD-047 实施报告

**SCOPED PASS / TERRA HIGH REVIEW PASS**（2026-12-03）。个人相册试用策略将自动人脸余弦相似度归组门槛 0.50 调为 0.47，revision 为 `personal-album-candidates-047-v3`；建议门槛保持 0.29。原 0.56 `CALIBRATION` 原样保留；旧 0.50 参考资料仍指向旧策略，而不是声称 0.47 有相同来源或真实私人图库准确率证据。

普通与 source-detail 自动归组共用新默认门槛；手动选脸智能重新分组显式使用 0.50，跨照片创建新人物的可靠同伴要求 0.50，同图内向量比较保持 0.50。近似候选 0.08、质量与人工作业保护、向量身份和模型配置未修改；capabilities 通过现有投影显示 0.47，CLI rematch 返回新阈值及 revision。没有新 API、数据库迁移、重检或重新提取向量。现有确认与建议不会因代码修改而自动重算。

## 验证

Python 3.12.10，使用隔离合成数据：

- `python -m pytest -q tests/unit/test_p3_face_contract.py tests/unit/test_p3_face_association.py tests/unit/test_p4_person_match_policy.py tests/integration/test_p4_person_rematch.py tests/integration/test_p4_person_regroup.py tests/integration/test_p3_face_cli.py tests/integration/test_p4_person_detail_b.py tests/integration/test_p4_person_source_detail.py tests/integration/test_p3_face_correction_lifecycle.py tests/integration/test_face_candidate_snapshot.py --junitxml=test-results/person-threshold-047-r1.xml --basetemp=.pytest-tmp/person-threshold-047-r1`：140 passed、6 skipped、退出 0。6 项为缺少 buffalo_l 权重的检测/权重测试，未计通过；stored-vector CLI rematch、capabilities 和合成 source-detail 测试实际运行。
- `python -m pytest -q tests/integration/test_p4_person_match_b.py tests/integration/test_p3_person_operations.py tests/integration/test_p4_person_regroup_migration.py tests/unit/test_face_candidate_identity_batch.py tests/integration/test_p2_scheduler_api.py --junitxml=test-results/person-threshold-047-r2.xml --basetemp=.pytest-tmp/person-threshold-047-r2`：44 passed、退出 0。
- 补充 LOW 质量相似度 0.90 后，`python -m pytest -q tests/unit/test_p3_face_association.py --junitxml=test-results/person-threshold-047-r3.xml --basetemp=.pytest-tmp/person-threshold-047-r3`：17 passed、退出 0。三组为有重叠的组合证据，不称单次全量通过。

覆盖 0.4699/0.47/0.48/0.50、低质量、近似平局、同图比较、人工移除/指定/排除与 OPEN hold、已确认关系保留、CLI 策略输出、API capabilities、普通及 source-detail 自动归组、0.48 人工匹配/跨照片同伴拒绝、撤销/幂等/revision、补匹配重复运行及 API 续批。Ruff、Python 编译及本任务文件 diff-check 通过；未触发全仓回归。用户指定的独立 Terra High 已完成完整受影响面复核，见下；它不是 DS-H 审查。真实模型、真实私人图库准确率及规模性能未验证。

## 个人试用与回退

需要时可在人物页面“识别与补匹配工具”中手动选择“补匹配未归类人脸”，按页面提示继续剩余批次；现有接口 `POST /api/v1/faces/rematch` 支持 `{"limit":20,"after_asset_id":0}`，后续以返回的 `next_after_asset_id` 作为 `after_asset_id`，直到 `has_more` 为 false。应通过现有会话及 CSRF 机制使用该接口。它仅覆盖兼容 buffalo_l v1/v2 普通人脸，不能表述为覆盖全部 source-crop 历史数据。本卡未自动执行真实图库补匹配。已有 CONFIRMED 不重算；已有 SUGGESTED 只有被已有补匹配机制显式重新判断时才可能变化。

出现明显错误归组时，可将自动 `MERGE_THRESHOLD` 恢复 0.50、策略 revision 恢复 `personal-album-candidates-050-v2`，并相应恢复策略元数据及重测；这只影响后续判断，不会自动拆分已经确认的归属。人工记录仍由既有纠正和撤销机制处理。

未访问真实图库，未下载模型，未自动补匹配，未提交或推送。其他地图任务未提交修改保留。

## 独立受影响面复核

用户指定独立 Terra High 完整受影响面工程复核，审查策略及全部任务变更、直接调用链、质量/同图/人工状态保护、普通及 source-detail、CLI/API、校准与回退说明和验证证据；未发现可复现 P0–P3 问题。另独立补跑 `tests/integration/test_p3_face_redetection_hold.py tests/integration/test_p3_face_redetection_mapping.py tests/integration/test_p3_face_redetection_restart.py tests/integration/test_p3_face_redetection_upgrade.py tests/integration/test_p4_person_face_upgrade.py`：23 passed、0 skipped、退出 0，JUnit `test-results/person-threshold-047-independent-review.xml`。用户指定 Terra High 作为本次独立审查模型，未将其冒称 DS-H。任务范围内合成测试和审查完成，标记 SCOPED PASS；不代表真实图库准确率、真实模型或规模性能通过。
