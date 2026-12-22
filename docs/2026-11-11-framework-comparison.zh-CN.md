# ResearchAgent 框架比较与选型意见

日期：2026-11-11  
状态：**已废止（2026-12-22 用户确认）**。随着 2026-11-11 重写草案废止，本文档中的 Deep Agents SDK 选型决定不再执行；当前唯一实施主线为 `ResearchAgentDesign`（2026-12-22）的 FastAPI + Celery + PostgreSQL/pgvector + LangGraph + Next.js V2 增量方案。以下内容仅保留作历史调研记录。

## 1. 结论与证据边界

2026-11-11 用户明确要求跳过原型对比，直接采用 Deep Agents SDK。Agent 框架选型已确定；下文候选比较保留为决策背景，不再安排并行原型，也不再以原型胜出作为实施前提。其他层的建议不因这一决定自动变为用户已确认事项。

- Agent 框架：自托管 Deep Agents SDK，使用其下层 LangChain / LangGraph；通过业务工具、中间件和存储适配接入论文研究能力。
- Pydantic AI + DBOS、独立 LangChain `create_agent` 和 OpenAI Agents SDK 仅保留比较记录，不作为本轮实现路线。
- 遇到集成问题先在已选框架内解决并记录限制，不自动切换技术路线。
- 前端新实现优先 React + Vite SPA；FastAPI、PostgreSQL/pgvector 继续作为业务服务与数据基础。
- 后台调度按既有提案使用 Celery/Redis 独立 Worker，配合 LangGraph 检查点；不引入 DBOS 或 Temporal 的对照实现。
- 原文件存储通过接口隔离。个人和单机服务器版本可以使用持久卷文件存储，S3/MinIO 作为可选适配；按用户 2026-11-15 确认，仅迁移 `datasets/Reid`，不需要导出旧 MinIO 论文。

该决定基于目标适配与用户取舍，不代表已经实测证明 Deep Agents 比其他框架更快、更省 Token 或科研质量更高。实施只测量所选方案的实际表现，不安排跨框架比较。

## 2. 选型标准

以用户已确认的范围为准：个人持续课题研究；Agent 检索、阅读、比较、生成报告；用户执行实验；先本地、后实验室服务器；只要求迁移论文原文件。

主要标准为：真实工具循环、长文阅读上下文管理、可核验的结构化成果、跨会话研究状态、任务重启与取消、模型适配、单人维护与部署负担。

框架记忆与课题业务状态必须区分。无论选哪一个框架，假设的采纳/撤回、用户决定、材料版本和证据归属都由应用维护，不能直接等同于框架摘要或记忆文件。

## 3. Agent 框架对比

以下为定选前的文档调研记录，表中候选评价不是当前实施待办；当前唯一选定的 Agent 框架是 Deep Agents SDK。

| 候选 | 官方能力与项目适配 | 需要承担的工作或限制 | 本项目判断 |
| --- | --- | --- | --- |
| Deep Agents SDK | 在 LangChain/LangGraph 之上提供规划、上下文压缩、文件式上下文和委派能力；允许自托管 [A1] | 需要接入论文阅读和证据工具，限制默认工具范围，把长期研究记录留在业务层；内置能力不是科研正确性保证 | 自主文献调研主候选 |
| LangChain `create_agent` | 可组合模型、工具、提示和中间件的 Agent 执行层；底层使用 LangGraph [A2] | 需要自行选择上下文管理等中间件并定义任务策略 | Deep Agents 需要过多裁剪时的同生态替代 |
| 直接使用 LangGraph | 明确控制图、执行状态和恢复边界，可组合固定步骤与自主循环 [A3] | 规划、上下文策略和工具编排需要更多应用代码 | 保留为底层控制能力，不默认从零编写全部 Agent 框架 |
| Pydantic AI | 类型化工具、依赖注入和结构化输出适合研究记录与报告模型 [A4]；可接 DBOS 等持久执行后端 [A5] | 执行恢复依赖所选后端；研究 Harness 的版本策略与核心库分开核对；DBOS 路线需适配实时事件与取消 [A6] | 最有价值的独立对照方案 |
| OpenAI Agents SDK | 本地 SDK 执行，支持工具、Agent 协调、会话和可恢复运行状态 [A7] | 可通过适配器使用其他模型，不能说只支持 OpenAI；具体功能依模型/传输路径而异 [A8]。应用仍要管理课题、证据和后台任务 | 若后续主要采用 OpenAI 模型，优先级可上升；目前不因品牌排除，也不直接定选 |

