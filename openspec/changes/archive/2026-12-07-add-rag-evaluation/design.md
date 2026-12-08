# Design

## Context

平台后端为 FastAPI + SQLAlchemy 2.0 + Alembic + PostgreSQL（含 pgvector）+ Celery/Redis，前端 Vue 3。生产问答链路 `/ask` 目前是「FAQ 命中短路 → 向量召回 → 单轮拼接生成」，没有 query rewrite、没有模型 rerank。LLM/Embedding 调用走自研 httpx 封装（`backend/app/infra/llm/provider.py`），项目已依赖 `langchain>=0.2`。异步任务有成熟的 `parse_task` 模式（状态机 + Celery 薄包装 + Redis 锁 + attempt 防旧覆盖）。动机见 proposal.md。

## Goals / Non-Goals

**Goals:**

- 建立离线评测闭环：数据集 → 任务执行 → 自动指标 → 人工复核 → 统计/回归。
- 评测被测对象与生产 `/ask` 口径一致（方向甲），保证分数等于用户真实体验。
- 生成阶段与评估阶段解耦，评估可单独重跑。
- 全程可追溯：每条结果冗余记录执行轨迹、评估理由、评估器/模型版本。

**Non-Goals:**

- 线上抽样评测（二期；`eval_result` 预留 `source` 字段）。
- 全局「RAG 版本」实体（改用任务内配置快照）。
- 评测数据集的自动生成、多版本并行对比。
- 任意 prompt 文本的运行时注入（一期只做版本化，见 Decisions）。

## Decisions

### D1: 不建全局「RAG 版本」实体，用任务内配置快照

`eval_task.config_snapshot`（JSONB）固化本次被测配置（top_k、FAQ 开关、生成模型、prompt 版本、doc_type、评估模型）。执行时按快照跑，历史任务可追溯。

- 备选 A：引入全局 RAG 配置版本实体——最正统，但要改检索链路按版本执行，工程量大，一期不做。
- 备选 C：用蓝绿 release version 近似——语义错位（改 top-k 不换镜像则版本不变），否决。
- 未来需要多版本并行对比时再升级为 A。

### D2: 评测执行器走「生产口径」（方向甲）

评测执行器在进程内直接调用 `RetrievalService.search_with_vector` + `build_ask_messages` + 生成逻辑，逐步落库留痕；不打 `/ask`（SSE 流式、FAQ 短路、无干净轨迹），也不造「评测专用魔法链路」。

- 意味着本期可变的回归旋钮只有 top_k / FAQ 开关 / 生成模型 / prompt 版本（prompt 需先可注入，见 D7）；chunk 策略、embedding 是索引期全局变量，rerank/rewrite 不存在于生产链路，均不纳入本期回归变量。

### D3: 两阶段落库执行模型

阶段 1 逐条执行 RAG，`eval_result` 落执行轨迹（问题、召回片段、答案、耗时、命中数）；阶段 2 逐条计算指标，回填 `scores` / `reasons`。评估失败/换 judge 模型只重跑阶段 2，不重付生成成本。

- 任务级状态机沿用 `parse_task` 的 `pending/running/succeeded/failed/cancelled`；部分失败用 `eval_task.stats` 里的 `samples_total/executed/evaluated/failed` 表达，不引入 `partial_success` 新状态；提供「仅重跑失败样本」入口。

### D4: 自动指标用 ragas 库（评估模型端点直连 ragas）

引入 ragas（锁定 0.4.4）做指标算法（faithfulness 的 claim 抽取/验证、correctness 的 F1 对齐等重活不自研）。落地方式：用 ragas 的 `llm_factory` / `OpenAIEmbeddings`，以**评估模型配置**（`eval_base_url`/`eval_api_key`/`eval_model`，空则回退生成模型）构造 `AsyncOpenAI` 客户端绑定到 ragas；judge 与 embedding 均走评估模型端点，超时/重试由 ragas + instructor 负责。

- 采用逐指标 `ascore()` 且在**单一事件循环内依次打分**：ragas 的异步客户端绑定循环，跨 `asyncio.run` 复用会报 "Event loop is closed"。
- judge 输出结构化 JSON 较长，需显式给 `llm_factory` 传较大 `max_tokens`，否则默认输出上限会触发 instructor 的 length 截断。
- 原计划的「包装现有 httpx provider」未采用：ragas 指标依赖 instructor 的结构化输出协议，直接复用 `provider`（httpx 手写）需重建 instructor 协议层，成本高于收益；改为以评估模型端点直连 ragas，评估模型仍与生成模型解耦。
- 备选：全自研指标——依赖轻、口径可控，但 faithfulness/correctness 的 claim 抽取+对齐正确实现成本高，否决。

