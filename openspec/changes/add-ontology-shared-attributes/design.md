# Design

## Context

当前属性直接存在 `ontology_class.attributes`（JSONB），`parent_id` 只用于类层级和 Neo4j `:Class` 投影，不参与属性合并。抽取时 `ontology_schema_snapshot()` 取启用类，`ontology_payload()` 把 `row.attributes` 原样交给提示词和校验器；`class_item()` 也直接返回本类属性。见 `backend/app/services/ontology_service.py`、`backend/app/services/extraction_service.py`。

A/B/C/D 是不同实体类，不构成 is-a 关系，不能靠父类继承复用字段。需要新增独立于类层级的“公共属性组”，并保证抽取、校验、标识键计算都看到合并后的有效属性。

## Goals / Non-Goals

**Goals:**

- 工作区级公共属性组的增删改查、启停和引用关系。
- 实体类引用 0..N 个组，有效属性 = 组属性并集 + 本地属性。
- 组变更自动影响后续抽取，并进入本体版本与审计。
- 类详情区分公共属性与本地属性；组列表展示引用类数量。
- 未引用组的现有类完全兼容。

**Non-Goals:**

- 不做类继承属性合并；公共属性组不是父类。
- 不做逐类覆盖公共属性的类型、必填或枚举。
- 不做“抽一次、多类共享同一份结果”。
- 不做关系类型的公共属性组。
- 不改变跨类实体去重规则；不同类仍按 `(class_code, identity_key)` 隔离。
- 不把公共属性组投影成 Neo4j `:Class` 节点。

## Decisions

### 1. 独立表 + 关联表，不把组做成特殊实体类

```
ontology_attribute_group
  id, workspace_id, code, name, description,
  attributes JSONB, version, status, created_by, created_at, updated_at

ontology_class_attribute_group
  class_id, group_id, created_at
  PRIMARY KEY (class_id, group_id)
```

组表使用 `(workspace_id, code)` 唯一约束。关联表 `class_id` 级联删除，`group_id` 使用 `RESTRICT`。关联表不存 workspace_id，工作区一致性由服务层校验。

**为什么不用 `OntologyClass` 当模板**：特殊类会进入 `list_classes()`、抽取快照和 `:Class` 投影，变成可抽取实体，污染本体语义。组只是字段集合，不应拥有实体身份。

**为什么不用 `attribute_group_ids JSONB` 数组**：关联表能提供外键、引用计数和删除保护，避免悬空 id；当前本体规模很小，多一次 join 可接受。

**为什么允许一个类引用多个组**：公共字段常分成“人员基础”“联系方式”等自然分组。组间同码冲突在写入时拒绝，因此合并顺序无关。

### 2. 服务端统一合并，API 区分 local / effective

`OntologyClassItem` 增加：

- `attribute_groups`: 引用组摘要（id、code、name、status、attributes、version）；
- `effective_attributes`: 服务端合并后的完整属性 map。

`attributes` 继续只表示本地属性，也是类更新接口唯一可写的属性集合。

**关键约束**：前端不能把 `effective_attributes` 回填到 `attributes` 再保存，否则第一次编辑就会把公共属性复制成本地属性，复用失效。类表单只提交 `attributes`（本地）+ `attribute_group_ids`。

合并规则：

```
effective = {}
for group in referenced_groups (按 code 排序):
    for code, def in group.attributes:
        if code in effective: -> 写入路径 409
        effective[code] = def
for code, def in class.attributes:
    if code in effective: -> 写入路径 409
    effective[code] = def
```

读取存量数据用 lenient 模式；历史脏数据若出现同码，本地属性优先并记录 warning，保证列表接口不 500。写入路径严格拒绝。

### 3. 组更新做跨类预检

组更新可能让引用类出现三类问题：

1. 新增属性与某个类的本地属性或其他组属性同码；
2. 删除/重命名了某个类正在使用的标识键；
3. 合并后有效属性超过 `MAX_ATTRIBUTES`（30）。

`update_attribute_group()` 在同一事务内加载所有引用类及其其他组，按“拟议组属性 + 其他组 + 本地属性”重算每个类的有效 schema，收集违规类并返回 409：

```json
{
  "message": "公共属性组更新会导致 2 个实体类冲突",
  "data": {
    "classes": [
      {"code": "dept_a_employee", "reason": "attribute_conflict", "attribute": "employee_no"},
      {"code": "dept_b_employee", "reason": "identity_key_missing", "attribute": "employee_no"}
    ]
  }
}
```

只有全部引用类通过才写库并递增组版本。组创建时校验属性数量、编码唯一和 `AttributeDef` 契约。

### 4. 删除/停用组必须显式解除引用

- 删除：被引用时 409 并列出类编码；未被引用才物理删除并审计。
- 停用：仍被引用时 409，避免有效 schema 静默少字段；先解除引用再停用。
- 组编码创建后不可修改；名称、描述、属性、状态可改。属性编码可改，但按“删除旧码 + 新增新码”处理，因此会触发标识键预检。

