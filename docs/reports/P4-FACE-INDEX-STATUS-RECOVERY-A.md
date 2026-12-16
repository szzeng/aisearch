# 人脸索引状态及恢复

状态：IMPLEMENTED / VALIDATION PENDING。未改 schema 和依赖；没有访问真实图库，不提交或推送。

- 手动原图细节未参与自动匹配时显示“尚未自动匹配，可手动指定”；索引未就绪时不再暗示后台一定在工作，也不伪报没有匹配。汇总仅展示安全错误类别，不暴露内部错误；它表示索引存在失败，并非每张脸都失败。
- 现有补匹配入口恢复普通、已授权的自动细节及当前视频人脸索引；细节未通过兼容验证时保留待处理。单次最多读取 20 个关联资产，发布总预算 400；队列未完成时提示继续处理。失败事件和人工控制、排除、映射保持不因重试而跳过或覆盖，不静默重新识别。
- Windows 跨线程/进程互斥保护单事件领取、发布和确认；进程退出由 Windows 释放锁以重放中断事件。确认时校验修复版本，避免旧事件错误确认较新状态。非 Windows 现有互斥仅为进程内，跨进程场景未覆盖。锁最长等待 60 秒，发布竞争与大图库延迟未实测。
- 失败摘要查询使用现有索引，但在待处理队列很大且没有失败时仍可能扫描待处理行，未作规模或延迟承诺。

验证：`.venv\Scripts\python.exe -m pytest -q tests/integration/test_p4_person_match_b.py tests/integration/test_p4_person_detail_b.py tests/integration/test_p4_video_person_face.py tests/integration/test_p3_face_redetection_decisions.py tests/integration/test_p3_face_redetection_hold.py tests/integration/test_p4_person_regroup.py tests/integration/test_p4_person_albums.py tests/unit/test_person_ux_simplify_ui.py tests/unit/test_person_inbox_confirm_ui.py --basetemp=.pytest-tmp/face-index-final-r1 --junitxml=test-results/P4-FACE-INDEX-STATUS-final-r1.xml`：122 通过、0 失败、0 跳过；Windows 子进程异常退出后恢复、单次发布预算 1 的逐步恢复另有合成用例；Ruff、Node 语法和 diff-check 通过。中间失败记录保留于忽略的 test-results，最终组合覆盖已修正用例。无 schema、依赖或全仓回归触发；上述是受影响范围，不是全仓结果。

用户反馈浏览器中“已经恢复了”；未逐项说明测试路径、图库类型或失败场景。独立受影响面工程审查进行中；实际模型与规模性能未验证。此前 P4-UNDO-SIMPLIFY-A 的未验项目保持原状态。

## Terra High 独立受影响面审核（2026-12-16）

用户反馈浏览器中已经恢复，未逐项说明覆盖范围。按用户指定由 Terra High 审查；该审查不冒称任务卡所列 DS-H 审查。审核检查发布调用和互斥、revision 确认、失败留存、预算、API/界面输出和人工控制等静态路径，并以合成数据探针检查队列；未独立重跑完整组合或验证真实模型和规模性能。

- 普通 v1/v2 索引仍有未发布事件但无重匹配目标时，原实现可能漏报剩余工作。已增加两代 pending 检查；合成测试先失败后通过，审核者静态复核关闭该问题。修复后完整相关组合 `P4-FACE-REVIEW-final-r1.xml` 123/123、exit 0；Ruff 与 diff-check 通过。
- **未解决**：旧原图细节人脸被人工事实保护而保留、且没有自动索引项时，同资产后续自动细节关联可能因完整性门禁持续 deferred；一批队首资产如此时，后面的队列项可能长期无法处理。合成探针使用真实持久化旧脸与新脸，模拟自动路径授权和入队，重试不能推进；未完整执行真实自动 worker。旧脸可因人工锁、已确认关联、排除或隐藏保留，不能简单绕过完整性门禁，否则可能破坏自动匹配和人工事实保护。失败探针证据保存在忽略的 `test-results/P4-FACE-REVIEW-manual-before.xml`。修复方案及相关并发、映射与数据保护回归待完成。

因此审核未通过，不能标记任务 PASS。此前 122 项和本轮 123 项并非覆盖了上述缺陷；此前的浏览器恢复反馈也不能证明该边界已解决。

## 队列阻塞修复及独立复核

恢复入口对实际 deferred 的原图细节及视频关联行进行有界轮换：保留任务、人工记录和待处理提示，只在队列版本及时间未变化时移动到队尾；发布预算耗尽而未尝试的行不轮换。细节末尾查询按现有规格/时间索引，视频队列使用现有时间索引。旧授权失效计为 deferred，不伪报处理成功。细节授权的输入版本、artifact 和 policy 在关联写事务内重检，防止授权检查后变化导致错误写入。

合成用例覆盖 20 个受阻资产后 1 个正常资产、相同时间排序、人工锁与无索引旧脸不被修改、队列版本并发变化、授权过期、第二连接撤销授权。最终相关组合 `P4-FACE-REVIEW-auth-final.xml` 127/127、exit 0；Ruff、Node 语法和 diff-check 通过。按用户指定由 Terra High 复核，确认之前的普通索引漏报、队首阻塞及授权竞态的具体路径已修复，未发现新的确定性阻塞问题；未独立重跑全套，也未逐项验证真实 UI 或规模性能。

**尚有功能限制**：历史人工保留的旧细节脸可能仍无法可靠区分归属，导致该资产自身持续待处理；本次轮换仅确保其不会一直阻塞后续资产，不声称该资产已自动修复。若要自动完成这类资产，需要可证明的自动识别结果身份及兼容方案；不得猜测或改写人工事实。任务仍为 VALIDATION PENDING；用户反馈浏览器中已恢复但未逐项说明覆盖，真实模型、规模性能及任务卡推荐 DS-H 工程审核仍未验证。

用户授权提交并推送当前改动；已知旧人工细节资产仍可能待处理，验证限制不因提交而关闭。
