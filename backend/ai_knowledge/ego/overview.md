# Ego Lite：持久登录态与多店铺分身规范
工具：ego
接入状态：宿主机原生 Python 方案（需 Windows 交互桌面会话与运行中的 Ego Lite；不走 WSL 沙箱，不支持 AI `test_collection` 试跑与自动修复）
主题：店铺管理、Ego 账号、任务绑定、Ego 分身、持久登录态、多店铺隔离、跨电脑静默建房、自动关窗、验证码人工接管
版本：SpiderFly 2026-12-30
核对日期：2026-12-30
资料路径：backend/app/api/ego_profiles.py、backend/app/ego_profiles.py
适用范围：需要登录态、多账号防顶号或人工过验证码的普通 Windows Python 任务

## 适用边界与三层选型
写纯 Python 网页任务时先按登录态选型，不要把所有网页任务都套进 Ego：
- **纯接口 / 静态页**：直接用 `requests` 或 Scrapling HTTP，无浏览器开销。
- **无需登录态的动态公开页**：优先 DrissionPage（`examples/drissionpage_managed_template.py`）或 Scrapling 动态抓取，每次全新匿名目录、退出即毁。
- **需要持久登录态、多店铺隔离或验证码人工接管**：使用 **Ego Lite + 专用命名分身**（可直接复制 `examples/ego_profile_template.py`）。

## 分身命名、大类头像与隔离规则
- **命名格式**：统一按 `英文平台前缀_店铺简称` 命名（如 `JD_示例店`、`PDD_示例店`、`DY_示例店`、`TM_示例店`）；简称容易混淆时直接锁定 `英文平台前缀_完整店名`。按“平台 + 店铺/账号”分房，同店多任务共用一个分身复用登录态，不同店严格分房防顶号。
- **平台大类统一头像（`avatar_index`）**：自动建房时在 `Preferences` 写入固定内置头像编号（`JD` 28 折纸柯基狗、`PDD` 30 折纸大象、`TM`/`TB` 27 折纸猫、`DY` 31 折纸狐狸、`JST` 34 折纸企鹅、`WPH` 36 折纸兔子、其他默认 33 折纸熊猫），让同一平台在所有电脑上视觉一致。
- **必须显式指定分身名，禁止隐式回退默认分身**：Ego 的 `isDefault` 会随最近打开的分身漂移。业务任务统一用 `EgoSession.with_profile("JD_示例店", task_prefix="...")`，传空直接报错；临时无登录页面显式用 `EgoSession.ephemeral(...)` 隔离到专用公共分身 `PUBLIC_通用`，绝不蹭用个人日常分身。

## 跨电脑静默建房与运行边界
- **只认显示名，不写死编号**：通过 `await profiles()` 按 `name` 精确匹配 `profileId`；命中多个重名分身立即报错中止。
- **防撞哈希目录 + 文件锁**：底层目录名采用确定性 ASCII 哈希 `SF_<英文前缀>_<sha256[:8]>`（避免中文店名碰撞）；加本机文件锁原子写入 `Preferences` 并调用 `ego.exe --profile-directory=<目录名> --no-startup-window --no-first-run` 静默登记，等待 `profiles()` 与 `Local State` 落盘确认。
- **窗口与内存回收**：正常完成或普通报错自动调用 `task.finish({keep: []})` 关闭窗口释放内存；仅遇验证码/滑块/扫码时调用 `task.handOff()` 保留窗口，并写 `SPIDERFLY_RESULT_FILE`（`outcome="manual_required"`）标明分身名与窗口名。
- **同账号亲和**：跨机同名分身用于迁机与容灾，同一店铺账号不要由多台电脑同时并发运行。
- **凭据提醒**：示例与公开仓库不硬编码真实账号密码；登录后由目标电脑分身本地持久保留 Cookie，或按团队约定从运行配置/环境变量读取。

## 店铺管理与任务绑定
1. 在「管理中心 → Ego 账号」登记店铺和 Ego 名称。以 `PDD_示例店` 为例，新建或编辑 Python 任务时，在「Ego 账号」选择或填写这个分身名。
2. 执行时，`SPIDERFLY_EGO_PROFILES` 包含选中的分身名数组，单选还会设置 `SPIDERFLY_EGO_PROFILE`。本机和远程都只传名称。登录所需的账号和密码由项目提供。
3. 在台账改名会同步任务绑定。另行核对目标电脑上的分身和项目账号配置。删除台账记录后任务仍会保留名称，停用前应检查这些绑定。多店先逐项核对，避免登录错店。
