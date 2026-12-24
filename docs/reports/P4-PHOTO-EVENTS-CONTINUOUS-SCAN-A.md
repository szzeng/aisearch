# 精彩事件连续整理

状态：IMPLEMENTED / VALIDATION PENDING，用户浏览器验收待完成。

手动点击“继续整理”后逐批持续运行，按钮变为“停止整理”；再次点击或切换页面/隐藏页面会取消当前请求与后续调度，返回页面不自动恢复。首次进入的自动整理仍限四批。“扫描更早”首批中途停止后，继续前读取已保存进度，以确定是否仍须扩展历史范围。重试遇到的 PHOTO_EVENTS_BUSY 最多六次、每次间隔 500ms；连续超时且进度无变化时暂停提示，避免无限空转。已完成批次可能在停止前后保存，按服务端的原子缓存及取消语义恢复；不改扫描范围、批量、SQL 预算或持久格式。

验证：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_events_ui.py tests/unit/test_photo_events_service.py tests/unit/test_photo_events_scan.py tests/unit/test_photo_events_cache.py tests/integration/test_photo_events_api.py --basetemp=.pytest-tmp/events-continuous-final2 --junitxml=test-results/events-continuous-final2.xml --tb=short`，80 passed。模拟覆盖超过四批、处理中和批间停止、继续、页面及可见性切换、延迟响应、忙等待重试、中断历史范围恢复、停滞及错误；这些不是浏览器或真实图库验收。`node --check` 和 `git diff --check` 通过。

独立 GPT-6.2-Sol / low 复核发现取消后工作线程锁释放延迟、历史首批中断和进度读取重试竞争；已修复、补充测试并复看无阻断。用户自行浏览器验证；用户已授权提交并推送，未发布。
