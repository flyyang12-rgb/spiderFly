# SpiderFly 从任务创建到维护收尾

2026-12-28 · 工作区设计评审，服务是否加载见 [CONTEXT](../CONTEXT.md)。[需求](主控本机维护需求.md) · [拆分](主控本机维护任务拆分.md) · [参考核对](主控本机维护参考与验收.md)

## 先把项目分清

SpiderFly 管理任务定义、执行和记录。部门目录保存开发源码，线上运行的是已经分发的版本。网页可以在多台电脑打开，谁看到了错误与谁有权限修复无关。

| 日常问题 | 主流程与实际入口 | 必须保留的约束 |
|---|---|---|
| 怎么启动 | [安装](../README.md) → [FastAPI 组装](../backend/app/main.py) → [后台启动与恢复](../backend/app/services/runtime.py) | 单主控、单进程，SQLite 事务决定归属。看板轮询不派单 |
| 谁能做什么 | [账号](../backend/app/security.py) → [任务接口](../backend/app/api/tasks.py) → [操作记录](../backend/app/api/audit.py) | 可编辑任务说明的用户未必有主控写权限。目录是线索，启用范围由主控确认 |
| 程序从哪里来 | [应用上传](../backend/app/api/apps.py)、[AI 助手](../backend/app/ai_agent.py) → [项目包](../backend/app/project_packages.py)、[环境](../backend/app/environments.py) → [任务](功能地图/任务与计划.md) | 单脚本、ZIP、模板能力不同。任务 ID、应用 ID、版本摘要、执行号分别记录 |
| 什么时候运行 | 手动或 [定时](../backend/app/scheduling.py) → [调度分流](../backend/app/services/host_dispatch.py) → [Cron 轮次](../backend/app/services/cron_runs.py) 或 [间隔计划](../backend/app/services/interval_schedules.py) | 区分下次计划、故障重试和维护重跑。未收尾不能用历史失败推断新任务 |
| 本机怎样跑 | [串行队列](../backend/app/services/execution_queue.py) → [执行器](../backend/app/runner.py) → [收尾确认](../backend/app/native_process.py) → [旧维护](../backend/app/maintenance.py) | 旧单脚本沿用冻结策略、预算、重复指纹和一次重跑。ZIP 没有旧单脚本快照 |
| 远程怎样跑 | [主控分发](../backend/app/services/host_dispatch.py) → [Agent](../agent/spiderfly_agent/worker.py) → 序号事件与结束回执 → [远程建议](../backend/app/remote_maintenance.py) | 目标机、版本和入口随运行冻结。单脚本走[版本确认](../backend/app/task_versions.py)，ZIP 保留整包审批。断线未知不能重发 |
| 日常看哪里 | [任务详情](../frontend/src/features/taskCenter/TaskDetailDrawer.vue)、[历史](../backend/app/services/run_history.py)、[异常解释](../backend/app/services/failure_reason.py)、[已处理](../backend/app/api/issue_resolutions.py) | 当日最近失败会变化。按来源和原运行号取错误，主控与远程的同号运行是两件事 |
| 影刀与本机计划 | [我的自动化](功能地图/本机定时任务.md) → [云同步](../backend/app/services/watch_sync.py)、[个人触发器](../backend/app/services/local_triggers.py)、[本机计划](../backend/app/api/local_automations.py) | 来源账号和访问电脑隔离。云关注的观察、[独立候选试点](T3自动排查接入.md)、个人触发器与 Python 调度各有边界 |
| 故障怎么处理 | [原按钮](../frontend/src/lib/localT3.js) 和 [本机工作台](../backend/app/services/local_t3.py) → 指定部门 Codex → 按项目文档修改验证 → 原审批、原通知 | 对话结束只能确认排错进度。用业务回读、实际版本和群消息回执判成功，个人简报另记 |
| 数据如何保留 | [数据库](../backend/app/database.py)、[历史清理](../backend/app/services/history_retention.py)、[部署备份](部署与操作详解.md) | 在途和发送未知保留原运行。真实资料不进仓库，测试使用隔离副本 |

## 三种设计经得住反例吗

| 方案 | 反例 | 结论 |
|---|---|---|
| 网页发现红字就点按钮、模拟 Ctrl+V | A、B 同开重复提交，页面关闭漏掉失败，焦点切错会发错项目 | 放弃。主控在终态事务登记，后台调用 T3 命令行 |
| 把每个 Python 项目重新登记为影刀云关注，复用远程领取接口 | #28 没有云关注身份。重复录入工作台、执行电脑和责任人，与部门目录冲突 | 仅共用排他、外部操作回执和卡片规则。Python 复用任务绑定，保留影刀原试点 |
| 主控新开对话，直接相信 Codex 回答“已发布” | 4 号机仍可能跑旧包，任务自己已发群消息。本机缺回执不能推断没发 | 采用主控直连，发布和验收另核。未确认时只回查，保留原审批 |
| 从错误文字判断封号并停整台机器 | “未封禁”、验证码和限流可能误停正常任务 | 仅本次结构化最终失败的明确封禁码可停用对应任务，其他可疑情况转人工 |
| 未收到回执就一直等，或超时后立即再改同一项目 | 部门队列会被占住，原对话也可能仍在修改文件 | 每个程序最多 15 分钟，超时记失败并放行队列。原对话未确认结束时只保护同项目，迟到回执不改判 |

架构评审指出旧维护与新入口可能同时处理。权限评审发现任务说明可由普通成员改动。业务评审确认 #28 为独立 Python 项目，实际交付为 ZIP，4 号机的群回执与主控本地文件不互通。这三点分别落实为事务内择一、可信绑定复核、原执行机证据。

## #28 的一条完整路径

1. 4 号机执行已分发的 ZIP，Ego 使用该任务既有账号配置。重试结束仍失败，由主控接收最终结果。保留原运行号、目标机和包摘要。
2. 主控找到市场部／京东／Project_15_京东自营评价抓取sop。部门用于定位 T3，项目子目录限定修改范围。先读项目 AGENTS.md、使用说明、打包入口和验证要求。
3. 修改只产生候选。核对原业务日、Excel 导出、PG 去重和回读。跨午夜不能直接按今天重算昨日。登录验证需要本人时保留原空间。
4. 按原权限确认整包发布与执行。按原机、原业务日、成功结果核对群消息，已发沿用，确实未发才由原程序补发。最后单独发送个人绿卡。
5. 本例仅用于验收设计。不得据此操作生产任务、访问真实业务数据或发送测试卡。

## 代码、试点和服务分开说

[维护约定](任务执行约定.md)与多机实现优先于早期单机描述。README 中的双机现场记录只说明对应版本。已有影刀观察和候选改动按工作区事实保留，隔离演练不证明正式服务、T3、Chrome、Ego、发版或飞书已连通。
