# Proposal

## Why

平台的 RAG 检索问答链路（向量召回 + 单轮生成）已经建成，但始终缺少一套可量化的质量度量与回归闭环：改 top-k、换 prompt、调 chunk 策略之后，无法客观回答「这次改动是变好了还是变坏了」。在保险、金融场景下，幻觉与关键事实错误是零容忍问题，单靠 LLM 自动判断不足以定论，必须辅以业务专家人工复核。当前既没有评测数据集，也没有执行/度量/复核的载体，质量演进完全靠主观感觉。

## What Changes

新增一个**离线 RAG 评测模块**（本期只做离线，线上抽样评测排期二期）：

- **评测数据集管理**：`eval_dataset` / `eval_sample` 两级模型，支持人工录入、CSV/Excel 批量导入，以及从现有问答记录（`qa_record`）回灌补标准答案。样本含问题类型（事实性/多条件/多跳/模糊/长问题/无答案）、风险等级、标准答案完整度等元数据。
- **评测任务执行**：`eval_task` 复用 `parse_task` 的异步执行模式（状态机 + Celery + Redis 锁 + attempt 防旧覆盖）。采用**两阶段落库**——阶段 1 逐条执行 RAG 并落执行轨迹，阶段 2 逐条跑 RAGAS 指标回填分数，两阶段解耦使评估可单独重跑而不重付生成成本。
- **自动指标（RAGAS）**：引入 ragas 库，用薄 adapter 将现有 `provider` 包装为 ragas 认识的 LLM/Embedding 接口。指标覆盖 faithfulness / context_precision / context_recall（核心）+ answer_correctness / answer_relevancy（默认开可关）。**无答案问题**走独立口径（正确行为是拒答），不跑 RAGAS 五件套。
- **人工复核工作台**：低分/高风险/无答案作答样本自动进入复核队列，业务专家按四维（正确性/完整性/相关性/可用性，0-2 分，总分 8）评分，关键业务事实错误一票否决，并标注九类错误归因。复核通过的高价值样本可回流数据集。
- **统计分析与回归对比**：任务完成时聚合结果固化进 `eval_task.stats`（快照）；支持选两个任务做指标 diff，定位分数上升/下降样本。
- **评测配置快照**：`eval_task` 用 JSONB 快照记录被测配置（top_k、FAQ 开关、生成模型、prompt 版本等）与评估器配置，不引入全局「RAG 版本」实体。

**本期明确不做**（记录于 scope，避免范围蔓延）：线上抽样评测（`eval_result` 预留 `source` 字段以兼容二期）、评测数据集自动生成、多版本并行对比。

## Capabilities

### New Capabilities

- `rag-evaluation`: 离线 RAG 评测能力，覆盖评测数据集管理、评测任务执行与 RAGAS 指标计算、无答案问题口径、人工复核、统计分析与回归对比。

### Modified Capabilities

（无。本变更纯新增，不改动既有 spec 的行为需求。）

## Impact

- **数据库**：新增 `eval_dataset`、`eval_sample`、`eval_task`、`eval_result`、`eval_review` 五张表（Alembic 迁移，遵循既有 expand-only 纪律）。
- **依赖**：新增 `ragas`（复用项目已存在的 `langchain>=0.2` 生态）。
- **配置**：新增评估模型（judge LLM）配置，与生成模型解耦，评测任务内可覆盖。
- **代码**：新增评测 domain/service/repository、Celery 评测任务、ragas adapter、评测 API 路由；前端新增评测数据集、评测任务、人工复核工作台、统计分析页面与路由/权限。
- **前置小改**：为支持「改 prompt 对比」，`retrieval_service` 的 `_SYSTEM_PROMPT` 需从常量改为可注入（否则 prompt 版本只能以代码版本近似记录）。