Deep Agents 与 LangGraph 不是相互替代的同一层组件；前者使用后者。实施采用 Deep Agents 的可配置执行层，LangGraph 作为其底层能力。

Pydantic AI 当前还有 `Researcher` 组合能力，包含搜索、页面读取、结果限制和可配置委派；其所属 Harness 文档明确提示 0.x API 可能在次版本间变化 [A9]。这一现成能力值得试用，但不能把 Researcher 的版本限制泛化到全部 Pydantic AI 核心能力。

当前仓库 `providers/qwen_llm.py` 主要实现兼容接口的结构化输出，尚不能据此证明目标模型已支持可靠的原生工具调用。Deep Agents 集成时需要使用实际选定的模型验证参数生成、工具结果回传、结构化输出和错误恢复；代码中的适配器名称也不能证明运行时模型配置。

## 4. 后台执行方案

以下保留调研取舍；当前实施采用 Celery/Redis + LangGraph 检查点，DBOS 与 Temporal 不进入本轮开发。

| 方案 | 优点 | 代价与本项目建议 |
| --- | --- | --- |
| Celery / Redis + LangGraph 检查点 | 可利用当前队列经验；文档解析与 Agent 分别使用 Worker [B1] | 队列投递、图检查点、业务任务状态有三个边界，需要自行定义恢复与幂等关系；作为 Deep Agents 路线的首个验证组合 |
| Pydantic AI + DBOS | 持久步骤和队列使用数据库；DBOS 作为库运行，可以减少独立消息代理组件 [A6][B2] | 需要遵守确定性工作流与步骤约束。普通流式接口在持久执行中会缓冲，实时事件需要专门处理器；外部取消走 DBOS 工作流接口。须实测后决定是否替换 Celery |
| Temporal | 提供独立的持久工作流服务，适合复杂长任务的执行基础 [B3] | 自托管增加服务部署和版本维护。当前个人文献研究不优先引入；未来跨机器实验执行若进入范围再重评 |

步骤恢复不保证远端副作用只发生一次。下载、导入、记录修订和成果写入仍须有幂等身份；失败窗口和重复投递都要测试。PDF CPU 密集解析与聊天/模型 I/O 分进程执行，这一点不因更换队列而取消。

## 5. 前端及基础服务

当前前端大量使用客户端组件，通过 `fetch` 调用独立 Python API；配置为 Next.js `standalone`。项目没有已确认的公开内容 SEO 或服务端渲染需求。

| 方案 | 对本项目的价值 | 判断 |
| --- | --- | --- |
| React + Vite SPA | 浏览器交互与 Python API 的职责直接对应；构建为静态产物，由网关提供 [C1] | 新前端优先方案；需要配置客户端路由回退和统一 API/SSE 入口 |
| Next.js | 现有组件、路由与测试可复用；需要 SSR 或公开研究页面时有价值 | 保留它是合理的迁移成本选择，当前目标下不是必须 |

Next.js 也支持静态导出 [C2]，不能以“Next.js 必须有 Node 生产服务”作为替换理由。这里选择 Vite 的理由是客户端工作台与独立后端的架构匹配；实际迁移需处理 Next 路由和导航 API，不是只换构建命令。

FastAPI 继续保留：现有 Python 文档处理、类型校验和异步服务资产与它匹配；官方具备 OpenAPI、依赖注入与类型验证能力 [C3]。本次没有证据说明更换后端 Web 框架能改善科研效果，故未进一步横评 Django/Litestar 等框架。

PostgreSQL/pgvector 作为现有基础暂留；论文规模、全文读取和检索质量尚未测出必须迁移数据库的理由。这里不是向量数据库性能评测结论。

文件存储建议区分“需要可备份的原文件持久化”和“必须部署对象存储服务”。同机 API 与 Worker 可共享专用数据卷，通过应用鉴权读取文件；若以后 Worker 分布到不同服务器，再使用 S3 兼容存储。原文件哈希、原子落盘、备份和路径范围约束由存储适配负责。

