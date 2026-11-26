# Tasks

## 1. 配置与数据模型

- [x] 1.1 在 `backend/app/core/config.py` 增加 `faq_enabled`、`faq_window_days`、`faq_cluster_similarity`、`faq_min_hit_count`、`faq_match_similarity`、`faq_cache_ttl_seconds`、`faq_candidate_schedule` 及默认值，并验证配置加载测试通过
- [x] 1.2 新增以 `c8e1a4f92b73` 为 `down_revision` 的 expand-only 迁移，建立 `faq_candidate`、`faq_entry`、`faq_alias`、`faq_hit_log`、`faq_source_document` 与索引，并验证 `python scripts/check_migrations.py` 通过且 `alembic upgrade head` 成功
- [x] 1.3 新增对应 ORM 模型并在 `app/infra/db/models/__init__.py` 登记，并验证导入与映射冒烟测试通过

## 2. 仓储与缓存基础

- [x] 2.1 实现 FAQ 仓储的候选 upsert、别名写入、发布/下架、可见性过滤、命中日志写入与来源关联查询，并验证仓储层单元测试覆盖跨空间与跨密级过滤
- [x] 2.2 实现 `faq:v1` 版本化缓存键、精确/语义键登记、读取回填、批量失效与 Redis 异常降级，并验证使用假 Redis 的单元测试覆盖命中、未命中与异常路径

## 3. 候选生成与过期标记

- [x] 3.1 实现统一的问法规范化与哈希工具，并验证测试覆盖首尾空白、连续空白、中英文标点与大小写
- [x] 3.2 实现候选生成服务：时间窗过滤、硬信号与不认可排除、精确计数、语义贪心归簇、幂等 upsert，并验证基于种子 `qa_record` 的单元测试产生预期候选
- [x] 3.3 接入 Celery beat 周期任务并通过任务注册与执行一次的测试验证调度可用
- [x] 3.4 实现文档改版/下架时的 FAQ 来源反查与 `stale_reason` 标记，并验证集成测试中文档版本变化后 FAQ 被标记但未自动下架

## 4. 管理 API 与权限

- [x] 4.1 新增 FAQ schema 与 API：候选列表/详情、确认编辑发布、驳回、重开、FAQ 列表/详情、下架、别名维护、命中日志查询，并验证 `qa:manage` 依赖拒绝普通用户
- [x] 4.2 在路由汇总中挂载 FAQ 路由并为发布、下架、重新发布写入审计，并验证集成测试能读到对应审计记录
- [x] 4.3 确保所有管理接口下推 workspace 与可见密级过滤，并验证跨空间详情与超密级对象返回未找到

## 5. ask 主链路命中

- [x] 5.1 在 `/retrieval/ask` 中实现 FAQ 前置匹配：规范化精确命中优先，未命中时 embed 一次做语义近邻，且过滤 workspace 与可见密级，并验证单元测试覆盖两种匹配方式
- [x] 5.2 让 FAQ 命中复用 SSE 的 `sources`、`delta`、`done` 事件，`done` 携带 `faq_id` 与 `match_type` 且不携带 `qa_record_id`，并验证集成测试可解析这些字段
- [x] 5.3 为 FAQ 命中写入 `faq_hit_log` 与 `faq_hit` 审计，不写入 `qa_record` 或治理队列，并验证数据库断言成立
- [x] 5.4 保持未命中时的 RAG 路径与模型配置检查不变，并验证现有 retrieval 测试全部通过

## 6. 缓存一致性与降级

- [x] 6.1 将读取路径接为 cache-aside，并在发布、编辑、下架、重新发布提交后清理对应缓存键，并验证集成测试中编辑后返回新答案
- [x] 6.2 验证 Redis 不可用时系统直接查权威存储或继续 RAG，且返回正常 SSE 而非 500
- [x] 6.3 通过配置切换缓存结构版本并验证蓝绿场景下新旧键互不覆盖

## 7. 前端接入

- [x] 7.1 新增 FAQ API 封装、管理路由与页面，使用 `qa:manage` 守卫入口，并验证 `npm run type-check` 与 `npm run build` 通过
- [x] 7.2 更新 `AskView` 处理 `done.faq_id`，在 FAQ 命中时不展示问答反馈条，并验证相关前端测试与构建通过

## 8. 集成验收

- [x] 8.1 增加端到端集成测试：生成问答记录、生成候选、发布 FAQ、ask 命中、写入命中日志、下架后不再命中，并验证 `pytest` 通过
- [x] 8.2 运行后端 `pytest` 与前端 `npm run type-check`、`npm run build`，并验证全部通过
- [x] 8.3 在 `README.md` 与部署说明中补充 FAQ 配置项、开关步骤与回滚方式，并验证文档内容与实际配置一致
