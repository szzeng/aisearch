# P4-VIDEO-VIEWER-STARTUP-A 执行记录

状态：IMPLEMENTED / VALIDATION PENDING。基线 `7f7557d67652aa99b366f36baa5681732d11f700`；未提交或推送。

已知视频立即设置当前资产的 thumbnail poster 和 original，保持 metadata 预加载、不自动播放；详情仍为权威，类型不一致时释放视频并切换照片或反向切换，详情确认视频不重复赋值。未知类型先等待已有详情再确定加载哪个资源，详情失败时回退原照片 preview，避免已知或成功识别的视频发无效 preview。搜索、时间轴、主页列表、地图、合集、地点及人物入口在已有类型时传递，切图沿用当前数据；不获取相邻视频资源。相关脚本缓存版本已更新。未知类型照片需等待详情后启动预览，详情失败会回退；这是避免误请求视频 preview 的取舍。

验证：` .venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_resource_lifecycle.py tests/unit/test_search_person_album_link_ui.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_p4_ui_timeline_core.py tests/unit/test_photo_window.py tests/unit/test_search_text_mode_ui.py tests/unit/test_p4_place_unified_ui.py tests/unit/test_p4_search_nl_ui.py --basetemp=.pytest-tmp\video-final --junitxml=test-results\video-final.xml --tb=short`：106 passed，退出 0。7 个改动 JS 的 `node --check` 和 `git diff --check` 通过。保留中间 JUnit：首次 6 项搜索/人物失败在原基线复现，补充缺失的时间、DOM 夹具后关闭；扩大运行 4 项旧断言/夹具失败均在原基线复现，已按现行页面位置、加载路径和状态文案更新并复跑。两项版本断言因本任务缓存版本变化更新；保留加载数量、列表及交互断言。

用户自行做浏览器及 Windows 实机检查。H.264/H.265、连续切换、磁盘读取、封面与播放等待、原视频编码支持和优化前后时间对照尚未测量；不能声称改善幅度。建议相同文件、环境和缓存条件下分别用基线及改动版本打开，从点击打开记录 loadedmetadata、loadeddata，点击播放记录 playing，相对前者开启动作和后者播放动作区分资源准备与解码等待。用户可使用浏览器开发者工具临时记录事件，不添加生产日志。独立完整受影响面工程审查待完成。本任务未访问真实图库，不跑全仓，不扩展播放器架构。

用户续测反馈：使用最新源码重启后，H.264 与 H.265 均在点击播放前出现转圈。转圈持续时间、封面及播放结果、入口仍待明确；未进行实际事件计时，不推断是解码或服务故障。
补充：用户确认从首页相册／时间轴打开时转圈约 1 秒，封面可见，点击后可以正常播放；这是用户的粗略观察，未做前后配对计时或记录媒体事件，不能断定瓶颈及本次提速效果。
用户进一步确认：所有入口打开视频均出现同样约 1 秒转圈的现象；封面可见且点击后可正常播放。
续查：用户希望继续减少约 1 秒等待。已核对已知视频立即设置原视频地址，仍使用 metadata；当前没有用户设备的媒体事件或请求时间数据，不能判定瓶颈，也未引入 auto、预读相邻视频或播放器改造。本机 PATH 无 ffmpeg/ffprobe，未能执行此前计划的合成视频检查；仍需用户浏览器采集媒体事件。
用户提供一次浏览器事件样本（控制台监听器重复安装，重复行不当作多次样本）：loadstart→loadedmetadata 约 61–62ms、loadeddata 约 61–62ms；play→playing 约 0–1ms，play 发生在 loadstart 后约 2188ms。该样本说明媒体数据在点击前已就绪，不能证明首帧实际绘制时刻，也没有测量从点击打开到 loadstart、圆圈视觉持续时间、或基线对照；无法确认圆圈来源或加速收益。查看器使用原生 video controls、metadata 预加载；继续保持策略，不掩盖等待或擅自扩大方案。

