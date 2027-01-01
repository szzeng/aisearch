# P4-AUTO-TAGS-M1 · 自动识别管理与控制

2027-01-01 IMPLEMENTED / VALIDATION PENDING · [报告](../reports/P4-AUTO-TAGS-M1.md)，基线 `7100f9d8`。用户指定 Terra / high 主要编码，主代理本人独立复核，CLI 验证。先保持自动识别关闭。不接触真实库、原图、模型，不提交。参考[设计 §4、8、11](../plans/P4-AUTO-TAGS.md)、[C1](../reports/P4-AUTO-TAGS-C1.md)、[C2](../reports/P4-AUTO-TAGS-C2.md)、[视觉规范](../plans/P4-UI-VISUAL-TOKENS.md)、V3.0 §10.2～10.3、V3.1 §3.2/3.4/4.2。

## 交付约定

- 「主题」页保留原有管理标签、查询、展开覆盖与默认状态，沿用「识别进度」折叠区，增加自动识别控制。首次整理和增量开关分开，展示状态、原因、范围、进度、失败及暂停恢复，禁用不适用的操作。禁止把 ID 上界当成总数。无可用规则或索引时说明原因。重新整理、启动及开启均明确确认。离开、收起、换库时中止刷新，晚到数据不回填。保留手工标签与已发布结果。
- GET /api/v1/tags/recognition 返回 {library_id, revision, indexed, approved_count, published_count, enabled, paused, run:null|{batch_id,state,phase,processed,missing,failed,rule_count}, actions:[字符串], reason:中文字符串}。POST 同路径，严格请求 {library_id,revision,request_id,action,batch_id?}，响应 {ok:true}，成功后重读。动作 start、rebuild、pause、resume、retry、cancel、enable、disable、pause_incremental、resume_incremental、retry_incremental。仅 pause/resume/retry/cancel 必须传任务 ID。服务端校验库、状态、版本、准入、请求重放，沿用前台写队列、会话、CSRF、根目录锁和主题开关。
- C1 手动整理和 C2 日常增量沿用现有执行器。受信任的按空间校准规则由服务端提供，当前为空，不允许客户端提交提示词、阈值、路径或绕过准入。测试仅注入隔离规则和假编码器。空配置不得启动、续算、重试或开启自动识别，仍可安全暂停、取消、关闭。无新增迁移和依赖。
- 后端模块 tags/recognition.py 提供 status(catalog)、control(catalog, *, library_id,revision,request_id,action,batch_id=None)、approved_rules(space) 以及 can_drive(db, batch_id) 判断 C1 是否允许执行。主线程负责 routes/写队列注册和冒烟。后台由现有 ApiContext.start_tag_incremental_after_lock() 在启动及控制成功后按需唤起，关闭期间不启动。

## 性能与验证

- 依[性能规范](../performance.md)和[模板](TASK-TEMPLATE.md)，检查主题首屏、展开、控制与退出。状态查询仅读少量配置、任务和规则，不扫资产和向量，完整覆盖沿用原按需请求。
- 仅展开并有活动任务时低频刷新轻量状态。复用现有单库执行锁、前台优先、批次和关闭保护。无任务且未启用的库不新建后台线程，不加载模型。
- 依[测试规范](../testing.md)按 B/D 选定向范围，pytest JUnit、Node、Ruff 和差异检查覆盖鉴权、禁用、版本、并发重放、回滚、暂停恢复、启动退出、浏览与打包契约。越库、静默启用、误导进度或重算破坏手工数据即停修。依赖、迁移、无界共享改动或发布才扩大至全仓。真实桌面、窄窗及交互待验，不做容量承诺。

## 实施结果

入口位于「主题 → 查看覆盖与管理自动识别」。服务端正式批准规则为空，保持关闭，保留既有显式设置。管理动作、后台调度与打包冒烟契约已接入。Terra / high 子代理分工实现，主代理完成接口集成并亲自复核，修复旧请求失败导致按钮禁用和唤醒失败误报成功。定向 CLI 与末次复跑组合去重 493 项通过，命令与限制见[报告](../reports/P4-AUTO-TAGS-M1.md)。

真实桌面和窄窗待检查折叠、状态提示、操作可用性、焦点与返回。若后续验证开启流程，使用隔离规则与合成库。正式规则须等 [A 多图库联合评测](P4-AUTO-TAGS-A.md)后另定。