## 6. 所选方案的实施验收

直接在正式重构中实现 Deep Agents SDK / LangGraph + Celery Worker，不单独开发选型原型。先锁定兼容依赖，接入论文阅读和证据工具，再逐步实现课题状态、任务恢复和成果输出。框架已选定，下面的检查是交付验收，不是重新选型的门槛。

首版工具范围遵循已确认产品边界：检索、阅读、比较、研究记录和报告。框架工作文件用于处理上下文与中间产物，课题决定和证据版本由业务数据库管理；不因采用 SDK 就加入实验执行能力。

| 场景 | 必须观察的结果 |
| --- | --- |
| 跨论文机制比较 | 能自主选择工具、补读原页；每个关键结论绑定正确版本与定位；缺材料明确报告 |
| 搜索到导入 | 元数据、候选全文、成功解析分别记录；重复工具调用不生成重复论文 |
| 长上下文 | 大工具结果和压缩后仍能回读原文；摘要不冒充证据 |
| 更正后新会话 | 最新决定生效、撤回假设不再当作有效结论、另一课题隔离 |
| Worker 中途退出 | 已完成工作可识别；恢复不重复产生记录或成果；完成前崩溃的窗口单独验证 |
| 停止及预算耗尽 | 状态、后台行为和界面一致；取消后迟到结果不能提交为最终成果 |
| 实时进度及重连 | 展示真实事件，重连不丢最终成果或重复答案；区分已完成步骤与仅开始执行 |

先用确定性工具/模型替身验证状态与故障，再对实际模型运行科研任务。记录引用准确性、工具失败、恢复结果、模型调用量、首次有效进度和总耗时，作为所选方案的质量与优化依据。

通过标准：数据隔离、版本引用、取消后写入、重复副作用等确定性检查全部通过；科研分析用既有评测标准独立评判。尚未完成的检查如实记录，不把框架定选写成集成或质量验收已通过。

## 7. 官方来源

- [A1 Deep Agents 概览与自托管](https://docs.langchain.com/oss/python/deepagents/overview)、[定制接口](https://docs.langchain.com/oss/python/deepagents/customization)
- [A2 LangChain、Deep Agents 与 LangGraph 的层次](https://docs.langchain.com/oss/python/langchain/overview)
- [A3 LangGraph 工作流与 Agent](https://docs.langchain.com/oss/python/langgraph/workflows-agents)、[恢复及副作用边界](https://docs.langchain.com/oss/python/langgraph/fault-tolerance)
- [A4 Pydantic AI](https://pydantic.dev/docs/ai/overview/)
- [A5 Pydantic AI 持久执行](https://pydantic.dev/docs/ai/capabilities/durable_execution/overview/)
- [A6 Pydantic AI / DBOS，包括 Streaming 和取消约束](https://pydantic.dev/docs/ai/capabilities/durable_execution/dbos/)
- [A7 OpenAI Agents SDK](https://developers.openai.com/api/docs/guides/agents/sdk)、[运行结果与状态](https://developers.openai.com/api/docs/guides/agents/results)
- [A8 OpenAI Agents SDK 模型与提供方](https://developers.openai.com/api/docs/guides/agents/models)
- [A9 Pydantic AI Researcher](https://pydantic.dev/docs/ai/harness/researcher/)
- [B1 Celery 路由](https://docs.celeryq.dev/en/stable/userguide/routing.html)
- [B2 DBOS 队列及并发](https://docs.dbos.dev/python/tutorials/queue-tutorial)、[开发与持久化](https://docs.dbos.dev/python/programming-guide)
- [B3 Temporal 自托管](https://docs.temporal.io/self-hosted-guide/deployment)
- [C1 Vite 静态部署](https://vite.dev/guide/static-deploy.html)
- [C2 Next.js 静态导出](https://nextjs.org/docs/app/guides/static-exports)
- [C3 FastAPI 能力](https://fastapi.tiangolo.com/features/)

来源核对的是访问当日官方文档。实施时应锁定兼容版本，并重新核对所用 API；文档功能存在不等于本项目实际集成已通过。
