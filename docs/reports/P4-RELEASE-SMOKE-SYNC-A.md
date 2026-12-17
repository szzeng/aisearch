# P4-RELEASE-SMOKE-SYNC-A 执行报告

状态：IMPLEMENTED / VALIDATION PENDING。用户要求先修复、暂不验证；不提交、不发布。基线 7b43f1d。

## 原因与修改

已确认打包冒烟仍将已删除的 `/api/v1/person-operations` 当成成功接口；不能据此认定它是实际失败的唯一原因。移除相关请求、响应、匿名访问和隐私引用，保留人物、人脸、认证、隐私与内部记录 schema 检查。检查了冒烟中的人物、地点、刷新、搜索、页面资源、媒体、退出及 schema 路径；除上述过时引用外，没有确认其他同类问题，但未运行产品验收。

发布脚本在清理暂存目录前调用现有 Python helper 保存有界失败摘要到 `releases/diagnostics/release-failed-*.json`，显示阶段、退出码、问题与报告路径。异常只记录类型及源码位置，检查字段限布尔和整数，限制报告读取大小；保存失败保留发布失败。没有改变正式产物命名和预检、发布回滚、缓存或临时目录清理。添加定向契约与诊断测试和开发规范；Windows 发布说明增加排障方法。

## 验证与限制（2026-12-17 续验）

用户反馈“测试可以了”，未逐项说明是否覆盖正式发布、产物和清理，不据此填写打包或完整发布 PASS。自动化在 Windows / Python 3.12.10 执行：

- 首轮 `pytest -q tests/unit/test_release_windows.py tests/unit/test_packaged_startup_diagnostics.py tests/integration/test_release_050_data_safety.py tests/integration/test_p3_persons_read_api.py tests/integration/test_p3_person_operations.py tests/integration/test_p2_place_api.py tests/integration/test_p4_place_unified.py --basetemp=.pytest-tmp/release-smoke-sync-validation --junitxml=test-results/release-smoke-sync-validation.xml`：73 passed、2 failed、0 skipped，exit 1。
- 两项失败均为 `test_release_050_data_safety.py`：历史断言要求 schema 48 而当前为 51；旧测试预期智能合集排除项阻断 retention 清理，但当前未阻断。对照 7b43f1d，本任务提交未改该测试及对应 catalog/retention 代码；未在旧基线实跑，不能声称已复现历史基线或认定后一项是否合理，保留待复核。
- 在现有发布单测中加入 PowerShell 冒烟分支隔离故障注入，实际调用脚本原分支和 helper，覆盖断言失败、提前退出、报告保存失败、成功、临时目录清理及旧报告不阻碍重试；此 harness 自行模拟外围清理，不能替代完整发布脚本端到端失败注入。额外测试验证真正 smoke 异常报告不包含异常消息。`pytest -q tests/unit/test_release_windows.py --basetemp=.pytest-tmp/release-smoke-branch --junitxml=test-results/release-smoke-branch.xml`：41 passed、0 failed、0 skipped，exit 0。
- 最终定向组合（上述首轮去掉两项所在文件，另含新增故障用例）：`pytest -q tests/unit/test_release_windows.py tests/unit/test_packaged_startup_diagnostics.py tests/integration/test_p3_persons_read_api.py tests/integration/test_p3_person_operations.py tests/integration/test_p2_place_api.py tests/integration/test_p4_place_unified.py --basetemp=.pytest-tmp/release-smoke-final --junitxml=test-results/release-smoke-final.xml`：78 passed、0 failed、0 skipped，exit 0。与前两次有重叠，不累加为独立数量。之后仅调整 import 排序。
- Ruff 首次发现两处 import 排序错误，已修复；相关四个 Python 文件 Ruff 复跑通过。未运行全量回归；本次无依赖/迁移变更，范围可界定，未触发强制全量。

未访问真实图库或下载模型。本轮未自行运行 PyInstaller、完整发布端到端失败注入或正式 Release；完整 DS-H 受影响面独立复核仍待安排。两项数据安全测试失败未闭合，因此状态保持 PENDING，不标 PASS。本轮后续新增验证代码及文档尚未提交。
