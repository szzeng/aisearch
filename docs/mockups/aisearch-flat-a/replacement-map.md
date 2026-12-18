# 图标平替清单

设计核对基线 f7c18b3；实施前复扫最新 HEAD。五页 index、search、persons、places、map。

| 原位置 | 原图标 | 新资源 | 约束 |
|---|---|---|---|
| styles.css .app-brand::before | ▧ | brand/logo-light.svg / logo-dark.svg | 保留原 32px 与窄屏尺寸及版本 |
| 五页 favicon | data:, | brand/favicon-light.svg / favicon-dark.svg | 主题匹配或单一高对比兜底 |
| photos | ▦ | photos | 相册 |
| memories | ◷ | memories | 回忆 |
| favorites | ☆ | heart | 侧栏固定空心 |
| photo-collections | ▤ | collections | 合集 |
| persons | ♙ | person | 人物 |
| places | ⌖ | place | 地点 |
| map | ⌖ | map | 地图相册 |
| management | ⚙ | library | 图库管理 |
| favorites-ui.js / photo-info.js / photo-info.css | 星／爱心 | heart / heart-filled | 真实状态、aria、颜色、加载及失败 |
| photo-info.js | 放大镜 | search | 找相似照片 |
| photo-info.css | ▣+ | collection-add | 加入合集 |
| photo-info.js / app.js / search.html | × / − / + / ← / → | close / minus / plus / arrow-left / arrow-right | 保留原功能及文字 |
| photo-info.js | ▶ | play | 视频时长、Live、缩略图标记 |
| search-history.js | ◷ / × | history / close | 保留历史与删除行为 |
| map.html | ⚙ / ⌖ | settings / locate | 地图设置、定位 |
| index.html | ⌁ / ⌘ | cache / index | 维护分组 |
| styles.css | ▸ / ▾ | chevron-right / chevron-down | 指南展开收起 |
| app.js / persons-albums.js | ✓ / ← | check / arrow-left | 现有状态及返回 |

仅平替已有视觉图标；纯文字按钮、原生表单、数学符号、面包屑文本、地图供应商控件不改造。
