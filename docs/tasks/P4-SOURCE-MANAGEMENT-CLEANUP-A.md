# P4-SOURCE-MANAGEMENT-CLEANUP-A

状态：IMPLEMENTED / USER VALIDATION PENDING。按用户要求移除图库来源标题下的说明和“查看全部图库照片”按钮，保留图库来源及建库、同步等功能；用户自行验证，不执行测试或浏览器验收。

## 性能设计

- 链路与风险：局部移除文案与导航按钮，不修改建库、同步或列表请求；避免遗留不存在元素的事件绑定造成页面初始化失败。
- 做法与边界：删除对应 HTML、绑定及过时的元素断言，沿用现有预算，无额外工作或容量承诺。
- 验证与停止：按用户要求不运行测试、静态检查或浏览器验收，由用户自行验证；未验内容保持 PENDING。

报告：[P4-SOURCE-MANAGEMENT-CLEANUP-A](../reports/P4-SOURCE-MANAGEMENT-CLEANUP-A.md)。
