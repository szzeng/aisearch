# 地点相册查看后返回

已修复同一地点查看器历史事件导致时间轴重建：同地点已挂载时保留列表，其他地点及列表导航沿用原有恢复流程。更新页面脚本缓存版本。

验证：`.venv\Scripts\python.exe -m pytest -q tests/unit/test_p4_ui2_place_album_nav_a.py tests/unit/test_photo_view_info_ui.py --junitxml=test-results/p4-place-viewer-return-a.xml`，18 项通过；覆盖查看器历史往返无重建和地点列表后退前进。Node 语法及 diff-check 通过。用户自行浏览器验证后反馈可以，具体覆盖未逐项说明；窄屏未确认。独立有界复核待完成；未访问真实图库，不新增规模性能结论。
