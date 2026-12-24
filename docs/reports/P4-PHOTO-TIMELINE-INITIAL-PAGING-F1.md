# 相册时间轴首屏续页修复

状态：IMPLEMENTED / VALIDATION PENDING。用户反馈打包程序滚动至首批底部后无续页；日志显示普通全部范围首批请求 200，未见该范围续页请求，但不含响应游标及前端状态，不能确认唯一根因。

复现：首批尚未完成时分页观察点已可见，观察器触发被 busy 门控；首批完成后普通时间轴未重新检查可见状态，可能不再续页。此行为在“无法浏览”功能之前已存在，不能据此排除后者间接影响。修复为首屏完成后复用已有可见性、状态和请求互斥检查；保留每页 50、原游标和窗口边界。更换首页 JS 资源版本。

验证：复现探针在修复前失败（请求数 1，期望 2），修复后通过；`node --check src/photo_search/web/photo-timeline.js`、`git diff --check` 通过。`.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_resource_lifecycle.py tests/unit/test_p4_ui_photos.py tests/unit/test_p4_memories_timeline_ui.py tests/integration/test_p4_ui_timeline_integration.py --junitxml=test-results/timeline-initial-paging-f1.xml --basetemp=.pytest-tmp/timeline-initial-paging-f1`：27 passed，退出 0。独立 GPT-6.2-Sol / low 审查无阻断；检查首屏、续页、暂停、取消与资源边界。

浏览器：新建项目内 80 张合成照片夹具，启动器拒绝项目内工作区（workspace is inside the application or registry directory），未进入认证页；未绕过隔离或会话限制。真实浏览器、窄屏和用户新打包程序复测 PENDING。未访问真实照片库；无规模性能或发行结论。

用户澄清：重点是普通浏览无法续页，不要求修改“无法浏览”检查。日志中首次普通浏览早于第一次打开“无法浏览”；不能认定后者导致最初故障。补充合成探针覆盖从“无法浏览”返回全部照片时首屏与观察器竞态；`pytest -q tests/unit/test_photo_display_issues_ui.py tests/integration/test_display_issues.py tests/unit/test_p4_ui_timeline_core.py --junitxml=test-results/timeline-display-issues-check.xml --basetemp=.pytest-tmp/timeline-display-issues-check`：26 passed。最终时间轴组合重跑 27 passed，JUnit：`test-results/timeline-initial-paging-f1-final.xml`。真实界面及用户症状的因果仍待验证。

用户补充查看器能够继续加载照片，但照片时间轴不行。查看器主动以锚点请求下一批；普通时间轴依赖滚动和观察器。进一步在合成探针复现：滚动到可见位置但观察器未及时回调时，旧实现未发续页；修复使滚动及首屏结束时检查实际可见矩形，同时保留请求互斥、暂停、错误及页大小边界。该现象与反馈相符，仍不能证明真实设备的具体时序。最终组合：`pytest -q tests/unit/test_photo_resource_lifecycle.py tests/unit/test_p4_ui_photos.py tests/unit/test_p4_memories_timeline_ui.py tests/unit/test_photo_display_issues_ui.py tests/unit/test_p4_ui_timeline_core.py tests/integration/test_p4_ui_timeline_integration.py tests/integration/test_display_issues.py --junitxml=test-results/timeline-paging-scroll-f1.xml --basetemp=.pytest-tmp/timeline-paging-scroll-f1`，53 passed，退出 0。

用户进一步反馈调整浏览器窗口大小后恢复续页，与观察器或可见区域更新问题相符，但仍不能仅凭该现象证明具体根因。最终独立复核发现延迟恢复时几何检查可能请求旧范围；已增加状态/游标门控并跳过延迟恢复时的同步检查，新增回归覆盖。最终组合验证：53 passed（修复后），随后仅修改测试 mock 终止条件，再重跑共享探针消费者 5 passed；属组合证据。JUnit：`test-results/timeline-paging-scroll-f1-final.xml`、`test-results/timeline-paging-resume-final.xml`。独立 GPT-6.2-Sol / low 复看无阻断；单独移除延迟恢复保护可稳定复现断言失败。
