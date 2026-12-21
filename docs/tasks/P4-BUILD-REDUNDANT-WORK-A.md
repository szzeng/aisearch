# P4-BUILD-REDUNDANT-WORK-A

状态：IMPLEMENTED / VALIDATION PENDING；基线 6ce7e53141f3fe8205433cc063c12921b43074f3；0.8.5 / Schema 52。

## 范围与不变量
只优化拍摄时间候选的指定资产查询，轻量检查 GPS、缩略图、人脸、OCR、resolver；保留 LEFT JOIN、所有位置（含 MISSING）、无位置资产、源交集、全局排序/limit 和输入版本，禁止 N+1、schema 与业务规则修改。真实图库、30 万专项、提交及发布均不涉及。

## 性能设计与验收
- PERF-BOUNDED：建库分页和少量同步每页目前重复读取 N 个资产及其位置；assets 主键及 file_locations(asset_id) 索引可按 K 个候选定位，位置扇出必须完整。
- 沿用原查询结果与工作量作为基线；按不超过 900 个去重 ID 的批次查询，合并后全局排序和截取，保留源交集及所有观测信息，不新增固定延迟承诺。
- 合成数据库对照 SQL 返回行、资产/位置数、分组规模、调用数和耗时，检查计划及结果/版本等价；通过受影响测试和用户真实场景观察后停止，不新增规模结论。

## 验证计划
参照 V3.1 §3.2/3.4、docs/testing.md：拍摄时间查询、任务身份/恢复及建库分页相关单元与集成测试，涵盖缺失位置、多位置、源交集、分批、limit 和版本；不改变 schema、依赖、迁移或跨模块协议，无全量回归触发。测试使用项目本地临时目录并输出 JUnit。用户自行浏览器及真实图库验收，未确认前保持 VALIDATION PENDING。按仓库要求独立审查完整受影响面；模型路由仅按实际可用情况记录。

## 阅读与交付
主架构 V3.0、策略 V3.1、性能及测试规范、直接实现及测试；报告 docs/reports/P4-BUILD-REDUNDANT-WORK-A.md；原始证据 test-results/P4-BUILD-REDUNDANT-WORK-A/。

## 结果

最终受影响组合 286 项通过、Ruff 与 diff-check 通过；20,000 资产对照、输入版本等价和多批次快照回归已完成。独立 gpt-6.2-sol / low 复核发现问题已修并复看。用户真实图库和浏览器验收待反馈，真实争用及 30 万容量未验证。详见 [报告](../reports/P4-BUILD-REDUNDANT-WORK-A.md)。
