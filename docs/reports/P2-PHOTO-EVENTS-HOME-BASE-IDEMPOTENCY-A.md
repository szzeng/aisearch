# 常住地配置幂等优化实施报告

状态：IMPLEMENTED / VALIDATION PENDING。任务：[任务卡](../tasks/P2-PHOTO-EVENTS-HOME-BASE-IDEMPOTENCY-A.md)。

在 Catalog 写事务内验证照片并比较 enabled、坐标和半径；无变化直接返回原配置，不写 metadata 或增加 revision。实际变化只写一次；清除保留半径。API、重放服务和 Schema 未变。

- 定向组合：`python -m pytest -q tests/unit/test_photo_events_home_base.py tests/unit/test_photo_events_service.py tests/integration/test_photo_events_api.py --junitxml=test-results/home-idempotency-2.xml --basetemp=.pytest-tmp/home-idempotency-2`，108 passed，退出码 0。包含写入触发器、无效输入、同坐标、实际变化、正在重放与 pending、重放完成及双图库隔离。20→30 公里的合成旅行覆盖结果变化；raw photo scan 被禁止以验证摘要重放。
- 重放及缓存相关：`python -m pytest -q tests/unit/test_photo_events_day_store.py tests/unit/test_photo_events_day_revision.py tests/unit/test_photo_events_simple_store.py tests/unit/test_photo_events_simple_display.py tests/unit/test_photo_events_replay.py --junitxml=test-results/home-idempotency-replay.xml --basetemp=.pytest-tmp/home-idempotency-replay`，46 passed，退出码 0。
- 首轮定向 21 passed，退出码 0，证据为 `test-results/home-idempotency-1.xml`；上述为后续扩大覆盖，不称全仓回归。
- 独立 GPT-6.2-Sol / low 只读复核发现新半径发布结果、跨图库重放与真实变更重启三个测试缺口；补充后复看无剩余代码阻断。复看时最终 JUnit 尚未生成，上述最终测试结果由实施者核对。
- 无变化时测试触发器证实无 INSERT/UPDATE，重放状态及已应用版本不变；工作量为一次配置读取及按需单资产 GPS 验证，没有新增全库扫描。未作规模延迟承诺。
- 用户浏览器、真实图库及实际使用体验待验；未运行完整回归、未进行发行或 30 万规模验收。
