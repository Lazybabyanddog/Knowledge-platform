<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { ApiError, errorMessage } from '@/api/http'
import { ontologyApi } from '@/api/ontology'
import type {
  AttributeDef,
  OntologyAttributeGroup,
  OntologyClass,
  OntologyRelation,
} from '@/api/types'
import AttributeEditor from '@/components/AttributeEditor.vue'
import { useAuthStore } from '@/stores/auth'
import { formatTime } from '@/utils/format'

const auth = useAuthStore()

// 与后端 _CODE_PATTERN 一致：字母开头，字母/数字/下划线，总长 2-64，大小写均可。
const CODE_PATTERN = /^[A-Za-z][A-Za-z0-9_]{1,63}$/

function validCode(code: string): boolean {
  if (CODE_PATTERN.test(code)) return true
  ElMessage.error('编码需以字母开头，仅含字母、数字与下划线，长度 2-64')
  return false
}

const tab = ref<'classes' | 'groups' | 'relations'>('classes')
const loading = ref(false)
const classes = ref<OntologyClass[]>([])
const groups = ref<OntologyAttributeGroup[]>([])
const relations = ref<OntologyRelation[]>([])
const version = ref(0)
const syncing = ref(false)

const classDialog = ref(false)
const classEditing = ref<OntologyClass | null>(null)
const classForm = reactive({
  code: '',
  name: '',
  description: '',
  parent_id: '',
  attributes: {} as Record<string, AttributeDef>,
  identity_keys: [] as string[],
  attribute_group_ids: [] as string[],
  status: 0 as 0 | 1,
})
const classEditor = ref<InstanceType<typeof AttributeEditor> | null>(null)

const groupDialog = ref(false)
const groupEditing = ref<OntologyAttributeGroup | null>(null)
const groupForm = reactive({
  code: '',
  name: '',
  description: '',
  attributes: {} as Record<string, AttributeDef>,
  status: 0 as 0 | 1,
})
const groupEditor = ref<InstanceType<typeof AttributeEditor> | null>(null)

const relationDialog = ref(false)
const relationEditing = ref<OntologyRelation | null>(null)
const relationForm = reactive({
  code: '',
  name: '',
  description: '',
  source_class_id: '',
  target_class_id: '',
  attributes: {} as Record<string, AttributeDef>,
  status: 0 as 0 | 1,
})
const relationEditor = ref<InstanceType<typeof AttributeEditor> | null>(null)

const saving = ref(false)

const classOptions = computed(() =>
  classes.value.map((item) => ({ value: item.id, label: `${item.name}（${item.code}）` })),
)
const classMap = computed(() => Object.fromEntries(classes.value.map((item) => [item.id, item])))
const groupMap = computed(() =>
  Object.fromEntries(groups.value.map((item) => [item.id, item])),
)
const groupOptions = computed(() =>
  groups.value
    .filter((item) => item.status === 0)
    .map((item) => ({
      value: item.id,
      label: `${item.name}（${item.code}，${Object.keys(item.attributes).length} 个属性）`,
    })),
)

const selectedClassGroups = computed(() =>
  classForm.attribute_group_ids
    .map((id) => groupMap.value[id])
    .filter((item): item is OntologyAttributeGroup => Boolean(item)),
)
const sharedAttributeSources = computed(() => {
  const sources: Record<string, { definition: AttributeDef; group: string }> = {}
  for (const group of selectedClassGroups.value) {
    for (const [code, definition] of Object.entries(group.attributes ?? {})) {
      if (!sources[code]) sources[code] = { definition, group: group.name }
    }
  }
  return sources
})
const sharedAttributes = computed(() =>
  Object.fromEntries(
    Object.entries(sharedAttributeSources.value).map(([code, item]) => [code, item.definition]),
  ),
)
const effectiveAttributes = computed(() => ({
  ...sharedAttributes.value,
  ...classForm.attributes,
}))
const identityOptions = computed(() =>
  Object.entries(effectiveAttributes.value).map(([code, definition]) => ({
    value: code,
    label: `${definition.name || code}（${code}）`,
    source: code in sharedAttributes.value ? '公共' : '本地',
  })),
)

