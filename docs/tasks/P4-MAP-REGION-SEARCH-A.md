# P4-MAP-REGION-SEARCH-A — 百度地图地区搜索

- 日期：2026-12-08（用户任务卡日期 2026-12-07）
- 状态：进行中 / 用户确认搜索定位可用；20 项历史与清空、地图右下角定位按钮已实现（待用户验收）
- 优先级：P2；个人项目小幅 UI 增强
- 用户范围：地区搜索仅 `/map` 百度模式；用户追加的设备当前位置默认应用于 `/map` 的百度与 MapLibre 两种引擎。本轮不得提交、推送或发布。
- 当前依据：仓库缺少本任务卡；原 `development-status.md` 当前任务为 P4-MAP-VIDEO-SORT-A（IMPLEMENTED / ACCEPTANCE PARTIAL）。按缺卡规则复核后，根据用户提供内容建立本卡。原任务记录保留。

## 目标与范围

在百度地图右上角提供独立地区搜索框，支持省市、区县、街道、景点和具体地点；新打开地图时优先定位设备当前位置，用户拒绝或不可用时沿用现有默认视野，照片详情返回继续恢复原地图视野。输入使用百度 JSAPI 4.0 `BMap.Autocomplete` 联想建议，官方 `onConfirm` 接收选择，并读取 `item.value.location` 定位；按结果层级设定缩放。不得用 LocalSearch 绘制 POI 标记。MapLibre 隐藏该控件；窄屏适配，不影响左上地图类型切换或顶部照片搜索框。

本轮用户追加：新打开 `/map` 时默认优先定位设备当前位置；百度搜索框增加最近 20 条历史和清空选项；地图右下角增加当前位置按钮。照片详情返回保留返回视野。

只允许改 `src/photo_search/web/map.html`、`map.css`、`map.js` 及新增 `tests/unit/test_baidu_map_region_search.py`，并更新对应资源缓存版本。不得改后端、数据库/GPS、坐标转换服务、照片查询/聚合或其他页面。

## 坐标修正（持续处理中）

页面 `map-config.js` 将 `BMap.coordType` 设为 `BMAP_COORD_WGS84`。百度 JSAPI 指南说明百度接口默认输入/输出使用 BD-09，而 `coordType` 指定引擎输入模式；国内 Autocomplete 结果直接按 WGS84 输入会产生向东偏移。用户已明确授权：仅在国内搜索结果的同步 `centerAndZoom` 调用期间临时设为 `BMAP_COORD_BD09`，调用后立即恢复原值；海外结果保持 WGS84 输入。此改动限 `map.js` 搜索回调，不改启动配置或照片坐标链路。

用户已在真实相册中实测并反馈搜索结果定位存在偏差，怀疑坐标系不匹配。结合官方文档未明确 `Autocomplete.location` 与全局输入模式的转换关系，此前暂时停用错误坐标的地图移动。用户明确要求继续实现搜索后地图移动并边做边修；后续用户授权在国内搜索结果 `centerAndZoom` 同步调用时短暂设为 `BMAP_COORD_BD09`，随后恢复 WGS84。用户确认定位已可用。没有采用逆转换或更改启动时全局模式、GPS、数据库、地图照片坐标或 bbox 合同。