这比“停用后自动从有效 schema 移除”保守，但能避免抽取提示词悄悄变化而无人察觉。

### 5. 版本沿用 max 规则，组版本纳入计算

`OntologyRepository.current_version()` 目前取类与关系类型的最大版本。新增组后改为同时取 `OntologyAttributeGroup.version` 的最大值。

- 组创建/更新时 `version = current_version + 1`；
- 类创建/更新仍按原规则递增；
- 抽取任务记录的 `ontology_version` 因此能反映组变更；
- 组更新不逐个 bump 引用类的 `version`，因为类的本地定义没变，有效 schema 变化由组版本表达。

已知限制：现有 max 规则下，删除版本号最高的行可能让 `current_version` 回退。类/关系删除已存在该问题；本变更不引入独立版本表，避免扩大范围。删除未被引用的组不影响任何类 schema，因此接受该限制。

### 6. 抽取层只改 payload 组装

新增 `attribute_group_snapshot(db, workspace_id)`，返回 `class_id -> [enabled group rows]`。`_frozen_ontology()` 取类/关系后加载组映射，`ontology_payload()` 增加可选参数：

```python
ontology_payload(classes, relations, class_groups=None)
```

每个类的 `attributes` 改为合并后的有效属性，`identity_keys` 保持不变。这样：

- `prompt_projection()` 不用改，提示词自然包含公共属性；
- `coerce_attributes()` 不用改，类型/枚举/必填校验自然生效；
- 标识键仍由类自己定义，可以引用公共属性；
- 现有调用 `ontology_payload(classes, relations)` 保持兼容。

`ontology_schema_snapshot()` 的签名不变，避免影响 `trigger_extraction()`；组快照通过独立函数获取。图库投影不感知组，`resync()` 不变。

### 7. API 与 UI

新增接口：

| 方法 | 路径 | 权限 |
| --- | --- | --- |
| GET | `/ontology/attribute-groups` | `graph:read` |
| POST | `/ontology/attribute-groups` | `ontology:manage` |
| PATCH | `/ontology/attribute-groups/{id}` | `ontology:manage` |
| DELETE | `/ontology/attribute-groups/{id}` | `ontology:manage` |

类创建/更新请求增加 `attribute_group_ids: list[UUID]`（创建默认空，更新缺省表示不变）。类响应增加 `attribute_groups` 和 `effective_attributes`。组列表响应带 `class_count`，组详情/列表带 `version`。

前端 `OntologyView` 增加第三个 tab“公共属性”，复用 `AttributeEditor` 管理组属性；实体类弹窗增加多选组、公共属性只读预览，以及覆盖公共+本地的标识键选择器。为避免两个编辑器同时维护 `identity_keys`，类弹窗中的 `AttributeEditor` 只编辑本地属性、不显示勾选列，标识键改由一个独立多选控件承担；选项来自 `effective_attributes` 并标注来源。组表格展示属性数、引用类数、状态和版本。

### 8. 兼容与迁移

- 现有类的 `attributes` 继续作为本地属性；未引用组时 `effective_attributes == attributes`。
- 新增请求字段有默认值，旧客户端不传 `attribute_group_ids` 不会破坏。
- 新增响应字段是 additive，不改变既有字段语义。
- 不需要数据回填；历史实体和已完成抽取任务不修改。
- 数据库迁移只新增两张表、索引和约束，基于当前 head `f7a2c9e14b06`；回滚删除新表（会丢失组配置，但不动类数据）。

## Risks / Trade-offs

- **[版本回退]** 删除最高版本的行会让 `current_version` 回退 → 现有 max 机制的已知限制；本变更不扩展为独立版本表。
- **[提示词膨胀]** 多个类共享大量属性会让每个类的提示词变长 → 有效属性仍受 `MAX_ATTRIBUTES=30` 限制，超限在组更新/类保存时拒绝。
- **[并发改组]** 两个管理员同时改组可能都通过预检 → 依赖数据库事务；组更新写库前重新读取并校验，冲突时后提交者失败。极端并发下可后续加行锁。
- **[UI 误保存]** 前端把 effective 当 local 提交会复制公共属性 → API 响应明确区分，类表单只提交本地 `attributes`；测试覆盖“编辑后公共属性未被复制”。
- **[标识键误删]** 解除组引用导致标识键失效 → 后端 409，前端保存前按有效属性过滤并提示。
- **[跨工作区引用]** 组 id 可能来自其他 workspace → 服务层按 workspace 查询，查不到返回 404，关联表不暴露跨租户数据。

## Migration Plan

1. 新增 Alembic 迁移：`ontology_attribute_group`、`ontology_class_attribute_group`、唯一约束/索引/外键。
2. 部署后端（新表、模型、服务、API、抽取 payload）。
3. 部署前端（组管理、类表单组选择、有效属性展示）。
4. 现有类无需迁移；管理员按需创建组并给类挂载。
5. 回滚：应用回滚到旧版本后，可删除两张新表；类的本地 `attributes` 未被修改，旧版本仍可工作。
