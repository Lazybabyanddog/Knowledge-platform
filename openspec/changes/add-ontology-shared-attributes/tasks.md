# Tasks

## 1. 数据模型与迁移

- [x] 1.1 新增 `OntologyAttributeGroup` 与 `OntologyClassAttributeGroup` 模型（唯一约束、状态检查、`RESTRICT`/`CASCADE` 外键），并在 `backend/app/infra/db/models/__init__.py` 导出；验证 `python -c "from app.infra.db.models import OntologyAttributeGroup, OntologyClassAttributeGroup"` 成功
- [x] 1.2 新增 Alembic 迁移（`down_revision = "f7a2c9e14b06"`），创建两张表、唯一约束、索引和外键；验证 `python -m pytest tests/test_check_migrations.py -q` 通过，且 `python -m alembic check` 无模型漂移

## 2. 公共属性组后端基础

- [x] 2.1 在 `backend/app/schemas/ontology.py` 增加组的创建/更新/列表/详情 schema，以及类响应使用的组摘要和 `effective_attributes` 字段；验证 schema 导入和字段校验测试通过
- [x] 2.2 在 `backend/app/infra/db/repositories/ontology_repository.py` 增加组 CRUD、类-组关联、引用计数、按类批量加载组的方法；验证新增仓储测试覆盖创建、查询、替换关联和引用计数
- [x] 2.3 在 `backend/app/services/ontology_service.py` 实现组创建/列表/编辑/删除/停用，包含编码唯一、属性契约、审计和版本递增；验证集成测试覆盖组生命周期、重复编码和非法属性
- [x] 2.4 增加 `/ontology/attribute-groups` 路由和 `ontology.attribute_group_*` 审计动作，接入 `graph:read` / `ontology:manage` 权限；验证 API 测试覆盖 200/201/204/403/409

## 3. 实体类引用与有效属性

- [x] 3.1 实现严格/宽松两种属性合并函数，严格模式拒绝组间、组与本地同码，宽松模式本地优先并记录 warning；验证单元测试覆盖合并顺序、冲突和空组
- [x] 3.2 扩展类创建/更新请求与服务：校验 `attribute_group_ids` 存在、启用、同 workspace，保存关联，校验有效属性数量、编码冲突和标识键子集；验证集成测试覆盖挂载、解除、组间冲突和标识键失效
- [x] 3.3 扩展类列表/详情响应，区分 `attributes`（本地）、`attribute_groups`、`effective_attributes`，批量加载组避免 N+1；验证 API 测试断言四个部门类共享属性且各自本地属性不丢失
- [x] 3.4 为类更新审计补充引用组编码和有效属性数量；验证审计查询能查到挂载/解除组记录

## 4. 组变更治理与传播

- [x] 4.1 实现组更新跨类预检：新增属性与引用类本地/其他组冲突、删除标识键属性、有效属性超过 30，任一项失败返回 409 并列出类编码；验证测试覆盖三类冲突和成功传播
- [x] 4.2 实现组删除/停用的引用保护，错误信息包含受影响类；验证测试覆盖被引用时 409、解除引用后成功删除/停用
- [x] 4.3 将组版本纳入 `current_version()`，组创建/更新后抽取任务能记录新的本体版本；验证测试断言组更新前后 `current_version` 变化且旧任务版本不变

## 5. 抽取集成

- [x] 5.1 新增 `attribute_group_snapshot(db, workspace_id)`，在 `_frozen_ontology()` 加载组映射，并让 `ontology_payload()` 接受可选 `class_groups` 参数；验证单元测试覆盖无组时行为不变、有组时有效属性合并
- [x] 5.2 验证提示词投影、`coerce_attributes()` 和标识键计算使用合并后的属性；验证集成测试覆盖公共属性进入提示词、类型/必填校验和公共属性标识键
- [x] 5.3 确认公共属性组不进入 Neo4j `:Class` 投影、`resync()` 和关系端点校验；验证现有图谱投影测试全绿

## 6. 前端公共属性组管理

- [x] 6.1 在 `frontend/src/api/types.ts` 和 `frontend/src/api/ontology.ts` 增加组类型、组 CRUD 和类新增字段；验证 `npm run type-check` 通过
- [x] 6.2 在 `OntologyView.vue` 增加“公共属性”tab、组列表（属性数/引用类数/状态/版本）和组新建/编辑弹窗，复用 `AttributeEditor`；验证 `npm run type-check` 与 `npm run build` 通过
- [x] 6.3 实现组删除/停用确认和 409 错误展示，被引用时提示受影响类；验证手工场景：被引用组删除失败、解除后可删除
- [x] 6.4 更新 `README.md` 的本体章节，说明公共属性组与本地属性的配置流程；验证文档步骤与页面操作一致

## 7. 前端实体类表单

- [x] 7.1 在类新建/编辑弹窗增加公共属性组多选，计算并展示公共属性只读预览和有效属性数量；验证 `npm run type-check` 通过
- [x] 7.2 增加覆盖公共+本地的标识键多选，保存时只提交本地 `attributes` 和 `attribute_group_ids`；验证手工场景：编辑后公共属性未被复制成本地属性，公共属性可作为标识键
- [x] 7.3 在类列表展示公共属性/本地属性数量和组标签；验证 `npm run build` 通过

## 8. 集成验证

- [x] 8.1 运行后端全量检查：`python -m ruff check app tests`、`python -m pytest tests -q`、`python -m alembic check`；验证全部通过
- [x] 8.2 运行前端检查：`npm run type-check`、`npm run build`；验证全部通过
- [x] 8.3 手工端到端验证：创建 `person_base`，挂到部门 A/B/C/D，分别添加业务属性，触发一次抽取，改组后确认新抽取生效且历史结果不变，并验证删除/停用保护

## Workflow follow-up

- 实现完成后按项目评审要求归档该变更。
- 归档后验证 `openspec/specs/knowledge-graph/spec.md` 包含公共属性组要求。
