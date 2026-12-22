# Photo Search

Photo Search 是 Windows 本地个人照片搜索与整理工具。用中文描述画面、查找图片里的文字或使用一张图片查相似照片，也可以按时间、人物和地点浏览自己的照片与视频。

目标版本 **0.8.5 Personal Beta**（发布验收进行中），定位为源码预发布；工作区 Catalog Schema **52**，API **v1**。Windows 0.8.5 实包验收状态见[发布报告](docs/reports/P4-RELEASE-085.md)。

## 主要功能

- **搜索**：中文自然语言、文件名与 OCR 文字、以图搜图；支持按可用条件筛选、选择地点和搜索历史。
- **浏览**：照片、MP4 视频和 Live Photo；时间轴、随机浏览、回忆及连续照片时间轴；统一查看器支持图片与视频。
- **整理**：人物和地点相册、地图相册、收藏、普通合集和智能合集。
- **导出**：搜索和相册中可选择最多 500 项原始照片或视频，支持通过 Windows 原生目录选择窗口导出到文件夹、恢复未完成任务，也可下载 ZIP。
- **界面**：浅色、暗色和跟随系统外观，平面图标与自适应页面。
- **图库维护**：增量建库、模型管理、失效照片和视频的检查与维护。

数据与索引保存在本机；语义搜索、文字识别和人物识别分别需要准备相应模型。地图统一使用百度地图，需要联网并配置自己的百度 AK；百度自动坐标准备会向百度发送待处理照片的 GPS 坐标。详见[数据、模型与地图服务准备](docs/data-and-model-setup.md)。

## 安装与启动（Windows 源码版）

先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，在仓库根目录的 PowerShell 中执行。项目要求 **Python 3.12.10**；依赖缓存、Python 和虚拟环境保存在项目目录内。

```powershell
$env:UV_CACHE_DIR = "$PWD\.uv-cache"
$env:UV_PYTHON_INSTALL_DIR = "$PWD\.tmp\uv-python"
uv sync --locked --python 3.12.10
```

依赖包括 CUDA 版 PyTorch 和 ONNX Runtime，首次安装体积较大。将数据目录替换为自己的路径，并放在安装目录之外；升级时继续使用原有数据目录。

```powershell
uv --cache-dir .uv-cache run photo-search --data-root "D:\path\to\PhotoSearchData"
```

服务默认绑定 `127.0.0.1:8000`。使用启动器本次打印的**一次性会话链接**打开浏览器；不要重复使用旧链接。首次使用在“图库管理”中添加照片来源并开始建库，之后可同步来源变化。

MP4 视频处理需要项目固定版本的 FFmpeg / FFprobe。从 [BtbN 发布页](https://github.com/BtbN/FFmpeg-Builds/releases/tag/autobuild-2026-11-28-13-45) 下载 `ffmpeg-N-129349-g67240ca40f-win64-lgpl-shared.zip`，在项目根目录执行：

```powershell
.\.venv\Scripts\python.exe tools/packaging/prepare_ffmpeg.py <下载的压缩包路径>
```

脚本校验固定 SHA-256 并准备 `runtime/ffmpeg`。该构建使用 LGPL 3，许可随运行文件提供；详情见 `tools/packaging/ffmpeg-runtime.json`。

## 模型、地名包和地图

参照[数据、模型与地图服务准备](docs/data-and-model-setup.md)安装 OCR、Qwen、Face 或可选 Chinese-CLIP 模型，并设置离线地名包和百度地图 AK。模型缺失只限制相应功能；权重不随源码提供，普通搜索和建库不会隐式下载权重。Qwen 需要符合项目要求的 CUDA 环境；Face 权重的上游许可对使用有约束，请先阅读准备指南。新图库的地名包需按指南安装，已有图库不要直接覆盖。

## 基本使用

- **综合搜索**：输入画面描述；识别出的可靠时间、人物和地点条件会显示供确认或取消。语义搜索需要可用模型和索引。
- **按文字找**：查文件名、已归属地点名称和已识别的图片文字；未识别的文字不会命中，OCR 错字不会自动纠正。文字查询中的姓名、地名和年份不会自动转为筛选条件。
- **以图搜图**：上传图片查相似画面，需要可用模型和索引。支持来源等适用筛选，不支持人物或拍摄时间筛选。
- 可从照片、回忆、人物、地点、地图及合集页面浏览，打开查看器查看照片或播放视频；在图库管理中维护来源和模型。
- 时间排序优先使用可信拍摄时间；缺少时按已登记文件创建时间与修改时间的较早有效值显示“推定”。普通日期搜索包含推定时间，可在时间筛选中只选明确拍摄时间。升级后后台分批整理，完成前部分结果仍使用旧规则；不需为此重新扫描原图。详见[统一时间说明](docs/effective-time.md)。

人物和地点的整理操作不提供历史撤销，可通过重新编辑纠错；重要操作确认和系统事务回滚仍保留。

## 升级与数据安全

升级前先停止应用，备份整个数据根，并另行备份原图和模型权重；内置 Catalog 备份不包含原图和模型。升级后的数据库不保证能由旧版打开；需要回退时使用升级前的数据根备份。软件版本与 Catalog Schema 独立，不应通过检出旧源码来降级数据库。图库清理会按当前规则复核失效状态和关联，操作前仍应保留备份。

## 限制与文档

这是个人源码测试版，真实图库、30 万容量、完整 GPU / 最低硬件配置和干净 Windows 主机尚未作为本版本的统一认证结论；不保证特定性能。功能受模型、媒体格式、地点数据和地图服务配置限制。查看 [CHANGELOG](CHANGELOG.md)、[发布报告](docs/reports/P4-RELEASE-085.md)、[开发状态](docs/development-status.md)、[测试说明](docs/testing.md) 和 [GitHub Releases](https://github.com/szzeng/aisearch/releases)。