播放前显示当前帧尝试：用户要求在缩略图后显示浏览器已准备的帧。当前视频数据可用时移除 poster，搜索命中等待 seeked 并检查当前帧状态；错误恢复缩略图，切图及类型纠正清除监听并阻止旧回调。保留 metadata 预加载、不自动播放、不预取相邻视频。浏览器是否在移除 poster 后显示帧、是否清晰和转圈效果均待用户验收，未能自动检测原生控件是否继续显示黑屏或旧画面；不保证所有视频/浏览器成功。定向命令 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_resource_lifecycle.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_search_person_album_link_ui.py --basetemp=.pytest-tmp\video-frame-final --junitxml=test-results\video-frame-final.xml --tb=short`：39 passed，退出 0；Node 和 diff-check 通过。用户需重启并确认使用最新资源；独立审查和实机验收待完成。

用户实测此前“移除 poster”方案产生黑屏，因此该方案未通过验收。修复改为保留缩略图，视频当前帧可用且定位完成时，以浏览器内存画布按最长边至多 1280px 绘制并编码为临时 poster；只有编码成功才替换，失败保留缩略图，成功后不重复绘制。此步骤无磁盘文件，但会有一次画布编码及内存开销；失败后可能由就绪事件重试。切图与关闭释放 poster，旧回调不得修改新视频。用户进一步观察直接将视频拖入浏览器会立即自动播放且无转圈；该浏览器视频页面与应用内嵌控件流程不同，不能据此确定圆圈原因。保持不自动播放。修复定向：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_resource_lifecycle.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_search_person_album_link_ui.py --basetemp=.pytest-tmp\video-frame-fix --junitxml=test-results\video-frame-fix.xml --tb=short` 39 passed，退出 0；Node 和 diff-check 通过。实际是否黑屏、画质、首帧内容及时间成本仍待用户浏览器复测；不得声称已验证。

用户复测反馈：内存画布方案仍然转圈、黑屏；因此该方案未通过验收。已撤回两次播放前取帧尝试，恢复原缩略图 poster 与原视频播放逻辑，并更新共享脚本版本以避免旧缓存。原因仍未证实，可能涉及视频画面本身或浏览器显示行为，不能凭当前数据下结论。撤回后定向 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_resource_lifecycle.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_search_person_album_link_ui.py --basetemp=.pytest-tmp\video-frame-revert --junitxml=test-results\video-frame-revert.xml --tb=short` 39 passed、退出 0；Node 和 diff-check 通过。恢复后真实浏览器与播放仍待用户复测，高清封面尚未解决。

## 用户授权的自动播放试验
用户要求尝试直接播放，替代先前本任务不自动播放的限定。公共查看器为当前视频设置 poster/original 后调用一次 `play()`；已知类型直接尝试，未知类型在详情确定视频后尝试。浏览器以 NotAllowedError 拒绝时保留封面与原生控件并提示点击播放，不静音或预取相邻视频；切图、关闭及详情纠正继续暂停并释放，搜索命中仍在 metadata 时定位。自动播放是否允许（特别是异步详情或翻图）、声音、画面与转圈均待用户实际浏览器验收。

定向 `.venv\Scripts\python.exe -m pytest -q tests/unit/test_photo_view_info_ui.py tests/unit/test_photo_resource_lifecycle.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_search_person_album_link_ui.py --basetemp=.pytest-tmp\video-autoplay-final --junitxml=test-results\video-autoplay-final.xml --tb=short`：39 passed，退出 0。首次 `test-results/video-autoplay.xml` 的一项失败是测试变量重名导致 JS 语法错误，已修复并全组复跑通过。Node 语法和 diff-check 通过。未运行全仓、未访问真实图库，未提交推送；独立工程审查仍待完成。

用户验收反馈：自动播放试验版本“播放很迅速”，选择保留并明确授权提交和推送；未逐项确认编码、入口、声音及浏览器阻止场景，未提供配对时间数据。独立工程审查仍待完成，不标记完整 PASS。
