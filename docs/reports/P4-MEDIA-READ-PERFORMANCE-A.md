# P4-MEDIA-READ-PERFORMANCE-A 实施报告

状态：IMPLEMENTED / VALIDATION PENDING（用户浏览器、真实使用及退出验收待完成）；基线 `990ce50`。

## 实施

- 照片缩略图热请求复用已读 SHA 和媒体分类，保留统一状态判定，生成后重新读取状态；缓存文件判断由两次文件元数据检查减少为一次。已生成的缩略图、视频封面、人脸裁剪图 HEAD 通过文件大小返回长度，304 继续在读取内容之前返回。视频身份、帧身份、边框和失败处理沿用原逻辑。
- Live Photo 在数据库事实不构成有效配对候选时跳过原图检查；候选资产仍按原顺序逐个检查所有副本。数据库读取使用现有受控线程池，结束后沿用独立文件探测线程，避免慢文件占住 Catalog worker。一次仍最多 100 个 ID。
- 查看器底部缩略图和以图搜图查询图补充 `verify_original=0`。其余检查过的相册、搜索、人物、地图、地点、回忆和合集消费者已有机制。原图未验证时不声称可用；原图播放、缺失产物生成等仍执行原有校验。
- 查看器大图及缩放未修改；现有切换/退出含请求取消、迟到响应拒绝、ObjectURL 释放和视频清理，未发现需要本卡重构的问题。按需生成已有受控 single-flight。照片及人脸路由仍有既存同步数据库/文件检查，尚未取得足够证据证明值得安全迁移，未声称全媒体事件循环阻塞已消除。

## 性能观察

100 个无配对合成资产、1000 次，模拟文件探测：基线 100000 次探测、26.15 ms；当前 0 次、8.90 ms。对照仅是内存诊断、探测为桩，非真实磁盘或端到端延迟，不能推导真实加速或容量保证。原始数据 `test-results/P4-MEDIA-READ-PERFORMANCE-A/live-diagnostic.json`。缩略图 HEAD 和视频封面 HEAD/304 定向断言验证不读取产物内容；304 本来已避免完整读取，不作为新增收益。人脸 HEAD 语义有现有集成测试，未对其读取次数单独计量。

## 验证

- 隔离合成夹具：`tests/integration/test_api_files.py test_live_photo_discovery.py test_catalog_media.py test_p3_face_thumbnail.py test_p4_video_media.py` 及 `tests/unit/test_media_cache.py test_media_generation_singleflight.py test_live_photo_candidates.py test_shutdown_stream.py`：134 项通过，退出 0，`affected.xml`。
- 最终线程修正后 Live Photo、以图搜图、查看器及相关前端、缓存组合 157 项通过，退出 0，`followup.xml`；最终视频及关键边界组合 27 项通过，退出 0，`final.xml`。三组有重叠，不相加；JUnit 位于 `test-results/P4-MEDIA-READ-PERFORMANCE-A/`。使用 Python 3.12.10、项目本地 pytest 临时目录。
- 运行受影响 Python 文件 Ruff、两个 JavaScript 的 `node --check` 和 `git diff --check`，均通过。无依赖、迁移、环境变更，受影响面可界定，未触发完整回归。
- 独立 `gpt-6.2-sol / low` 受影响面复核发现过期配对、生成后重新读取、遗漏消费者及共享 worker 占用问题，均已修复并复看无剩余代码阻断；复核未自行运行测试。最后新增视频封面 HEAD 验证 27 项组合通过。

## 待用户验收

使用实际应用检查普通相册快速滚动、人物及待整理人脸、查看器连续切换及大图效果、视频封面和 Live Photo、建库期间浏览、Ctrl+C 退出。未访问真实图库，真实磁盘耗时、争用、浏览器和退出体验未确认；不声明 30 万容量或发行验收通过。无需发布包测试。未经授权不提交、推送或发布。