type StatusFilter = 'all' | 0 | 1
const statusFilter = ref<StatusFilter>('all')

// 列表统一按最后修改时间倒序，最近改过的排最前；时间相同或缺失时按编码兜底，保证顺序稳定。
function byUpdatedDesc(a: { updated_at: string; code: string }, b: { updated_at: string; code: string }): number {
  const left = Date.parse(a.updated_at)
  const right = Date.parse(b.updated_at)
  if (!Number.isNaN(left) && !Number.isNaN(right) && left !== right) return right - left
  return a.code.localeCompare(b.code)
}

function filterByStatus<T extends { status: 0 | 1; updated_at: string; code: string }>(rows: T[]): T[] {
  const filter = statusFilter.value
  const subset = filter === 'all' ? rows : rows.filter((item) => item.status === filter)
  return [...subset].sort(byUpdatedDesc)
}

// 表格只展示筛选后的子集；classes / relations 保持全量，供父类解析与关系候选使用。
const visibleClasses = computed(() => filterByStatus(classes.value))
const visibleRelations = computed(() => filterByStatus(relations.value))
const visibleGroups = computed(() => filterByStatus(groups.value))
const visibleCount = computed(() => {
  if (tab.value === 'classes') return visibleClasses.value.length
  if (tab.value === 'groups') return visibleGroups.value.length
  return visibleRelations.value.length
})

async function load(): Promise<void> {
  loading.value = true
  try {
    const [classData, groupData, relationData] = await Promise.all([
      ontologyApi.classes(true),
      ontologyApi.attributeGroups(true),
      ontologyApi.relations(true),
    ])
    classes.value = classData.items
    groups.value = groupData.items
    relations.value = relationData.items
    version.value = Math.max(classData.version, groupData.version, relationData.version)
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    loading.value = false
  }
}

function openClassCreate(): void {
  classEditing.value = null
  classForm.code = ''
  classForm.name = ''
  classForm.description = ''
  classForm.parent_id = ''
  classForm.attributes = {}
  classForm.identity_keys = []
  classForm.attribute_group_ids = []
  classForm.status = 0
  classDialog.value = true
}

function openClassEdit(row: OntologyClass): void {
  classEditing.value = row
  classForm.code = row.code
  classForm.name = row.name
  classForm.description = row.description ?? ''
  classForm.parent_id = row.parent_id ?? ''
  classForm.attributes = { ...(row.attributes ?? {}) }
  classForm.identity_keys = [...(row.identity_keys ?? [])]
  classForm.attribute_group_ids = (row.attribute_groups ?? []).map((item) => item.id)
  classForm.status = row.status
  classDialog.value = true
}

async function saveClass(): Promise<void> {
  const code = classForm.code.trim()
  if (!validCode(code)) return
  const invalid = classEditor.value?.validate() ?? null
  if (invalid) {
    ElMessage.error(invalid)
    return
  }
  // 标识属性必须出现在有效属性里：删除组后残留的标识键会让后端 409
  const identityKeys = classForm.identity_keys.filter((key) => key in effectiveAttributes.value)
  saving.value = true
  try {
    const body = {
      name: classForm.name.trim(),
      description: classForm.description.trim() || null,
      parent_id: classForm.parent_id || null,
      attributes: classEditing.value ? classForm.attributes : {},
      identity_keys: identityKeys,
      attribute_group_ids: classForm.attribute_group_ids,
      status: classForm.status,
    }
    if (classEditing.value) {
      await ontologyApi.updateClass(classEditing.value.id, body)
      ElMessage.success('已保存（版本 +1）')
    } else {
      await ontologyApi.createClass({ ...body, code })
      ElMessage.success('实体类已创建')
    }
    classDialog.value = false
    await load()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    saving.value = false
  }
}

function groupConflictMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const details = error.details as
      | { classes?: Array<string | { class_code?: string; code?: string }> }
      | undefined
    const classes = (details?.classes ?? [])
      .map((item) => (typeof item === 'string' ? item : item.class_code ?? item.code ?? ''))
      .filter(Boolean)
    if (classes.length) return `${error.message}：${classes.join('、')}`
  }
  return errorMessage(error)
}

