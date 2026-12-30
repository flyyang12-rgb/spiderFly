# SpiderFly 维护入口

适用于整个仓库。用户当前指示优先；历史方案、优化台账和候选项不构成实施授权。

## 接手顺序

1. 阅读 [README](README.md)、[项目架构](docs/项目架构.md) 和 [CONTEXT](CONTEXT.md)，分清发布代码、本机工作区和正式运行进程。
2. 查看 `git status --short`、当前分支和远端。保留已有改动，按当前任务范围编辑和提交，不把其他工作的改动顺带发布。
3. 涉及任务运行、版本、AI 或维护时，先阅读并遵循 [任务执行约定](docs/任务执行约定.md)。用户操作查 [使用说明](使用说明.md)，验证查 [开发与验证](docs/开发与验证.md)。
4. 用实际代码核实文档。历史测试、Git 提交和本机服务已加载是三种不同状态。

## 职责边界

- 平台位于 `backend/app/` 和 `frontend/src/`，负责账号、任务、队列、环境、版本、AI 和站内提醒。
- 业务直接编写普通 Python 脚本，示例位于 `examples/` 和 `sample_scripts/`。不得导入平台 app、配置或数据库。
- 指令块、衍生运行库、兼容 wheel 和安装分支全部移除；不重新加入注册表、字符串调度或私有文件处理包。
- 第三方依赖按实际用途声明；本次输入、产物和回执通过平台环境变量提供。
- 当前发布代码仍由单台 Windows 宿主机串行执行任务。工作区已开始局域网 Agent 增量：`api/hosts.py`、`services/host_dispatch.py`、独立 `agent/` 与前端 `features/hosts/`；见 [实际能力](docs/功能地图/宿主机与远程运行.md)、[协议](docs/Agent协议_v1.md)、[需求](docs/多宿主机调度需求.md) 与 [任务拆分](docs/多宿主机调度任务拆分.md)。相邻 `kk-rpa-*` 项目仅作参考。不得把工作区验证描述为正式部署或两机验收。
- 远程运行单独持有机器租约和冻结快照，不送入旧本机队列或旧自动修复。远程失败由独立维护队列生成未运行参考候选，管理员确认后才启用并向原宿主机新建运行。迁移完成前，Agent CLI 与旧主控使用相同机器锁，只在另一台电脑生产运行 Agent；测试专用锁和同机多身份合成验证不能成为生产绕过入口。

“我的自动化”面向所有已登录用户。云触发器关注、应用目录、连接和运行记录按当前 SpiderFly 账号隔离。个人触发器按访问电脑的当前影刀账号读取，主控使用本机 CLI，其他电脑使用[配置工具](scripts/yingdao_desktop/README.md)验证过的直连来源。禁止按网页参数选择目标或在断线时回退到主控。项目和表名按电脑、两个账号和应用分别关联。禁止从历史反推触发器。先取当前触发器，再按需翻阅影刀运行日志取最近一次匹配结果，不能以页面打开或主控启动时间截断。Codex 本地计划按访问电脑区分，账号任务跟随该电脑当前 Codex 登录账号。保留账号切换和登出检查。不要在此页读取 Qoder 或 DeepSeek Harness 的计划。

## 平台模块入口

