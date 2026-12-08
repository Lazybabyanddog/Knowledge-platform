<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { evalApi, type EvalDatasetItem, type EvalSampleItem } from '@/api/eval'
import { errorMessage } from '@/api/http'
import { formatTime } from '@/utils/format'
import { QUESTION_TYPE_LABELS, RISK_LABELS, RISK_TONES } from './options'

const loading = ref(false)
const datasets = ref<EvalDatasetItem[]>([])
const total = ref(0)
const query = reactive({ name: '', page: 1, page_size: 10 })

const createVisible = ref(false)
const createForm = reactive({ name: '', description: '' })

const samplesVisible = ref(false)
const activeDataset = ref<EvalDatasetItem | null>(null)
const samples = ref<EvalSampleItem[]>([])
const sampleTotal = ref(0)
const sampleQuery = reactive({ question_type: '', page: 1, page_size: 10 })
const samplesLoading = ref(false)

const addVisible = ref(false)
const addForm = reactive({
  question: '',
  question_type: 'factual',
  reference: '',
  reference_complete: true,
  risk_level: 'medium',
})

const questionTypeOptions = Object.entries(QUESTION_TYPE_LABELS).map(([value, label]) => ({ value, label }))

async function loadDatasets(): Promise<void> {
  loading.value = true
  try {
    const page = await evalApi.listDatasets({
      name: query.name || undefined,
      page: query.page,
      page_size: query.page_size,
    })
    datasets.value = page.items
    total.value = page.total
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    loading.value = false
  }
}