官方参考：
- [百度地图 JSAPI 4.0 坐标系](https://lbsyun.baidu.com/docs/jsapi?title=jsapi4%2Fguide%2Fconcept%2Fcoord)
- [百度地图 JSAPI 4.0 地点检索/Autocomplete](https://lbsyun.baidu.com/docs/jsapi?title=jsapi4%2Fquickstart%2Fsearch)
- [JSAPI 4.0 类参考：Autocomplete](https://lbsyun.baidu.com/cms/jsapi/class/jsapi_reference.html)

## 实施与不变量

- 每页至多一个 Autocomplete；不设 `location: map`，不限制城市；无效坐标提示用户选更具体地点，不改变相机。
- 回调须绑定当前地图世代；旧地图回调不能覆盖新状态；地图销毁/离开时调用 `dispose()` 并解除本页事件，重新初始化不重复绑定。
- JSAPI 4.0 快速指南的 `onConfirm` 示例将回调参数作为选中 item 直接传入；兼容该结构及旧事件包装 `{item}`，均从 `item.value.location` 取坐标。
- 搜索选择后的地图移动会按国内/海外结果选择输入模式：国内结果只在同步 centerAndZoom 调用期间临时使用 `BMAP_COORD_BD09` 并恢复之前的 `BMap.coordType`；海外结果保持 WGS84。此临时模式切换经用户明确授权。不得使用未经支持的 BD09→WGS84 逆转换，不改 GPS、bbox 或查询合同。
- 保持现有照片 GPS、聚合、网格成员、`member_version`、48 张分页、拍摄时间排序和地图返回状态。

## 必读依据

- `个人图片搜索系统_V3.0_开发主架构.md`：§4.5、§11.2、§12（沿用当前双地图坐标卡范围）
- `个人图片搜索系统_V3.1_Codex_DeepSeek_开发执行策略.md`：§2.4、§3.2、§3.4、§4.2、§11
- 当前实现：`map-config.js`、`map.js`、`baidu-map-engine.js`；对应百度地图引擎/SDK 加载测试与地图 API 合同。

## 性能设计（PERF-BOUNDED）

- 链路与风险：用户输入请求百度联想；设备定位取得的 WGS84 坐标复用地图输入模式；地区搜索定位复用当前地图事件刷新链，不增加照片查询链路。
- 做法与边界：最多一个 Autocomplete 实例；搜索历史仅本地 localStorage 保存最多 20 条明确选中的候选，可整体清除，不增加后台任务、轮询、SQL、整库扫描或后端坐标存储；维持照片范围与分页合同。当前位置按钮复用设备定位和地图事件链。
- 验证与边界：用户随后允许定向测试，Junit 13/13；首轮发现缺失坐标被转成零点，修复后重跑通过。Node 语法、diff 检查通过；最后纯文案修改后按用户要求不再追加验证。历史选择/清空、定位按钮及窄屏/引擎切换由用户实际相册验收；不新增规模性能结论。

## 验证计划（解阻后）

```powershell
pytest -q tests/unit/test_baidu_map_region_search.py tests/unit/test_baidu_map_engine.py tests/unit/test_baidu_sdk_loader.py --basetemp=.pytest-tmp/P4-MAP-REGION-SEARCH-A --junitxml=test-results/P4-MAP-REGION-SEARCH-A.xml
node --check src/photo_search/web/map.js
git diff --check
```

实际浏览器：内置浏览器连接 `127.0.0.1` 真实应用与项目隔离合成数据；依 AGENTS.md 使用新鲜单次会话链接并确认认证 API。验证北京、杭州、区县、具体地点、跨市搜索定位及照片列表联动、窄屏和引擎切换。本机仅发现 `127.0.0.1:8000` 现有服务，未确认其是否绑定隔离合成图库，故未打开以免访问真实图库；未读取地图 Key 状态或向百度发请求。用户已确认国内搜索位置正确；历史、清空、当前位置按钮及响应式表现待用户实测。

## 当前执行结果与交付

搜索结果按地区粒度缩放并移动；国内使用临时 BD-09 输入模式并立即恢复，海外保持 WGS-84，搜索位置已由用户确认。新打开地图默认请求设备当前位置，照片详情返回保留视野。最近 20 条搜索历史、清空选项、右下角当前位置按钮已实现。列表标题移除排序回退说明但保留原排序行为。定向 JUnit 13/13 通过；Node 语法与 diff-check 在最后文案修改前通过。历史/清空/定位按钮浏览器验收待用户完成。未访问真实图库；代码已提交并推送，未发布。历史/清空及定位按钮的浏览器验收仍待用户完成。