### D5: 评估模型独立配置

`settings` 新增评估模型（judge）配置，与生成模型解耦；`eval_task.config_snapshot` 内可覆盖并记录实际使用的评估模型。评估器版本（ragas 版本 + adapter 版本）随结果记录，保证分数可复现。

### D6: 数据模型

五张新表（沿用 `UUIDPrimaryKeyMixin`/`TimestampMixin`、snake_case、`workspace_id` 多租户、JSONB 广泛使用、`String(16)` 状态 + `StrEnum`）：

- `eval_dataset`：name/description/version(int, 递增)/sample_count。
- `eval_sample`：question/question_type(六类枚举)/reference(NULLABLE)/reference_complete/risk_level/doc_scope(JSONB)/source(manual|qa_record|import)/source_ref(JSONB)/status(active|disabled)。
- `eval_task`：dataset_id/dataset_version/status/config_snapshot(JSONB)/stats(JSONB)/created_by。
- `eval_result`：task_id/sample_id + 冗余的 question/question_type/reference/source(offline|online 预留) + 执行轨迹(retrieved_contexts JSONB, response, elapsed_ms, hit_count) + scores(JSONB, 含 no_answer_correct) + reasons(JSONB) + 单样本 status + review_status/review_priority。
- `eval_review`：result_id/reviewer_id/human_scores(JSONB)/veto(bool)/error_types(JSONB 九类)/reason/created_at（支持多轮，disputed 再生成一条）。

人工复核结果用独立 `eval_review` 表而非并入 `eval_result`：复核是多人、多轮、可改判的过程，需审计；`eval_result` 保持「自动评测单一事实」。

### D7: prompt 可注入前置

把 `retrieval_service._SYSTEM_PROMPT` 迁至 `infra/llm/prompts.py` 统一管理并赋予版本常量，评测执行时按快照记录的 prompt 版本读取对应模板。一期不做任意 prompt 文本的运行时注入，因此「改 prompt 对比」以部署版本（prompt 版本）区分，符合方向甲口径。

### D8: 复用 parse_task 异步模式

`eval_task` 服务照搬 `parse_task`：幂等（仅 pending 执行）、Redis 锁 `eval:run:{id}`、`attempt` 防旧覆盖、心跳、失败留痕。Celery 薄任务入口打开 `SessionLocal` → 调 service `execute()`。两阶段内各自用有界并发（控制同时打到生成模型与 judge 模型的请求数），避免压垮模型服务。

### D9: 人工复核触发与统计快照

复核入队条件（三选一命中）：faithfulness < 阈值（默认 0.6，任务可调）、无答案样本却作答（`no_answer_correct=0`）、`risk_level=high`。统计结果在任务完成时固化进 `eval_task.stats`（快照，不做实时聚合），与 `parse_task.stats` 既有模式一致，前端读快照秒开。

## Risks / Trade-offs

- [ragas 依赖 langchain 生态较重，版本升级可能改变指标口径] → 锁定 ragas 版本、adapter 隔离、`eval_result` 记录评估器版本保证可复现。
- [LLM Judge 本身可能误判，尤其保险/金融事实] → 自动指标只作初筛，低分/高风险样本强制人工复核，一票否决兜底；不把 judge 分数当最终事实。
- [context_recall / answer_correctness 分数受标准答案完整度影响] → `reference_complete` 标记 + 允许对参考不全样本在统计时排除这两项。
- [多跳问题在单轮向量召回下天然低分，易被误读为评测错误] → 数据集按六类配比，统计按 question_type 分组，明确多跳为「暴露短板基线」。
- [两阶段中间态显式落库，状态多一层] → 单样本 `status` + 任务 `stats` 计数表达，不引入额外任务级状态。

## Migration Plan

- 全新增、无数据回填（一期数据集人工冷启动）。Alembic 新增五张表，遵循 expand-only 纪律（`add-blue-green-release` D7），迁移只加不删。
- 依赖：`pyproject.toml` 新增 ragas（锁定版本），构建镜像后随蓝绿发布。
- 配置：`settings` 新增评估模型字段（env 提供默认，未配置时评测任务创建阶段提示不可用）。
- 前端：新增页面与路由为纯增量（只增不改），符合蓝绿发布的前端按版本目录只增不改约定。
- 回滚：新增表为 expand-only，回滚无需删表；ragas 依赖随上一镜像回滚即可。

## Open Questions

（无。本期关键决策均已收敛。）