function openGroupCreate(): void {
  groupEditing.value = null
  groupForm.code = ''
  groupForm.name = ''
  groupForm.description = ''
  groupForm.attributes = {}
  groupForm.status = 0
  groupDialog.value = true
}

function openGroupEdit(row: OntologyAttributeGroup): void {
  groupEditing.value = row
  groupForm.code = row.code
  groupForm.name = row.name
  groupForm.description = row.description ?? ''
  groupForm.attributes = { ...(row.attributes ?? {}) }
  groupForm.status = row.status
  groupDialog.value = true
}

async function saveGroup(): Promise<void> {
  const code = groupForm.code.trim()
  if (!validCode(code)) return
  const invalid = groupEditor.value?.validate() ?? null
  if (invalid) {
    ElMessage.error(invalid)
    return
  }
  saving.value = true
  try {
    const body = {
      name: groupForm.name.trim(),
      description: groupForm.description.trim() || null,
      attributes: groupForm.attributes,
      status: groupForm.status,
    }
    if (groupEditing.value) {
      await ontologyApi.updateAttributeGroup(groupEditing.value.id, body)
      ElMessage.success('公共属性组已保存（版本 +1）')
    } else {
      await ontologyApi.createAttributeGroup({ ...body, code })
      ElMessage.success('公共属性组已创建')
    }
    groupDialog.value = false
    await load()
  } catch (error) {
    ElMessage.error(groupConflictMessage(error))
  } finally {
    saving.value = false
  }
}

