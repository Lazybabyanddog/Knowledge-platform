# Proposal

## Why

当前每次问答都会走完整的检索与生成链路，即使同一问题被反复提问；`qa_record` 已保留问题向量与反馈，但只用于低置信治理，高频且质量稳定的问答没有被沉淀复用。Redis 目前只承载锁，没有业务结果缓存。需要把这类问答经人工确认后发布为 FAQ，并在问答主链路优先命中，减少重复检索与生成开销。

## What Changes

- 新增 FAQ 候选生成：基于近 30 天 `completed` 的 `qa_record`，按工作空间与密级分组，排除硬信号与 `user_dislike`，用 `question_vec` 语义聚类；簇内次数达到阈值后形成候选。
- 新增 FAQ 管理：具备 `qa:manage` 的管理员可查看候选、编辑答案与来源快照、发布、下架与重新发布；发布后的权威数据写入 PostgreSQL。
- 新增 FAQ 主链路命中：`/retrieval/ask` 在检索前先做规范化 hash 精确匹配，未命中时用同一次 embed 结果做向量近邻匹配；命中后复用现有 SSE 返回答案，`done` 事件携带 `faq_id`，不写 `qa_record`，只写轻量的 `faq_hit_log`。
- 新增 FAQ 缓存：Redis 作为可丢失加速层，PostgreSQL 提交后删除缓存键，读未命中时回填；Redis 故障时降级查询 PostgreSQL 或继续走 RAG，不阻塞问答。缓存键必须包含工作空间、密级与版本维度。
- 复用 embed：FAQ 语义匹配未命中时，已生成的向量继续供现有 RAG 使用，不重复调用向量模型。
- 新增过期标记：来源文档改版或下架时，只把关联 FAQ 标记为“可能过期”，不自动删除答案，由管理员复核后再发布或下架。
- 新增可配置口径：候选时间窗、聚类相似度、最小提问次数、FAQ 命中阈值与缓存 TTL 均可通过配置调整。
- 无 **BREAKING** 变更：现有 RAG 路径的 `done.qa_record_id` 保持不变；FAQ 命中新增 `faq_id`，前端在没有 `faq_id` 时保持原有反馈条行为。

## Capabilities

### New Capabilities

- `faq-cache`: 高频问答沉淀为 FAQ 候选、人工确认发布、问答主链路命中以及 PostgreSQL/Redis 缓存协同的完整行为。

### Modified Capabilities

无。现有 `rag-query-rewrite`、`rag-rewrite-workbench`、`extraction-checkpoint` 与 `task-retry-and-recovery` 的需求不变。

## Impact

- 后端：新增 `app/api/v1/faq.py`、`app/schemas/faq.py`、`app/services/faq_service.py`、`app/infra/db/models/faq.py`、`app/infra/db/repositories/faq_repository.py`、`app/infra/cache/faq_cache.py`，并修改 `app/api/v1/retrieval.py` 的 ask 前置逻辑、`app/api/v1/router.py` 与配置。
- 数据：新增 FAQ 候选、FAQ 条目与命中日志相关表；为规范化问法哈希和 FAQ 向量建立索引；不修改 `qa_record`、`qa_issue` 的既有字段。
- 权限：管理端复用已有 `qa:manage`，不新增权限码，避免额外的权限迁移与前端权限字典改动。
- 前端：新增 FAQ 管理页面与 API 封装；`AskView` 在 `done` 事件有 `faq_id` 时不展示针对 `qa_record` 的反馈入口。
- 依赖：复用现有 PostgreSQL + pgvector、Redis 与 Celery；不引入 Neo4j 双写，不引入新的基础设施。
- 运维：新增 expand-only 迁移；蓝绿发布期间缓存键带版本维度；TTL 仅作为兜底，不承担主失效机制。
