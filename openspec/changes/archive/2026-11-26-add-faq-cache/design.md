# Design

## Context

当前 `POST /api/v1/retrieval/ask` 先做向量召回，创建 `qa_record`，在 SSE 流结束后回填答案并进入低置信判定。`qa_record.question_vec` 与 `qa_feedback` 已经提供了语义聚类和质量信号，但 `qa_issue` 只接收带硬信号的低置信记录，语义上不适合作为高频优质问答池。

Redis 已有单例客户端，但仅用于登录锁定、任务锁、心跳与发布锁，没有业务结果缓存范式。蓝绿发布期间新旧代码共享 Redis，迁移门禁只允许 expand。PostgreSQL 是业务状态唯一真相，Neo4j 不保存同一份业务数据。

## Goals / Non-Goals

**Goals:**

- 用现有 `qa_record` 与向量能力批量发现高频且质量稳定的问答
- 通过人工确认闸门发布 FAQ，避免低质量答案被永久缓存
- 在 ask 主链路优先命中 FAQ，同时保持 SSE 契约对前端基本透明
- 让 PostgreSQL 保持权威，Redis 只承担可丢失的加速层
- FAQ 命中不污染 `qa_record` 的高频统计

**Non-Goals:**

- 不做全自动发布，也不做 LLM 自动改写 FAQ 答案
- 不新增 `faq:manage` 权限，管理端复用 `qa:manage`
- 不在 Neo4j 中写入 FAQ，不与 Neo4j 双写同一份数据
- 不做多轮对话 FAQ，也不在首期提供针对 FAQ 命中的点赞/点踩
- 不做实时聚类，候选生成放在定时任务中
- 不在文档改版时自动删除已发布 FAQ，只标记过期并等待人工复核

## Decisions

### D1 数据模型

新增四类表，全部以工作空间与密级作为基础隔离维度：

```text
faq_candidate
  workspace_id, sensitivity, representative_question, question_vec
  answer, sources(JSONB), hit_count, dislike_count
  status(draft|published|rejected), first_seen_at, last_seen_at
  published_faq_id, created_at, updated_at

faq_entry
  workspace_id, sensitivity, question, answer, sources(JSONB)
  status(published|offline), version, stale_reason
  published_by, published_at, created_at, updated_at

faq_alias
  faq_id, workspace_id, sensitivity
  normalized_question, question_hash, question_vec
  created_at

faq_hit_log
  faq_id, workspace_id, user_id, match_type(exact|semantic)
  question, created_at
```

- `faq_alias` 让一条 FAQ 可以拥有多个问法：候选簇中的代表问法和其他成员问法都可登记为别名。精确匹配命中别名，语义匹配也在别名向量上做近邻查询。
- `question_hash` 唯一约束限定在 `(workspace_id, sensitivity, question_hash)`，避免跨空间或跨密级误命中。
- `faq_entry.sources` 保存发布时确认过的来源快照；另建 `faq_source_document(faq_id, document_id)` 关联表，便于文档改版时反查受影响 FAQ。
- `faq_hit_log` 只做统计与复核，不参与候选计数。

### D2 候选生成放在定时任务，不进入问答同步写路径

Celery beat 按配置周期性执行候选生成。处理顺序：

```text
qa_record(completed, 时间窗内)
   -> 按 workspace_id + sensitivity 分组
   -> 排除 hard reasons / user_dislike / 非 completed
   -> 规范化文本精确计数
   -> 剩余记录按 question_vec 贪心归簇
   -> 簇内次数 >= 阈值 -> upsert faq_candidate
```

- 先做精确计数，能把完全相同的问法低成本聚起来，减少向量比较量。
- 语义归簇沿用 `qa_issue` 的“以簇代表做增量匹配”思路，而不是两两聚类；相似度默认 `0.95`，比低置信归簇更保守。
- 任务 MUST 幂等：同一时间窗与同一工作空间重复执行不应产生重复候选，使用 `(workspace_id, sensitivity, window_start, representative_hash)` 作为 upsert 键。
- 点赞只作为候选排序权重，不作为硬门槛，因为反馈率通常很低。

### D3 匹配顺序与 embed 复用

```text
ask 请求
   |
   v
权限检查 -> 规范化问法 + hash
   |
   +--> 精确别名命中 ------------------> FAQ 答案
   |
   v
embed 一次
   |
   +--> 别名向量近邻命中 -------------> FAQ 答案
   |
   v
复用同一向量进入现有 RAG
```

- 规范化规则固定为：去除首尾空白、折叠连续空白、统一中英文标点、转小写；该规则对精确匹配与别名写入必须一致。
- 精确命中发生在模型配置检查之前，因此即使生成模型不可用，已缓存 FAQ 仍可回答。语义命中需要向量模型；模型缺失时跳过语义匹配，继续原有 RAG 的错误处理。
- 语义匹配阈值默认 `0.95`，只允许命中 `status=published` 的 FAQ，并下推 workspace 与可见密级过滤。
- 语义未命中时不丢弃已生成的向量，直接传给 `RetrievalService`，避免重复 embed。