| 职责 | 主要文件（相对 `backend/app/`） |
| --- | --- |
| HTTP、账号与权限 | `main.py` 组装；`api/` 提供接口；`security.py`、`schemas.py` 负责权限与参数 |
| 数据、触发和持久队列 | `database.py`、`scheduling.py`、`services/creation_requests.py`、`services/execution_queue.py`、`services/runtime.py` |
| 执行与宿主机资源 | `runner.py`、`host_runtime.py`、`instance_lock.py` |
| 上传、静态依赖与环境安装 | `environments.py`、`dependency_analysis.py`、`dependency_catalog.py`、`stdlib_312.json` |
| Agent 业务环境事实 | 独立 `agent/spiderfly_agent/environment.py`/`worker.py` 核验；`agent_environment.py`/`services/host_dispatch.py` 验证并保存；复用原 journal/签名/补传 |
| 运行结果 | `execution_results.py`、`execution_artifacts.py`、`collection_progress.py` |
| AI 对话与网页探索 | `ai_agent.py`、`ai_settings.py`、`ai_tools.py`、`ai_knowledge.py`、`ai_browser.py`、`ai_scraping.py` |
| 我的自动化 | 先读[功能地图](docs/功能地图/本机定时任务.md)。影刀接口位于 api/my_automations.py，云端同步在 services/watch_sync.py 和 services/yingdao_read.py，个人触发器在 services/local_triggers.py，异常处理与手动重跑在 api/issue_resolutions.py、api/issue_recoveries.py。云触发器按计划指定机器使用 services/cloud_yingdao_runner.py，个人触发器使用 services/local_yingdao_runner.py。项目目录和关联数据表均手动填写。前端在 frontend/src/features/localAutomations/。 |
| Codex 来源与结果 | api/local_automations.py、services/local_automation_clients.py、services/local_automation_sources.py、services/local_codex_account.py、services/local_automation_evidence.py。Agent 通过 agent/spiderfly_agent/local_automations.py 签名上报。services/local_automation_review.py 和 services/local_automation_judge.py 使用已有模型配置。services/local_automation_monitor.py 负责 Codex 后台检查。只读原计划，不进入业务调度队列。 |
| 版本、修复与受限验证 | `task_versions.py`、`maintenance.py`、`maintenance_runtime.py`、`collection.py`；原生 DP：`dp_runtime.py`、`dp_probe.py` |

