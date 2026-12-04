# 数据、模型与地图服务准备

以下命令在仓库根目录 PowerShell 中运行。先按 [README](../README.md#安装与启动windows-源码版) 安装依赖，将 `D:\path\to\PhotoSearchData` 换成你的应用数据目录；目录应在安装目录之外。不要把个人照片、数据库、索引、Key 或模型权重提交到 Git。

## 模型

无需所有模型才能启动：模型缺失会限制对应功能。下载不发生在普通搜索或建库过程中；使用下面的显式准备命令时按提示确认。所有模型写入所选数据目录，不写入源码目录。

```powershell
uv --cache-dir .uv-cache run photo-search models status --data-root "D:\path\to\PhotoSearchData"
uv --cache-dir .uv-cache run photo-search models prepare --component ocr --data-root "D:\path\to\PhotoSearchData"
uv --cache-dir .uv-cache run photo-search models prepare --component qwen --data-root "D:\path\to\PhotoSearchData"
uv --cache-dir .uv-cache run photo-search models prepare --component face --data-root "D:\path\to\PhotoSearchData"
```

- **OCR**：从已安装的 `rapidocr-onnxruntime` 依赖中复制并校验固定资源；供图片文字识别使用。
- **Qwen**：用于语义和以图搜图；按确认提示从 [Qwen3-VL-Embedding-2B](https://huggingface.co/Qwen/Qwen3-VL-Embedding-2B) 下载固定版本，约 4.3 GB，临时校验复制还需额外空间；需要符合项目要求的 CUDA 环境。安装模型后仍需构建/选择语义索引；见 [README 模型配置](../README.md#semantic-providers-p4-embedding-arch)。
- **Face**：用于人物识别；阅读 [InsightFace 模型许可](https://github.com/deepinsight/insightface/tree/master/model_zoo)，确认后可指定本地 `buffalo_l.zip`，或从[官方地址](https://github.com/deepinsight/insightface/releases/download/model-zoo/buffalo_l.zip)下载。该预训练模型标注为非商业研究用途；项目不提供权重。
- **Chinese-CLIP** 是可选替代模型：上游 [Chinese-CLIP](https://huggingface.co/OFA-Sys/chinese-clip-vit-base-patch16) 权重需要按项目固定清单处理为 ONNX 并校验，不能直接拿任意版本替代；处理工具及校验清单见 `tools/prepare_models/`。

## 离线地名包

仓库中的 `resources/place-datasets/geonames-asia-cities500-v1-cn-c3c03b41ffe4cbe3` 是加工后的亚洲地名与中国行政区数据。源码版不会从仓库自动安装。**仅在全新、尚无地点包或地点数据的应用数据目录中**，可在首次启动前将该目录复制到数据根的 `places/datasets/`：

```powershell
$dataRoot = "D:\path\to\PhotoSearchData"
$datasetsDir = Join-Path $dataRoot "places\datasets"
if (Test-Path -LiteralPath $datasetsDir) { throw "地点包目录已存在，请先检查现有图库，不要覆盖" }
New-Item -ItemType Directory -Path $datasetsDir -Force | Out-Null
Copy-Item -LiteralPath "resources/place-datasets/geonames-asia-cities500-v1-cn-c3c03b41ffe4cbe3" -Destination $datasetsDir -Recurse
uv --cache-dir .uv-cache run photo-search --data-root $dataRoot
```

应用首次打开图库时会校验并尝试恢复唯一数据包；可在服务启动后查看地点包状态。包的 manifest 引用了历史前驱，因此在全新数据根直接使用普通 `manage_dataset.py import --activate` 会遇到外键错误。**已有图库不要按上述复制，也不要直接替换或激活数据包**；升级方式需要根据已有地名包及状态另行验证。此包不覆盖全球所有地点，源数据和边界存在缺失或变化。

GeoNames 片段来自 [GeoNames](https://www.geonames.org/)，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 提供；项目对原始数据做了地域筛选、格式转换和别名处理。中国行政区数据来自 © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)，经 [Geofabrik 中国快照](https://download.geofabrik.de/asia/china.html) 提取、过滤并转换，按 [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) 提供。具体来源、快照、哈希、处理记录与原有署名分别保存在包内 `manifest.json`、`LICENSE.txt` 和 `cn-admin/` 下；构建脚本在 `tools/places/`。两种来源的复合包公开再分发适用范围及署名位置的最终核准仍待完成，不把本说明称为已完成法律审核。

## 地图服务

地图页可选择 MapLibre（天地图）或百度地图；底图服务及 Key 需要按页面提示自行配置，Key 不写入仓库。百度 AK 见[官方申请入口](https://lbsyun.baidu.com/apiconsole/key)，天地图 Key 见[天地图开放平台](https://console.tianditu.gov.cn/)。外部地图服务会收到地图请求；使用百度地图的自动坐标准备时，待处理照片的 GPS 坐标会发送给百度，具体行为和已知限制见[双地图报告](reports/P4-MAP-DUAL-ENGINE-COORDINATES-A.md)。无可用 Key 时地图底图不可用，页面可回退至照片列表。