### D4 缓存键与失效

```text
faq:v1:exact:<workspace>:<sensitivity>:<question_hash>
faq:v1:semantic:<workspace>:<sensitivity>:<question_hash>
faq:v1:keys:<faq_id>            -> 该 FAQ 关联的所有键
```

- `v1` 是缓存结构版本；蓝绿发布可通过配置 bump 到 `v2`，避免共享 Redis 时新旧键互相污染。
- 读取采用 cache-aside：命中直接返回；未命中查权威存储并 `SETEX` 回填；缓存异常只记告警并降级，不回滚问答。
- 发布、编辑、下架、重新发布时，在 PG 事务提交成功后删除 `faq:v1:keys:<faq_id>` 中登记的全部键，再删除该集合本身。
- TTL 默认 3600 秒，仅作为崩溃恢复兜底，不承担主失效职责。
- 首期不引入 single-flight；热点 FAQ 在失效后会有一次并发回源，压测有需要再加进程内锁。

### D5 ask 链路与 SSE 契约

- FAQ 命中后仍走 SSE：`sources` 使用发布时确认的来源快照，`delta` 一次性发送完整答案，`done` 携带 `faq_id` 与 `match_type`。
- FAQ 命中的 `done` 不携带 `qa_record_id`；前端据此不渲染问答反馈条。
- 审计仍写入现有问答审计，只记录问题摘要与命中信息，并额外标注 `faq_hit`，不改变 `qa_record` 的既有内容。
- 普通 RAG 路径的 `done.qa_record_id` 保持不变，因此现有前端无需修改未命中分支。

### D6 权限与过期标记

- 候选列表、确认、编辑、发布、下架、别名维护都使用 `qa:manage`；不需要新增权限码或权限迁移。
- 文档发布新版本、删除或退出发布态时，通过 `faq_source_document` 反查 FAQ，写入 `stale_reason`，但不改 `status`，也不主动清缓存。
- 治理者重新发布时清除 `stale_reason` 并触发缓存失效；下架则同时清缓存。

### D7 配置

| 配置 | 默认值 | 作用 |
| --- | --- | --- |
| `faq_enabled` | `false` | 总开关，发布初期关闭 |
| `faq_window_days` | `30` | 候选统计时间窗 |
| `faq_cluster_similarity` | `0.95` | 候选语义归簇阈值 |
| `faq_min_hit_count` | `5` | 形成候选的最小次数 |
| `faq_match_similarity` | `0.95` | 命中语义阈值 |
| `faq_cache_ttl_seconds` | `3600` | 缓存兜底 TTL |
| `faq_candidate_schedule` | 每日一次 | 候选任务调度 |

## Risks / Trade-offs

- **语义误命中** → 命中阈值设为 0.95，且只允许已发布 FAQ 参与；命中日志可被治理者复核，发现误命中后立即下架。
- **答案过期** → 来源变更只标记“可能过期”，不自动删除；管理员重新发布或下架，TTL 作为最后兜底。
- **缓存击穿** → 首期接受失效后的一次回源；若压测发现问题，再加单飞锁。
- **别名与键膨胀** → 每条 FAQ 限制别名数量，缓存键统一登记到 `faq:v1:keys:<faq_id>` 以便完整清理。
- **候选任务成本** → 先精确计数再向量归簇，限定时间窗与工作空间批次，向量列使用 HNSW 索引。
- **精确命中绕过模型配置检查** → 这是有意的降级能力；审计必须标注 `faq_hit`，避免与正常生成混淆。
- **蓝绿共享 Redis** → 缓存键带结构版本，发布时通过配置切换版本，旧版本键靠 TTL 自然过期。

## Migration Plan

1. 新增 expand-only 迁移，创建 `faq_candidate`、`faq_entry`、`faq_alias`、`faq_hit_log` 与来源关联表及索引；不新增权限行。
2. 部署代码时保持 `faq_enabled=false`，此时 ask 链路与现有行为完全一致。
3. 在低风险环境开启定时任务，先生成候选并人工审核一批 FAQ。
4. 按环境逐步开启 `faq_enabled`，观察命中率、误命中反馈与缓存降级次数。
5. 回滚时只需把 `faq_enabled` 设回 `false`；表与数据保留，不做破坏性迁移。

## Open Questions

- 是否需要为 FAQ 命中提供“这条是否解决了问题”的轻量反馈？首期不做，命中日志只记录客观事件。
- 过期 FAQ 是否要在未来由模型基于新文档自动重生成答案？首期不做，避免引入新的质量风险。