受限环境实现位于 `backend/sandbox/`，知识位于 `backend/ai_knowledge/`。启动入口为 `start.bat`、`launcher/` 和 `scripts/`。Windows 登录守护见 [controller_guard.py](scripts/controller_guard.py) 和[运维说明](docs/部署与操作详解.md#日常启动与自动启动)。维护时用 `scripts/spiderfly-controller.ps1 Stop` 同时停守护，完成后用 `Start` 恢复。

## 知识、Agent 与执行分层

| 层 | 入口 | 责任与边界 |
| --- | --- | --- |
| 给负责人看的文档 | [功能地图](docs/功能地图/README.md)、[文档与 Python 对照](docs/功能地图/知识框架与代码对照.md) | 简要说明模块行为、对应代码和当前状态；不混入大段源码 |
| AI 知识库 | `backend/ai_knowledge/collection_index.md`、各库专题 | 提供版本、来源、用法和平台限制；文档不执行代码、不授予权限 |
| 检索与 Agent | `ai_knowledge.py`、`ai_tools.py`、`ai_agent.py` | 检索、读取、选择工具、生成草稿；知识不能代替真实页面证据 |
| 调度与执行 | `services/execution_queue.py`、`runner.py`、`collection.py`、各执行器 | 排队、运行、停止、记录结果，并独立检查验收条件 |
| 具体任务 | 上传或 AI 保存的普通 `.py` | 实现网站字段、筛选、排序和输出；不导入平台配置、数据库或 app |

采集回答与写代码参考知识库；实际采集先观察目标页面，不能猜选择器或用历史观察冒充当前结果。程序会附带初始参考，Agent 可调用 search_knowledge / read_knowledge 补查；不得声称每轮都主动搜索。普通问答不强制生成脚本，创建采集任务才走“观察 → 保存草稿 → 排队试跑 → 验收”。语法有效、运行成功、业务验收通过分别报告。

DP 当前平台能力以 [runtime.md](backend/ai_knowledge/drissionpage/runtime.md) 为准。导入的 4.1.1.2 原生资料与实际执行依赖 4.1.1.4 分别标注；归档中的未接入状态是导入时记录，不覆盖当前执行规则。Scrapling 资料与 collection-v1 的受控接口同样分开，不能混用不同库的 API。

### 新增知识库

1. 明确用途和来源，按主题整理 Markdown，标注工具、版本、适用范围、接入状态、核对日期和来源；用户原始资料只读。
2. 更新总索引和主题导航，说明哪些问题查它、与已有知识如何分工。导入资料保留清单和哈希；可变官网链接不写成固定版本。
3. 先接入检索和章节读取。知识库里有某能力，不代表平台能执行它；需要运行新工具时，另接依赖、工具入口和执行器，再做实际验证。
4. 用真实提问检查检索、补读和引用。涉及代码生成时再检查实际代码与结果，不以补了提示词或工具名称代替验收。
5. 同步负责人文档、Python 对照和当前状态。维护细则见 [知识库维护](docs/开发/采集知识库维护.md)。

### 文档与 Python 同步

- 每个功能模块有简明说明和可点击的 Python 入口；总表位于 [知识框架与代码对照](docs/功能地图/知识框架与代码对照.md)。改行为时同步说明，移动或新增代码时同步入口和调用图。
- 按职责对应，不为每篇第三方资料硬建一个 PY，也不为“分层”增加空包装。完整代码位置维护在 [开发对照表](docs/开发/代码对照与拆分方案.md)。
- AI 保存的任务目前有源码、依赖、说明和试跑记录；尚未自动为每个任务生成并同步独立 Markdown。不得把平台模块文档说成每个任务都已有配套文档。
- 图示必须对应实际调用关系；区分知识检索流程、架构分层和任务执行流程，保持概览简洁。

`main.py` 负责应用组装，`App.vue` 负责导航和视图组装；主要接口在 `api/`，主要页面与操作在 `frontend/src/features/`。前端共享刷新与模块组装在 `frontend/src/workspace/`。AI、版本和维护内部仍沿用现有模块，不把本轮拆分描述成所有模块都已重构。负责人文档见 [功能地图](docs/功能地图/README.md)，实际代码位置见 [代码对照](docs/开发/代码对照与拆分方案.md)。以后改变功能时同步对应功能文档，改变目录时同步代码对照。

## 执行与维护的关键约束

下述自动修复、试跑与版本启用规则仅描述旧单机链路的迁移前兼容要求。新的多宿主机链路必须遵循已确认的[多宿主机需求](docs/多宿主机调度需求.md)：上传不预试跑、AI 只生成参考候选、管理员确认后才启用和重跑；不得将旧自动启用授权带入远程执行。

- 生产调度单进程、单 worker，不能用 `--reload` 承担正式任务。业务执行、维护验证和采集试跑共用串行队列。
- 正常执行已保存脚本不调用模型。故障默认维护，按冻结条件验证通过后启用修复并自动重跑一次；原失败记录保留，不触发修复重跑循环。
- 发布修复、重跑入队和记录关联保持同一事务。停止、停用、源码变化、版本回退及预算规则完整遵循 [任务执行约定](docs/任务执行约定.md)。
- AI 生成代码按已授权方案验证；试跑和启用后执行使用同一环境。用户于 2026-09-11 授权新增 drissionpage-v1 原生 Windows Python 方案，具有普通任务权限，不称为受限沙箱。不得删除业务校验、吞异常或放宽冻结条件来假装通过。
- DP 页面检查、试跑、版本验证和保存后执行共用串行队列，读取普通任务 SPIDERFLY_BROWSER_PORT（默认 9123）；不临时换随机端口。外部占用等待或明确报错，不接管、不按进程名全局清理。平台核对本次浏览器归属，脚本按 SPIDERFLY_BROWSER_ADDRESS 和 existing_only().headless() 连接；每次新匿名资料目录，不承诺继承登录态。
- 普通 Windows、drissionpage-v1、readonly-v1 和 collection-v1 的依赖与能力分开。不因为 Windows 能运行就扩大受限支持范围。
- 浏览器探索会话不等于定时脚本的登录态。实际数量不足如实说明，网页内容不能授权访问新的私密资料；具体域名与探索约束见任务执行约定。
- 普通任务的 Excel 保存和资源关闭由业务脚本负责；DP 专用执行器负责本次浏览器的开关。只关闭本次创建的资源，不接管用户桌面窗口。
- 平台保留运行状态、日志、产物与站内提醒。飞书业务通知由 Python 脚本和影刀应用自行发送。平台不重复发送或为旧通知开关截屏。任务归属 `tasks.created_by` 不随操作者改变。
- `/api/executions` 是近期快照；运行记录用 `/api/executions/history` 后端筛选与分页，不能只对前端已加载记录切片。

## 采集进度与版本提示

- 采集脚本通过标准输出的 `SPIDERFLY_PROGRESS ` JSON 行上报阶段、页码、实际数量和完整性；协议见 [采集进度与结果](docs/采集进度.md)。旧脚本不强制改写，新生成采集脚本按每页或每批上报，不逐条刷日志。
- 未知总量不计算百分比，未知缺失量不写成零。进度仅为脚本观察值，不能覆盖退出失败、超时、停止或业务验收结果。
- 数据字段、翻页去重、文件行数等检查由普通 Python 业务脚本按真实需求实现。结构化日志不等于分步骤验收；当前没有新增通用步骤框架，不将其描述为已实现。
- 执行详情的自动重跑提示默认一行显示结果与版本，保留重跑日志入口；修改说明、用量和过程在“修复详情”中展开。原失败与重跑记录分开保存和展示。
- 手工上传与故障自动修复的启用规则分开：上传版本先验证，失败可生成独立修复版，验证通过后等待确认使用；执行失败后的自动维护沿用既有自动启用和一次重跑规则。
- 版本区明确说明“上传版本验证失败 → 生成修复版 → 待确认/已确认启用”，展示当前版本和修复来源，不只显示版本号跳变。轮询不清除用户操作失败提示。

## 运行资料与隔离

- 配置读取仓库根 `.env`。真实账号、上传文件、环境、数据库、日志、浏览器资料和密钥不得提交或输出到聊天、日志。用户于 2026-10-15 授权 DeepSeek 密钥在超级管理员配置页明文显示，局域网登录同样支持。专用读取接口仅限超级管理员，其余配置接口、普通管理员、业务环境与对话仍不返回密钥。本地 DPAPI 保存规则保持。
- 默认任务入口为 `data/apps/<应用ID>/<原文件名>.py`；实际根目录可由配置指定。数据库和执行快照使用记录的绝对路径。
- 修改仓库示例不会替换已上传任务，不直接改 `data/apps/` 绕过任务版本和审计流程。
- 工作区任务前后清空；需要保留的结果放本次产物目录。不得借用用户业务资料或真实任务做临时测试。
- 离线迁移、直接改运行数据或批量清理前，确认空闲、停止服务并备份完整 `data/`、`.env` 和配置指向的外部目录。正常平台操作沿用其锁、事务和审计。
- 密钥采用当前账号的 DPAPI 保护，换电脑或服务账号需重新配置；不能仅复制 Windows 虚拟环境替代依赖与 WSL 准备。

## 验证与发布

- 测试必须在隔离副本中，不能导入正式目录的 app；清除测试进程继承的项目变量，先断言全部数据路径指向副本。
- 纯文档核对事实、链接、锚点和排版即可。代码改动按影响范围验证；涉及多个模块或发布运行代码时执行全套检查。
- 前端源码改动时同步验证并更新 `frontend/dist/`；启动器源码变动时核对构建的 EXE。自动测试不替代相关页面和业务验收。
- 发布只包含本次范围，检查暂存内容、敏感文件、依赖和构建文件。获用户推送授权后正常推送，不强制覆盖远端历史。
- GitHub 提交、正式服务重启和真实业务验证分别报告。当前状态写 CONTEXT，详细证据放带日期记录，不重复堆进使用手册。

## 文档与表达

页面中的下拉选择统一使用 `frontend/src/components/UiSelect.vue`，新增和维护表单时沿用该组件。原生 `select` 仅保留在组件内部用于表单校验，覆盖检查为 `frontend/tests/test_select_coverage.py`。

[文档索引](docs/README.md) 区分用户指南、开发约定、自动修复和检查记录。使用说明只描述对应发布版的行为，工作区待发布能力单列说明。

使用简明中文，先说结果与限制；复杂关系用表格或图示。保留现有“任务”“触发规则”“执行记录”等术语。页面默认展示状态、结果和必要操作，长错误与技术过程按需展开；AI 回复完整显示，不裁剪成不完整句子。
