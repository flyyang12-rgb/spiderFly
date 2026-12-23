# Python 示例

| 模板 | 适用场景 | 登录态与资源 |
| --- | --- | --- |
| [task_template.py](task_template.py) | 纯标准库 / 纯接口任务，写入本次产物目录，可直接单文件上传 | 无浏览器，最轻最快 |
| [drissionpage_managed_template.py](drissionpage_managed_template.py) | 需 JS 渲染但**不需要持久登录态**的公开网页 | 每次全新匿名目录，退出即销毁 |
| [ego_profile_template.py](ego_profile_template.py) | **需要持久登录态、多店铺账号隔离或人工处理验证码**的后台任务 | 按显示名绑定专用 Ego 分身（缺分身自动静默创建并按平台配头像），跑完自动关窗 |

其他示例：

- [ordinary_ocr_check.py](../sample_scripts/ordinary_ocr_check.py)：生成普通文字图片检查本地 PaddleOCR 推理，模型和依赖需提前准备。[环境与超时验证](../docs/普通OCR与超时退出验证_2026-11-28.md)。

业务规则直接写 Python。上传方式见 [使用说明](../使用说明.md)，错误处理见 [自动修复](../docs/自动修复.md)。