async function createDataset(): Promise<void> {
  if (!createForm.name.trim()) {
    ElMessage.warning('请填写名称')
    return
  }
  try {
    await evalApi.createDataset({ name: createForm.name.trim(), description: createForm.description || undefined })
    ElMessage.success('已创建')
    createVisible.value = false
    createForm.name = ''
    createForm.description = ''
    await loadDatasets()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function removeDataset(row: EvalDatasetItem): Promise<void> {
  try {
    await ElMessageBox.confirm(`确定删除数据集「${row.name}」？其下样本会一并删除。`, '删除数据集', {
      type: 'warning',
    })
  } catch {
    return
  }
  try {
    await evalApi.deleteDataset(row.id)
    ElMessage.success('已删除')
    await loadDatasets()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function openSamples(row: EvalDatasetItem): Promise<void> {
  activeDataset.value = row
  samplesVisible.value = true
  sampleQuery.page = 1
  await loadSamples()
}

async function loadSamples(): Promise<void> {
  if (!activeDataset.value) return
  samplesLoading.value = true
  try {
    const page = await evalApi.listSamples(activeDataset.value.id, {
      question_type: sampleQuery.question_type || undefined,
      page: sampleQuery.page,
      page_size: sampleQuery.page_size,
    })
    samples.value = page.items
    sampleTotal.value = page.total
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    samplesLoading.value = false
  }
}

async function addSample(): Promise<void> {
  if (!activeDataset.value) return
  if (!addForm.question.trim()) {
    ElMessage.warning('请填写问题')
    return
  }
  try {
    await evalApi.addSample(activeDataset.value.id, {
      question: addForm.question.trim(),
      question_type: addForm.question_type,
      reference: addForm.question_type === 'no_answer' ? null : addForm.reference || null,
      reference_complete: addForm.reference_complete,
      risk_level: addForm.risk_level,
    })
    ElMessage.success('已添加样本')
    addVisible.value = false
    addForm.question = ''
    addForm.reference = ''
    addForm.question_type = 'factual'
    addForm.risk_level = 'medium'
    addForm.reference_complete = true
    await loadSamples()
    await loadDatasets()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function onImportUpload(options: { file: File }): Promise<void> {
  if (!activeDataset.value) return
  const form = new FormData()
  form.append('file', options.file)
  try {
    const result = await evalApi.importFile(activeDataset.value.id, form)
    const errors = result.errors.length ? `，${result.errors.length} 行失败` : ''
    ElMessage.success(`导入成功 ${result.created} 条${errors}`)
    await loadSamples()
    await loadDatasets()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

onMounted(loadDatasets)
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">评测数据集</h1>
        <p class="page-sub">维护离线评测样本：标准问题、标准答案、问题类型与风险等级；支持人工录入与批量导入。</p>
      </div>
      <div class="toolbar">
        <el-input v-model="query.name" placeholder="按名称搜索" clearable style="width: 180px" @keyup.enter="loadDatasets" />
        <el-button type="primary" plain @click="loadDatasets">刷新</el-button>
        <el-button type="primary" @click="createVisible = true">新建数据集</el-button>
      </div>
    </div>

    <div class="card">
      <el-table v-loading="loading" :data="datasets">
        <el-table-column label="名称" min-width="200">
          <template #default="{ row }: { row: EvalDatasetItem }">{{ row.name }}</template>
        </el-table-column>
        <el-table-column label="版本" width="80">
          <template #default="{ row }: { row: EvalDatasetItem }">v{{ row.version }}</template>
        </el-table-column>
        <el-table-column label="样本数" width="90">
          <template #default="{ row }: { row: EvalDatasetItem }">{{ row.sample_count }}</template>
        </el-table-column>
        <el-table-column label="描述" min-width="220">
          <template #default="{ row }: { row: EvalDatasetItem }">
            <span class="muted small">{{ row.description || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="160">
          <template #default="{ row }: { row: EvalDatasetItem }">
            <span class="muted small">{{ formatTime(row.created_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="180" align="right">
          <template #default="{ row }: { row: EvalDatasetItem }">
            <el-button link type="primary" @click="openSamples(row)">样本</el-button>
            <el-button link type="danger" @click="removeDataset(row)">删除</el-button>
          </template>
        </el-table-column>
        <template #empty><el-empty description="还没有评测数据集" :image-size="70" /></template>
      </el-table>
      <div class="card-pad pager">
        <el-pagination
          v-model:current-page="query.page"
          v-model:page-size="query.page_size"
          :total="total"
          :page-sizes="[10, 20, 50]"
          layout="total, sizes, prev, pager, next"
          background
          @current-change="loadDatasets"
        />
      </div>
    </div>

    <el-dialog v-model="createVisible" title="新建数据集" width="460px">
      <el-form label-width="80px">
        <el-form-item label="名称"><el-input v-model="createForm.name" maxlength="128" /></el-form-item>
        <el-form-item label="描述"><el-input v-model="createForm.description" type="textarea" :rows="3" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" @click="createDataset">创建</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="samplesVisible" size="70%" :title="`样本 · ${activeDataset?.name ?? ''}`">
      <div class="drawer-body">
        <div class="toolbar">
          <el-select v-model="sampleQuery.question_type" placeholder="全部类型" clearable style="width: 150px" @change="loadSamples">
            <el-option v-for="item in questionTypeOptions" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <el-button type="primary" plain @click="addVisible = true">新增样本</el-button>
          <el-upload :show-file-list="false" :http-request="onImportUpload" accept=".csv,.xlsx,.xls">
            <el-button>导入 CSV/Excel</el-button>
          </el-upload>
        </div>

        <el-table v-loading="samplesLoading" :data="samples" size="small">
          <el-table-column label="问题" min-width="220" prop="question" show-overflow-tooltip />
          <el-table-column label="类型" width="110">
            <template #default="{ row }: { row: EvalSampleItem }">
              <el-tag size="small" effect="plain">{{ QUESTION_TYPE_LABELS[row.question_type] ?? row.question_type }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="风险" width="80">
            <template #default="{ row }: { row: EvalSampleItem }">
              <el-tag size="small" :type="RISK_TONES[row.risk_level]">{{ RISK_LABELS[row.risk_level] ?? row.risk_level }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="标准答案" min-width="200">
            <template #default="{ row }: { row: EvalSampleItem }">
              <span class="muted small">{{ row.reference ?? '（无答案）' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="来源" width="90">
            <template #default="{ row }: { row: EvalSampleItem }"><span class="muted small">{{ row.source }}</span></template>
          </el-table-column>
          <template #empty><el-empty description="该数据集还没有样本" :image-size="60" /></template>
        </el-table>
        <div class="pager">
          <el-pagination
            v-model:current-page="sampleQuery.page"
            v-model:page-size="sampleQuery.page_size"
            :total="sampleTotal"
            :page-sizes="[10, 20, 50]"
            layout="total, sizes, prev, pager, next"
            background
            @current-change="loadSamples"
          />
        </div>
      </div>
    </el-drawer>

    <el-dialog v-model="addVisible" title="新增样本" width="520px">
      <el-form label-width="90px">
        <el-form-item label="问题"><el-input v-model="addForm.question" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="问题类型">
          <el-select v-model="addForm.question_type" style="width: 100%">
            <el-option v-for="item in questionTypeOptions" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="标准答案">
          <el-input
            v-model="addForm.reference"
            type="textarea"
            :rows="3"
            :disabled="addForm.question_type === 'no_answer'"
            placeholder="无答案问题可留空；其余需写明关键事实"
          />
        </el-form-item>
        <el-form-item label="答案完整">
          <el-switch v-model="addForm.reference_complete" :disabled="addForm.question_type === 'no_answer'" />
        </el-form-item>
        <el-form-item label="风险等级">
          <el-radio-group v-model="addForm.risk_level">
            <el-radio value="high">高</el-radio>
            <el-radio value="medium">中</el-radio>
            <el-radio value="low">低</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="addVisible = false">取消</el-button>
        <el-button type="primary" @click="addSample">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.pager {
  display: flex;
  justify-content: flex-end;
  padding-top: 8px;
}
.drawer-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
</style>