async function removeGroup(row: OntologyAttributeGroup): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除公共属性组「${row.name}（${row.code}）」吗？` +
        (row.class_count
          ? `当前有 ${row.class_count} 个实体类引用，需先解除引用。`
          : '该操作不可恢复。'),
      '删除公共属性组',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await ontologyApi.deleteAttributeGroup(row.id)
    ElMessage.success('公共属性组已删除')
    await load()
  } catch (error) {
    ElMessage.error(groupConflictMessage(error))
  }
}

function openRelationCreate(): void {
  relationEditing.value = null
  relationForm.code = ''
  relationForm.name = ''
  relationForm.description = ''
  relationForm.source_class_id = ''
  relationForm.target_class_id = ''
  relationForm.attributes = {}
  relationForm.status = 0
  relationDialog.value = true
}

function openRelationEdit(row: OntologyRelation): void {
  relationEditing.value = row
  relationForm.code = row.code
  relationForm.name = row.name
  relationForm.description = row.description ?? ''
  relationForm.source_class_id = row.source_class_id
  relationForm.target_class_id = row.target_class_id
  relationForm.attributes = { ...(row.attributes ?? {}) }
  relationForm.status = row.status
  relationDialog.value = true
}

async function saveRelation(): Promise<void> {
  const code = relationForm.code.trim()
  if (!validCode(code)) return
  const invalid = relationEditor.value?.validate() ?? null
  if (invalid) {
    ElMessage.error(invalid)
    return
  }
  saving.value = true
  try {
    const body = {
      name: relationForm.name.trim(),
      description: relationForm.description.trim() || null,
      source_class_id: relationForm.source_class_id,
      target_class_id: relationForm.target_class_id,
      attributes: relationForm.attributes,
      status: relationForm.status,
    }
    if (relationEditing.value) {
      await ontologyApi.updateRelation(relationEditing.value.id, body)
      ElMessage.success('已保存（版本 +1）')
    } else {
      await ontologyApi.createRelation({ ...body, code })
      ElMessage.success('关系类型已创建')
    }
    relationDialog.value = false
    await load()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    saving.value = false
  }
}

async function removeClass(row: OntologyClass): Promise<void> {
  const children = classes.value.filter((item) => item.parent_id === row.id)
  try {
    await ElMessageBox.confirm(
      `确定删除实体类「${row.name}（${row.code}）」吗？` +
        (children.length
          ? `${children.length} 个子类会变成根类；`
          : '') +
        '删除后图库中的类节点也会一并移除，且不可恢复。',
      '删除实体类',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await ontologyApi.deleteClass(row.id)
    ElMessage.success('实体类已删除')
    await load()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function removeRelation(row: OntologyRelation): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除关系类型「${row.name}（${row.code}）」吗？该操作不可恢复，已抽取的关系事实保留。`,
      '删除关系类型',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await ontologyApi.deleteRelation(row.id)
    ElMessage.success('关系类型已删除')
    await load()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function sync(): Promise<void> {
  syncing.value = true
  try {
    const data = await ontologyApi.sync()
    ElMessage.success(`已同步 ${data.projected} 个类到图库`)
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    syncing.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">本体管理</h1>
        <p class="page-sub">
          定义实体类与关系类型，作为抽取的约束来源。当前本体版本
          <strong>v{{ version }}</strong>，变更会自动投影到图库。
        </p>
      </div>
      <div class="toolbar">
        <el-button :loading="syncing" @click="sync">同步到图库</el-button>
        <el-button
          v-if="auth.has('ontology:manage') && tab === 'classes'"
          type="primary"
          @click="openClassCreate"
        >
          新建实体类
        </el-button>
        <el-button
          v-if="auth.has('ontology:manage') && tab === 'groups'"
          type="primary"
          @click="openGroupCreate"
        >
          新建公共属性组
        </el-button>
        <el-button
          v-if="auth.has('ontology:manage') && tab === 'relations'"
          type="primary"
          @click="openRelationCreate"
        >
          新建关系类型
        </el-button>
      </div>
    </div>

    <div class="card">
      <div class="card-pad toolbar ontology-toolbar">
        <el-select v-model="statusFilter" style="width: 132px">
          <el-option label="全部" value="all" />
          <el-option label="有效" :value="0" />
          <el-option label="失效" :value="1" />
        </el-select>
        <span class="muted small">当前显示 {{ visibleCount }} 项</span>
        <div class="spacer" />
      </div>
      <el-tabs v-model="tab" class="ontology-tabs">
        <el-tab-pane :label="`实体类 ${visibleClasses.length}/${classes.length}`" name="classes">
          <el-table v-loading="loading" :data="visibleClasses" style="width: 100%">
            <el-table-column label="类" min-width="220">
              <template #default="{ row }: { row: OntologyClass }">
                <div class="row">
                  <strong>{{ row.name }}</strong>
                  <el-tag size="small" effect="plain" class="mono">{{ row.code }}</el-tag>
                </div>
                <div class="muted small">{{ row.description ?? '暂无描述' }}</div>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }: { row: OntologyClass }">
                <el-tag :type="row.status === 0 ? 'success' : 'info'" size="small">
                  {{ row.status === 0 ? '有效' : '失效' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="父类" width="140">
              <template #default="{ row }: { row: OntologyClass }">
                <span class="muted small">
                  {{ row.parent_id ? classMap[row.parent_id]?.name ?? row.parent_id.slice(0, 8) : '根类' }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="属性 / 标识键" min-width="220">
              <template #default="{ row }: { row: OntologyClass }">
                <div class="row wrap">
                  <el-tag size="small" effect="plain">
                    {{ Object.keys(row.effective_attributes ?? {}).length }} 个有效属性
                  </el-tag>
                  <el-tag v-if="row.attribute_groups?.length" size="small" type="warning" effect="plain">
                    公共 {{ row.attribute_groups.reduce((sum, group) => sum + Object.keys(group.attributes ?? {}).length, 0) }} 个
                  </el-tag>
                  <el-tag size="small" effect="plain">
                    本地 {{ Object.keys(row.attributes ?? {}).length }} 个
                  </el-tag>
                  <el-tag
                    v-for="group in row.attribute_groups ?? []"
                    :key="group.id"
                    size="small"
                    type="warning"
                    effect="plain"
                  >
                    {{ group.name }}
                  </el-tag>
                  <el-tag
                    v-for="key in row.identity_keys ?? []"
                    :key="key"
                    size="small"
                    type="success"
                    effect="plain"
                    class="mono"
                  >
                    {{ key }}
                  </el-tag>
                  <span v-if="!(row.identity_keys ?? []).length" class="muted small">
                    未设标识键（按名称对齐）
                  </span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="版本" width="80">
              <template #default="{ row }: { row: OntologyClass }">v{{ row.version }}</template>
            </el-table-column>
            <el-table-column label="更新时间" width="150">
              <template #default="{ row }: { row: OntologyClass }">
                <span class="muted small">{{ formatTime(row.updated_at) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="130" align="right">
              <template #default="{ row }: { row: OntologyClass }">
                <el-button
                  v-if="auth.has('ontology:manage')"
                  link
                  type="primary"
                  @click="openClassEdit(row)"
                >
                  修改
                </el-button>
                <el-button
                  v-if="auth.has('ontology:manage')"
                  link
                  type="danger"
                  @click="removeClass(row)"
                >
                  删除
                </el-button>
              </template>
            </el-table-column>
            <template #empty>
              <el-empty
                :description="
                  statusFilter === 'all' ? '先定义实体类，抽取才有约束' : '没有符合筛选条件的实体类'
                "
                :image-size="70"
              />
            </template>
          </el-table>
        </el-tab-pane>

        <el-tab-pane :label="`公共属性 ${visibleGroups.length}/${groups.length}`" name="groups">
          <el-table v-loading="loading" :data="visibleGroups" style="width: 100%">
            <el-table-column label="公共属性组" min-width="240">
              <template #default="{ row }: { row: OntologyAttributeGroup }">
                <div class="row">
                  <strong>{{ row.name }}</strong>
                  <el-tag size="small" effect="plain" class="mono">{{ row.code }}</el-tag>
                </div>
                <div class="muted small">{{ row.description ?? '暂无描述' }}</div>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }: { row: OntologyAttributeGroup }">
                <el-tag :type="row.status === 0 ? 'success' : 'info'" size="small">
                  {{ row.status === 0 ? '有效' : '失效' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="属性" width="90">
              <template #default="{ row }: { row: OntologyAttributeGroup }">
                {{ Object.keys(row.attributes ?? {}).length }} 个
              </template>
            </el-table-column>
            <el-table-column label="引用类" width="90">
              <template #default="{ row }: { row: OntologyAttributeGroup }">
                {{ row.class_count }} 个
              </template>
            </el-table-column>
            <el-table-column label="版本" width="80">
              <template #default="{ row }: { row: OntologyAttributeGroup }">v{{ row.version }}</template>
            </el-table-column>
            <el-table-column label="更新时间" width="150">
              <template #default="{ row }: { row: OntologyAttributeGroup }">
                <span class="muted small">{{ formatTime(row.updated_at) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="130" align="right">
              <template #default="{ row }: { row: OntologyAttributeGroup }">
                <el-button
                  v-if="auth.has('ontology:manage')"
                  link
                  type="primary"
                  @click="openGroupEdit(row)"
                >
                  修改
                </el-button>
                <el-button
                  v-if="auth.has('ontology:manage')"
                  link
                  type="danger"
                  @click="removeGroup(row)"
                >
                  删除
                </el-button>
              </template>
            </el-table-column>
            <template #empty>
              <el-empty
                :description="
                  statusFilter === 'all' ? '先定义公共属性组，再挂到多个实体类' : '没有符合筛选条件的公共属性组'
                "
                :image-size="70"
              />
            </template>
          </el-table>
        </el-tab-pane>

        <el-tab-pane :label="`关系类型 ${visibleRelations.length}/${relations.length}`" name="relations">
          <el-table v-loading="loading" :data="visibleRelations" style="width: 100%">
            <el-table-column label="关系" min-width="180">
              <template #default="{ row }: { row: OntologyRelation }">
                <div class="row">
                  <strong>{{ row.name }}</strong>
                  <el-tag size="small" effect="plain" class="mono">{{ row.code }}</el-tag>
                </div>
                <div class="muted small">{{ row.description ?? '暂无描述' }}</div>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }: { row: OntologyRelation }">
                <el-tag :type="row.status === 0 ? 'success' : 'info'" size="small">
                  {{ row.status === 0 ? '有效' : '失效' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="起点 → 终点" min-width="220">
              <template #default="{ row }: { row: OntologyRelation }">
                <span class="muted">
                  {{ row.source_class_code }} <el-icon><Right /></el-icon> {{ row.target_class_code }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="属性" width="110">
              <template #default="{ row }: { row: OntologyRelation }">
                <span class="muted small">
                  {{ Object.keys(row.attributes ?? {}).length }} 个
                </span>
              </template>
            </el-table-column>
            <el-table-column label="版本" width="80">
              <template #default="{ row }: { row: OntologyRelation }">v{{ row.version }}</template>
            </el-table-column>
            <el-table-column label="更新时间" width="150">
              <template #default="{ row }: { row: OntologyRelation }">
                <span class="muted small">{{ formatTime(row.updated_at) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="130" align="right">
              <template #default="{ row }: { row: OntologyRelation }">
                <el-button
                  v-if="auth.has('ontology:manage')"
                  link
                  type="primary"
                  @click="openRelationEdit(row)"
                >
                  修改
                </el-button>
                <el-button
                  v-if="auth.has('ontology:manage')"
                  link
                  type="danger"
                  @click="removeRelation(row)"
                >
                  删除
                </el-button>
              </template>
            </el-table-column>
            <template #empty>
              <el-empty
                :description="
                  statusFilter === 'all' ? '还没有关系类型' : '没有符合筛选条件的关系类型'
                "
                :image-size="70"
              />
            </template>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </div>

    <el-dialog
      v-model="classDialog"
      :title="classEditing ? '修改实体类' : '新建实体类'"
      width="620px"
    >
      <el-form label-position="top">
        <div class="form-row">
          <el-form-item label="编码" required>
            <el-input
              v-model="classForm.code"
              :disabled="Boolean(classEditing)"
              placeholder="字母开头，如 org、Party"
              maxlength="64"
            />
          </el-form-item>
          <el-form-item label="名称" required>
            <el-input v-model="classForm.name" placeholder="组织" maxlength="64" />
          </el-form-item>
        </div>
        <el-form-item label="描述">
          <el-input v-model="classForm.description" type="textarea" :rows="2" maxlength="200" />
        </el-form-item>
        <div class="form-row">
          <el-form-item label="父类">
            <el-select v-model="classForm.parent_id" clearable filterable style="width: 100%">
              <el-option
                v-for="item in classOptions.filter((option) => option.value !== classEditing?.id)"
                :key="item.value"
                :label="item.label"
                :value="item.value"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="状态" required>
            <el-select v-model="classForm.status" style="width: 100%">
              <el-option label="有效" :value="0" />
              <el-option label="失效" :value="1" />
            </el-select>
          </el-form-item>
        </div>
        <el-form-item label="公共属性组">
          <el-select
            v-model="classForm.attribute_group_ids"
            multiple
            filterable
            clearable
            placeholder="选择要复用的公共属性组"
            style="width: 100%"
          >
            <el-option
              v-for="item in groupOptions"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
          <div class="muted small hint">
            公共属性只读，改组后所有引用类一起生效；本类只能编辑下面的本地属性。
          </div>
        </el-form-item>
        <div v-if="selectedClassGroups.length" class="shared-box">
          <div v-for="group in selectedClassGroups" :key="group.id" class="shared-group">
            <div class="shared-title">
              来自「{{ group.name }}」
              <span class="muted small">（{{ Object.keys(group.attributes ?? {}).length }} 个）</span>
            </div>
            <div class="row wrap">
              <el-tag
                v-for="(definition, code) in group.attributes"
                :key="code"
                size="small"
                type="warning"
                effect="plain"
                class="mono"
              >
                {{ code }} · {{ definition.name }}
              </el-tag>
            </div>
          </div>
        </div>
        <el-form-item v-if="classEditing" label="本地属性">
          <AttributeEditor ref="classEditor" v-model="classForm.attributes" />
          <div class="muted small hint">
            这里只编辑本类自己的属性；公共属性组里的字段不会复制进本地。
          </div>
        </el-form-item>
        <el-form-item v-else label="本地属性">
          <div class="muted small hint">
            可先保存实体类，再在列表中点击「修改」添加本地属性；公共属性组可直接在创建时挂载。
          </div>
        </el-form-item>
        <el-form-item v-if="identityOptions.length" label="标识键">
          <el-select
            v-model="classForm.identity_keys"
            multiple
            filterable
            clearable
            placeholder="选择用于跨文档对齐的属性"
            style="width: 100%"
          >
            <el-option
              v-for="item in identityOptions"
              :key="item.value"
              :label="`${item.label} · ${item.source}`"
              :value="item.value"
            />
          </el-select>
          <div class="muted small hint">
            标识键可以来自公共属性或本地属性；抽不到值则退化为按名称对齐。
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="classDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveClass">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="groupDialog"
      :title="groupEditing ? '修改公共属性组' : '新建公共属性组'"
      width="620px"
    >
      <el-form label-position="top">
        <div class="form-row">
          <el-form-item label="编码" required>
            <el-input
              v-model="groupForm.code"
              :disabled="Boolean(groupEditing)"
              placeholder="如 person_base"
              maxlength="64"
            />
          </el-form-item>
          <el-form-item label="名称" required>
            <el-input v-model="groupForm.name" placeholder="人员基础信息" maxlength="128" />
          </el-form-item>
        </div>
        <el-form-item label="描述">
          <el-input v-model="groupForm.description" type="textarea" :rows="2" maxlength="2000" />
        </el-form-item>
        <el-form-item label="公共属性">
          <AttributeEditor ref="groupEditor" v-model="groupForm.attributes" />
          <div class="muted small hint">
            这里的属性会被所有引用类共享；修改后自动影响后续抽取，不会回填历史实体。
          </div>
        </el-form-item>
        <el-form-item label="状态" required>
          <el-select v-model="groupForm.status" style="width: 160px">
            <el-option label="有效" :value="0" />
            <el-option label="失效" :value="1" />
          </el-select>
          <div class="muted small hint">被实体类引用时不能停用，需先解除引用。</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="groupDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveGroup">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="relationDialog"
      :title="relationEditing ? '修改关系类型' : '新建关系类型'"
      width="620px"
    >
      <el-form label-position="top">
        <div class="form-row">
          <el-form-item label="编码" required>
            <el-input
              v-model="relationForm.code"
              :disabled="Boolean(relationEditing)"
              placeholder="如 works_at、HAS_PLAINTIFF"
              maxlength="64"
            />
          </el-form-item>
          <el-form-item label="名称" required>
            <el-input v-model="relationForm.name" placeholder="关系名称" maxlength="64" />
          </el-form-item>
        </div>
        <div class="form-row">
          <el-form-item label="起点类" required>
            <el-select v-model="relationForm.source_class_id" filterable style="width: 100%">
              <el-option v-for="item in classOptions" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
          </el-form-item>
          <el-form-item label="终点类" required>
            <el-select v-model="relationForm.target_class_id" filterable style="width: 100%">
              <el-option v-for="item in classOptions" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
          </el-form-item>
        </div>
        <el-form-item label="描述">
          <el-input v-model="relationForm.description" type="textarea" :rows="2" maxlength="200" />
        </el-form-item>
        <el-form-item label="关系属性">
          <AttributeEditor ref="relationEditor" v-model="relationForm.attributes" />
          <div class="muted small hint">
            关系属性写在边上，用于区分同端点同类型的多个实例（如同一人先后任职两家公司）。
          </div>
        </el-form-item>
        <el-form-item label="状态" required>
          <el-select v-model="relationForm.status" style="width: 160px">
            <el-option label="有效" :value="0" />
            <el-option label="失效" :value="1" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="relationDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveRelation">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.ontology-toolbar {
  padding-bottom: 0;
}

.ontology-tabs {
  width: 100%;
  padding: 0 20px 8px;
}

.ontology-tabs :deep(.el-tabs__header) {
  margin-bottom: 6px;
}

.form-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.hint {
  margin-top: 6px;
  line-height: 1.6;
}

.shared-box {
  border: 1px dashed var(--el-border-color);
  border-radius: 6px;
  padding: 8px 10px;
  margin-bottom: 14px;
  background: var(--el-fill-color-lighter);
}

.shared-group + .shared-group {
  margin-top: 8px;
}

.shared-title {
  margin-bottom: 6px;
  font-size: 13px;
}
</style>
