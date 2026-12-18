# PhotoSearch A 方案设计资源

本目录是用户确认的原位平替素材，不是运行时补丁。图形与原设计包一致；25 个独立 SVG 和 sprite、双主题 Logo/favicon、app-icon.svg、主题色与映射见本目录。浏览 preview.html 查看双主题设计示意；非真实产品截图。

集成选一条主路径：本地 sprite 或同源共享内联 SVG，保留 currentColor、控件原尺寸、可访问名称、状态及交互。勿引入 CDN/外部字体/新依赖。普通 img 不继承 currentColor。

原下载包另有 PNG 和多尺寸 Windows ICO，本仓库以 SVG 为权威源；这些二进制派生资源未提交。若接入 Windows 图标，使用原包 ICO 或由 app-icon.svg 导出并验证，不把设计源当作实际发布结果。任务卡：[P4-UI-FLAT-ICON-THEME-A](../../tasks/P4-UI-FLAT-ICON-THEME-A.md)。
