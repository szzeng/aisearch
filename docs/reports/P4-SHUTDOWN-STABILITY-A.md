# P4-SHUTDOWN-STABILITY-A 执行报告

状态：IMPLEMENTATION PARTIAL / VALIDATION PENDING，尚不能认定实际卡顿已解决或任务 PASS。

## 发现与修改

修复前隔离线程探针：同一媒体的后续请求在前一个生成器被人为挂住时持续等待；代码中的条件变量和并发信号量此前均无退出通知。该缺陷可造成排队堆积，但未证实是用户真实卡顿的根因，也未建立真实浏览的修复前后耗时对照。

启动入口收到第一次退出信号即设置上下文退出事件；重复信号不强制跳过关闭。公共媒体生成在等待同键或双并发名额时每 100ms 检查事件，已开始的生成继续安全结束，清理连接、名额和 single-flight 状态。请求取消仍等待实际生成线程，避免将 Task 取消误认为线程已停止。地点封面预热共用事件，拒绝继续派发并抑制正常退出取消日志。超过 5 秒仍未退出时由短生命周期诊断线程报告 HTTP 任务数及可能仍被持有的资源；日志不列原图路径。

未设置 Uvicorn 优雅退出超时：其超时取消 HTTP task 后并不会等待后台线程完成，而现有其他读取/写入路径及 lease 所有权尚未全部建立相应屏障；直接设置可能提前关闭仍被使用的资源。这个安全缺口和对慢 I/O、同步事件循环操作的排查仍需完成，不把诊断日志当作超时解决方案。正常路径每个媒体任务仅增加事件检查；等待时以 100ms 为间隔检查，未测真实图库性能。

## 验证

- Python 3.12 项目环境，`pytest -q tests/unit/test_media_generation_singleflight.py tests/unit/test_place_cover_warmer.py tests/unit/test_p4_build_stability_a2_lifecycle.py tests/unit/test_media_cache.py tests/integration/test_api_files.py tests/integration/test_p4_video_media.py tests/integration/test_p4_person_write_worker.py --junitxml=test-results/shutdown-final.xml`：70 passed，exit 0。
- `pytest -q tests/unit/test_shutdown_server.py --junitxml=test-results/shutdown-server.xml`：1 passed，exit 0。覆盖重复信号和已设置停止事件的启动入口。
- 初次 JUnit `shutdown-initial.xml`：10 passed、1 failed，原因是地点预热测试替身未接收新 stop 参数；已更新替身并在最终组合重跑通过，未删减断言。
- Windows 实际 `python -m photo_search`、项目本地隔离空数据根：连续启动两次，以独立进程组发送 CTRL_BREAK_EVENT，实际等待子进程退出，0.22/0.25 秒；日志均包含完整生命周期关闭。退出码均为 3（Windows CTRL_BREAK 信号），非 Ctrl+C 和非正常退出码，不能替代真实 Ctrl+C 测试。重启成功表明这两次空闲试验未遗留阻塞图库锁。
- Ruff、Python 编译、`git diff --check` 通过。未访问用户真实图库，无依赖或 schema 变动。

## 尚待完成

用户真实 Ctrl+C、时间轴/随机/人物/地点加载、预览/原图/视频/Live 传输、后台建库及数据写入时的真实进程退出与立即重启；慢 I/O、事件循环阻塞、浏览断开后的资源所有权与全部后台关闭顺序；前端公共资源释放核查；性能和完整受影响面独立 DS-H 审查均 PENDING。现有写入 worker 的测试通过不等于真实进程写入时退出验收。未确认异常底层 I/O 下进程退出上限，也不保证日志一定能在主线程被原生代码长期阻塞时启动。建议后续先补全生命周期所有权及故障注入，再评估安全的 Uvicorn 超时，避免提前释放 lease。

## 2026-12-17 继续排查与修复

用户实际复现提供关键证据：`Shutting down` 后，5 秒诊断显示 0 HTTP tasks、0 connections，主线程停在 Windows asyncio 事件循环等待；定位到 Uvicorn 末尾等待监听器 `wait_closed()`，而不是证实媒体生成是此例根因。后续用户复测显示监听器 transport count=7，Uvicorn 已无任务和连接；绕过该监听器等待后应用正常进入并完成 lifespan shutdown。计数未归零的底层具体原因未证实。

