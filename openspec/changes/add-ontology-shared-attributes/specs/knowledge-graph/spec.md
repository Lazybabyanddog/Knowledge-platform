# Spec Delta

## Purpose

让多个不存在继承关系的实体类复用同一组属性定义，同时保留各自的业务属性与约束，避免重复配置和 schema 漂移。

## ADDED Requirements

### Requirement: 公共属性组管理

系统 SHALL 允许管理员在工作区内创建、编辑、停用和删除公共属性组。每个组 SHALL 包含稳定编码、名称、描述、属性定义集合和状态。组编码在创建后不可修改，且在同一工作区内唯一。

公共属性组的属性定义 SHALL 使用与实体类属性一致的字段语义（编码、名称、类型、必填性、描述、枚举值等）。

系统 SHALL 拒绝删除或停用仍被实体类引用的公共属性组，并返回受影响实体类信息。

#### Scenario: 创建公共属性组

- **WHEN** 管理员创建编码为 `person_base`、包含 `name`、`employee_no`、`company_email` 三个属性的公共属性组
- **THEN** 系统保存该组，后续实体类可以选择引用它

#### Scenario: 组编码重复

- **WHEN** 管理员创建一个已存在的组编码 `person_base`
- **THEN** 系统返回 409，提示组编码已存在

#### Scenario: 删除被引用的组

- **WHEN** 公共属性组 `person_base` 已被实体类 A、B 引用，管理员尝试删除它
- **THEN** 系统返回 409，并列出实体类 A、B

#### Scenario: 停用被引用的组

- **WHEN** 公共属性组 `person_base` 仍被实体类引用，管理员尝试停用它
- **THEN** 系统返回 409，要求先解除所有引用

### Requirement: 实体类引用公共属性组

系统 SHALL 允许实体类在创建和更新时引用零个或多个启用的公共属性组。

实体类的有效属性 SHALL 等于所有引用组的属性与类本地属性的并集。系统 SHALL 拒绝以下情况：

- 两个被引用组包含相同属性编码；
- 公共属性与类本地属性编码相同；
- 解除组引用后，类的标识键不再属于有效属性；
- 通过实体类更新接口改写公共属性的定义。

公共属性在实体类中 SHALL 为只读；实体类只能编辑自己的本地属性。实体类 SHALL 保留独立的标识键，标识键可以引用公共属性，也可以引用本地属性。

#### Scenario: 多个类共享公共属性

- **WHEN** 部门 A/B/C/D 四个实体类都引用 `person_base`，并各自添加不同的业务属性
- **THEN** 四个类的有效属性都包含 `name`、`employee_no`、`company_email`，同时各自保留自己的业务属性

#### Scenario: 属性编码冲突

- **WHEN** 实体类 A 已有本地属性 `employee_no`，管理员又让它引用包含 `employee_no` 的 `person_base`
- **THEN** 系统返回 409，提示属性编码冲突，且类定义不发生变更

#### Scenario: 组间属性编码冲突

- **WHEN** 实体类 A 同时引用 `person_base` 和另一个也包含 `employee_no` 的组
- **THEN** 系统返回 409，提示两个组存在重复属性编码

#### Scenario: 解除引用导致标识键失效

- **WHEN** 实体类 A 使用公共属性 `employee_no` 作为标识键，管理员解除对 `person_base` 的引用
- **THEN** 系统返回 409，提示标识键将不再属于有效属性

#### Scenario: 公共属性不可在类内改写

- **WHEN** 实体类 A 引用 `person_base` 后，尝试通过类更新接口把 `company_email` 改为非必填
- **THEN** 系统拒绝该修改；类的必填约束仍以公共属性组为准

### Requirement: 抽取使用有效属性

系统 SHALL 在抽取快照、抽取提示词和抽取结果校验中使用实体类的有效属性。

公共属性 SHALL 参与字段类型、枚举值、必填性和标识键校验。公共属性组的修改 SHALL 影响后续抽取，但 SHALL NOT 回填历史实体或修改已完成抽取任务的结果。

#### Scenario: 抽取包含公共属性

- **WHEN** 部门 A 的实体类引用 `person_base` 并添加业务属性 `project_role`
- **THEN** 抽取该类的提示词包含 `name`、`employee_no`、`company_email` 和 `project_role`
- **THEN** 抽取结果按这些属性的定义进行校验

#### Scenario: 公共属性作为标识键

- **WHEN** 部门 A 的实体类把公共属性 `employee_no` 设为标识键
- **THEN** 抽取结果可以使用 `employee_no` 计算实体身份

#### Scenario: 改组只影响后续抽取

- **WHEN** 管理员把 `person_base` 中的 `company_email` 改为必填，并触发一次新的抽取
- **THEN** 新抽取按必填规则校验
- **THEN** 此前已完成的抽取结果保持不变

### Requirement: 变更传播与治理

系统 SHALL 在公共属性组更新时递增该组版本，并使工作空间本体版本反映该变化。

系统 SHALL 在组更新导致任一引用类出现属性编码冲突或标识键失效时拒绝更新，并列出冲突的实体类。

系统 SHALL 记录公共属性组创建、更新、停用和删除的审计日志，并记录受影响的实体类。

系统 SHALL 在实体类详情中区分本地属性与公共属性，并标明公共属性的来源组；系统 SHALL 在公共属性组列表中展示引用类数量。

#### Scenario: 改组传播到所有引用类

- **WHEN** 管理员为 `person_base` 新增属性 `department_code`，该组被 A/B/C/D 引用
- **THEN** 四个类的有效属性都出现 `department_code`
- **THEN** 审计日志记录四个受影响类
- **THEN** 后续抽取任务记录的本体版本发生变化

#### Scenario: 组更新引入冲突

- **WHEN** 管理员为 `person_base` 新增 `employee_no`，而引用类 B 已有同编码的本地属性
- **THEN** 系统返回 409，列出实体类 B，且组定义不发生变更

#### Scenario: 组更新移除标识键属性

- **WHEN** 管理员从 `person_base` 删除 `employee_no`，而引用类 A 正把它作为标识键
- **THEN** 系统返回 409，列出实体类 A，且组定义不发生变更

#### Scenario: 类详情展示属性来源

- **WHEN** 用户查看引用了 `person_base` 的实体类 A
- **THEN** 详情中区分显示来自 `person_base` 的公共属性和 A 的本地属性
- **THEN** 公共属性标注来源组且不可在类内编辑

### Requirement: 兼容现有实体类

系统 SHALL 把现有实体类的 `attributes` 继续视为本地属性。未引用公共属性组的实体类，其有效属性、抽取行为和 API 返回结果 SHALL 保持不变。

系统 SHALL NOT 要求对已有实体类做数据回填。

#### Scenario: 未引用组的类保持原行为

- **WHEN** 一个已有实体类没有引用任何公共属性组
- **THEN** 它的有效属性仍等于原有 `attributes`
- **THEN** 它的抽取提示词和结果校验与变更前一致
