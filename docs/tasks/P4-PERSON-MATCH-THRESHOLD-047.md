# P4-PERSON-MATCH-THRESHOLD-047

状态：SCOPED PASS / TERRA HIGH REVIEW PASS（2026-12-03）。前置 P4-FACE-ASSOCIATION-HOTPATH-A 已以合成范围完成，见其报告。用户授权仅试用自动门槛调整，不访问真实图库、不自动补匹配、不提交或推送。

## 目标与范围

普通人脸及 source-detail 自动归组余弦门槛 0.50 → 0.47，建议阈值 0.29；策略 revision `personal-album-candidates-047-v3`。历史 CALIBRATION 0.56 原样保存。近似候选 0.08、同图比较 0.50、人工选中脸归组 0.50、跨照片新人物同伴 0.50，质量、人工保护、合并拆分撤销 revision 不变。已有确认关系不重算；已有建议不会自行确认。旧 v1/v2 补匹配每批 20，source-crop 全覆盖不在范围内。

读取 V3.0 §8.3、V3.1 §2.4/§3.2/§3.4，直接实现与测试。重点核查普通和 source-detail reconcile、人工 regroup、CLI rematch、capabilities。禁止新 API、迁移、重新检测/嵌入或其他索引重建。

## 性能设计（PERF-BOUNDED）

- 链路与风险：阈值改变可能增加确认与后续候选发布；不改变候选扫描规模、数据库查询或并发机制。
- 做法与边界：沿用现有候选池 32、代表上限 8、索引发布和用户指定每批 20 张的补匹配边界，沿用既有预算；不自动运行补匹配。
- 验证与停止：隔离向量与数据库定向检查决策边界、发布和保护状态；不作真实图库准确率或容量结论。必需验证或独立审查未完成不得标 PASS。

## 验证与审查

按 V3.1 §3.2 B+D 覆盖关联、source-detail、人工 regroup、CLI/API 和异常/重复执行、人工状态、撤销 revision；执行用户列出的单元及集成测试、Ruff、编译和 diff-check，JUnit 留在 test-results。范围局部，不改变依赖、迁移或发行，不触发全仓回归。高风险状态变化需独立 DS-H 完整受影响面工程审查；不得将自查当独审。报告 `docs/reports/P4-PERSON-MATCH-THRESHOLD-047.md`。

## 当前结果

实现及合成定向测试完成：140 passed / 6 skipped，补充 44/44，LOW 0.90 后受影响 17/17，均退出 0；重叠结果不相加。真实权重缺失造成 6 个原有 CLI 检测/权重测试跳过；无真实图库准确率结论。用户指定的独立 Terra High 已完成全受影响面复核，未发现 P0–P3；补跑重检映射、hold、重启和升级 23/23，详见[报告](../reports/P4-PERSON-MATCH-THRESHOLD-047.md)。这不是 DS-H 审查；真实图库准确率、真实模型及规模性能未验。

用户明确指定 Terra High 执行本次独立受影响面工程复核，替代本卡原 DS-H 模型要求；审查范围不缩减。
