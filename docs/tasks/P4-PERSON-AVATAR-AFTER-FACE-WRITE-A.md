# P4-PERSON-AVATAR-AFTER-FACE-WRITE-A

状态：IMPLEMENTED / VALIDATION PENDING。修复人物相册单独人脸整理后头像丢失或过期；复用当前有效相册头像计算，不改变人工归属与写事务。

性能（PERF-BOUNDED）：人脸写后当前相册刷新，风险是读取额外照片及旧响应覆盖；复用已有 `/persons/{id}/photos?limit=1` 权威摘要，固定最多一张照片，现有照片刷新路径不扩大；验证头像保留、替换、空相册和请求竞态，失败不误报成功，不作延迟保证。

验证：人物 UI 定向、查看器人脸写入与相册 API 集成测试（B/D 受影响面），JUnit 和静态检查；无 schema/依赖或广泛公共变更，不触发全量回归。独立 Sol / low 复核；浏览器与真实图库验证按可用条件记录。

结果：53 项 CLI 通过，独立复看无阻断，用户浏览器待验，见[报告](../reports/P4-PERSON-AVATAR-AFTER-FACE-WRITE-A.md)。