Windows 启动器保留 Uvicorn 对活动连接及任务的等待；仅两者均为空且 `wait_closed()` 等待 1 秒仍未完成时报告 transport 计数并继续应用关闭。只限制监听器等待，不设置可能提前取消写入/线程的全局请求超时。处理 Uvicorn 在关闭成功后重放 SIGINT 导致的 `KeyboardInterrupt`：只在确认 shutdown 成功且捕获 SIGINT 时消除重放堆栈，其他中断仍抛出。诊断提供阶段、请求/连接数量及不含路径的主线程函数栈。

独立检查发现原图、视频及 Live 共用流的 `open` / `seek` 在事件循环同步执行；现移到线程，慢速 open/read 取消时等待线程完成后再关闭句柄。合成慢打开和读取测试覆盖事件循环可运行及句柄所有权。共享时间轴/照片窗口的 suspend/dispose 会 abort 请求，查看器关闭会 abort 请求并释放视频和图片；静态核查未发现需在本任务修改的公共前端缺口，真实浏览覆盖依用户验收。后台 worker 复核发现已有逐项 3–5 秒超时与延迟释放机制；保留现有所有权和恢复路径，不假称验证了全部组合。

验证：`pytest -q tests/unit/test_shutdown_stream.py tests/unit/test_shutdown_server.py tests/unit/test_media_generation_singleflight.py tests/unit/test_place_cover_warmer.py tests/unit/test_p4_build_stability_a2_lifecycle.py tests/unit/test_media_cache.py tests/integration/test_api_files.py tests/integration/test_p4_video_media.py tests/integration/test_p4_person_write_worker.py --junitxml=test-results/shutdown-final-r2.xml` 75 passed、exit 0；随后仅改变重放 SIGINT 处理及相关测试，`pytest -q tests/unit/test_shutdown_server.py tests/unit/test_shutdown_stream.py --junitxml=test-results/shutdown-listener-r2.xml` 7 passed、exit 0（有重叠，组合证据）。包含监听器卡住且活动连接/任务仍在时不得跳过、取消慢 I/O、写入线程保持 lease 和真实子进程中的已接受写入完成。Ruff 和 diff-check 通过。Windows 隔离空服务进程 CTRL_BREAK 再次连续退出两次并重启，0.19/0.23 秒、信号码 3；不代表真实图库性能。

用户确认原来卡住的浏览场景现可完成退出；其当次日志在关闭完成后仍出现重放 SIGINT 堆栈，针对该堆栈的最新修复已通过定向测试，等待用户复测。完整页面/后台运行组合、异常 I/O、重复启停的用户实测和 DS-H 全受影响面独立审查仍待完成；暂不标 PASS。无真实图库自动访问、无提交推送。

用户随后反馈最新退出及立即重启“OK了”，未逐项说明场景覆盖。随后收紧关闭成功判定，只有 lifespan 未失败时才屏蔽重放 SIGINT；同一组 shutdown/stream 定向测试 `test-results/shutdown-listener-r3.xml` 9 passed、exit 0，覆盖关闭失败不得视为成功。Ruff、diff-check 通过。

## 独立 Sol low 复核及修复

按用户要求由独立 Sol low 复核，发现 ASGI 2.3 浏览器断开时慢文件打开可能失去关闭责任，以及发送中断时流迭代器未及时关闭。现对文件流的打开、读取和关闭保留线程所有权，并在流响应结束时显式关闭迭代器；不新增依赖或通用生命周期框架。复看还指出关闭过程中连续取消可能被吞，已修并增加测试；同一复核者再次复看确认上述问题关闭，未发现该修复的其他确定缺陷。

受影响组合 JUnit `test-results/shutdown-review-final.xml` 81/81；随后只修改流关闭取消传播，定向 `test-results/shutdown-review-fix-r2.xml` 5/5（有重叠），实际退出码均 0。包含 ASGI 2.3 慢打开/发送中断和关闭时重复取消。用户确认原先退出和重启 OK；该反馈先于最终文件流修复，未逐项覆盖所有场景。此次独立 Sol low 不等同任务原要求的 DS-H 全受影响面工程审查；后台组合等未验边界仍保留。

用户随后反馈“我实测可以了”，接受独立 Sol low 复核替代原定 DS-H，并授权提交推送；实测覆盖未逐项说明。状态 IMPLEMENTED / USER CHECKED，未逐项验证的后台组合及异常 I/O 不追认通过。
