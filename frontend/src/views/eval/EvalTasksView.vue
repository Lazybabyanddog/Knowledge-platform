<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { evalApi, type EvalDatasetItem, type EvalResultItem, type EvalTaskItem } from '@/api/eval'
import { errorMessage } from '@/api/http'
import { formatTime } from '@/utils/format'
import {
  ALL_METRICS,
  METRIC_LABELS,
  QUESTION_TYPE_LABELS,
  REVIEW_STATUS_LABELS,
  REVIEW_STATUS_TONES,
  TASK_STATUS_LABELS,
  TASK_STATUS_TONES,
  formatScore,
} from './options'

const loading = ref(false)
const tasks = ref<EvalTaskItem[]>([])
const total = ref(0)
const datasets = ref<EvalDatasetItem[]>([])
const query = reactive({ status: '', page: 1, page_size: 10 })

const createVisible = ref(false)
const createForm = reactive({
  dataset_id: '',
  name: '',
  top_k: undefined as number | undefined,
  review_threshold: 0.6,
  gen_concurrency: 4,
  judge_concurrency: 4,
  metrics: [...ALL_METRICS] as string[],
})

const resultsVisible = ref(false)
const activeTask = ref<EvalTaskItem | null>(null)
const results = ref<EvalResultItem[]>([])
const resultsLoading = ref(false)

const datasetOptions = computed(() => datasets.value.map((item) => ({ value: item.id, label: `${item.name} (v${item.version})` })))

function statsOf(row: EvalTaskItem): Record<string, unknown> {
  const stats = (row.stats ?? {}) as Record<string, unknown>
  return (stats.result as Record<string, unknown>) ?? {}
}

async function load(): Promise<void> {
  loading.value = true
  try {
    const page = await evalApi.listTasks({ status: query.status || undefined, page: query.page, page_size: query.page_size })
    tasks.value = page.items
    total.value = page.total
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    loading.value = false
  }
}

async function loadDatasets(): Promise<void> {
  try {
    const page = await evalApi.listDatasets({ page: 1, page_size: 100 })
    datasets.value = page.items
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function createTask(): Promise<void> {
  if (!createForm.dataset_id) {
    ElMessage.warning('请选择数据集')
    return
  }
  try {
    await evalApi.createTask({
      dataset_id: createForm.dataset_id,
      name: createForm.name || undefined,
      top_k: createForm.top_k,
      metrics: createForm.metrics,
      review_threshold: createForm.review_threshold,
      gen_concurrency: createForm.gen_concurrency,
      judge_concurrency: createForm.judge_concurrency,
    })
    ElMessage.success('任务已创建并排队')
    createVisible.value = false
    createForm.name = ''
    await load()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function cancelTask(row: EvalTaskItem): Promise<void> {
  try {
    await evalApi.cancelTask(row.id)
    ElMessage.success('已取消')
    await load()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function rerun(row: EvalTaskItem): Promise<void> {
  try {
    await evalApi.rerunFailed(row.id)
    ElMessage.success('已提交重跑失败样本')
    await load()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function openResults(row: EvalTaskItem): Promise<void> {
  activeTask.value = row
  resultsVisible.value = true
  resultsLoading.value = true
  try {
    const page = await evalApi.listResults(row.id, {})
    results.value = page.items
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    resultsLoading.value = false
  }
}

function scoreCell(row: EvalResultItem, metric: string): string {
  return formatScore(row.scores?.[metric])
}

onMounted(async () => {
  await Promise.all([load(), loadDatasets()])
})
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">评测任务</h1>
        <p class="page-sub">对一个数据集执行离线评测：先执行问答，再计算 RAGAS 指标，完成后统计并分配人工复核。</p>
      </div>
      <div class="toolbar">
        <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 140px" @change="load">
          <el-option v-for="(label, value) in TASK_STATUS_LABELS" :key="value" :label="label" :value="value" />
        </el-select>
        <el-button type="primary" plain @click="load">刷新</el-button>
        <el-button type="primary" @click="createVisible = true">新建任务</el-button>
      </div>
    </div>

    <div class="card">
      <el-table v-loading="loading" :data="tasks">
        <el-table-column label="任务" width="120">
          <template #default="{ row }: { row: EvalTaskItem }">
            <div class="mono">{{ row.id.slice(0, 8) }}</div>
            <div class="muted small">{{ row.name || '未命名' }}</div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }: { row: EvalTaskItem }">
            <el-tag size="small" :type="TASK_STATUS_TONES[row.status]">{{ TASK_STATUS_LABELS[row.status] ?? row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="样本/评估/失败" width="150">
          <template #default="{ row }: { row: EvalTaskItem }">
            <span class="small">
              {{ statsOf(row).samples_total ?? '—' }} / {{ statsOf(row).evaluated ?? '—' }} / {{ statsOf(row).failed ?? '—' }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="忠实度均值" width="120">
          <template #default="{ row }: { row: EvalTaskItem }">
            <span class="small">{{ formatScore((statsOf(row).metric_avg as Record<string, number> | undefined)?.faithfulness) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="160">
          <template #default="{ row }: { row: EvalTaskItem }">
            <span class="muted small">{{ formatTime(row.created_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="失败原因" min-width="160">
          <template #default="{ row }: { row: EvalTaskItem }">
            <span v-if="row.error_message" class="danger-text small">{{ row.error_message }}</span>
            <span v-else class="muted small">—</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="220" align="right">
          <template #default="{ row }: { row: EvalTaskItem }">
            <el-button link type="primary" @click="openResults(row)">结果</el-button>
            <el-button
              v-if="row.status === 'pending' || row.status === 'running'"
              link
              type="danger"
              @click="cancelTask(row)"
            >
              取消
            </el-button>
            <el-button
              v-if="row.status === 'succeeded' || row.status === 'failed'"
              link
              type="warning"
              @click="rerun(row)"
            >
              重跑失败
            </el-button>
          </template>
        </el-table-column>
        <template #empty><el-empty description="还没有评测任务" :image-size="70" /></template>
      </el-table>
      <div class="card-pad pager">
        <el-pagination
          v-model:current-page="query.page"
          v-model:page-size="query.page_size"
          :total="total"
          :page-sizes="[10, 20, 50]"
          layout="total, sizes, prev, pager, next"
          background
          @current-change="load"
        />
      </div>
    </div>

    <el-dialog v-model="createVisible" title="新建评测任务" width="560px">
      <el-form label-width="110px">
        <el-form-item label="数据集">
          <el-select v-model="createForm.dataset_id" filterable style="width: 100%" placeholder="选择数据集">
            <el-option v-for="item in datasetOptions" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="任务名"><el-input v-model="createForm.name" maxlength="128" /></el-form-item>
        <el-form-item label="top_k"><el-input-number v-model="createForm.top_k" :min="1" :max="50" /></el-form-item>
        <el-form-item label="指标">
          <el-checkbox-group v-model="createForm.metrics">
            <el-checkbox v-for="metric in ALL_METRICS" :key="metric" :value="metric">{{ METRIC_LABELS[metric] }}</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item label="复核阈值">
          <el-input-number v-model="createForm.review_threshold" :min="0" :max="1" :step="0.05" />
          <span class="muted small" style="margin-left: 8px">faithfulness 低于该值进入人工复核</span>
        </el-form-item>
        <el-form-item label="并发（生成/评估）">
          <el-input-number v-model="createForm.gen_concurrency" :min="1" :max="16" />
          <el-input-number v-model="createForm.judge_concurrency" :min="1" :max="16" style="margin-left: 8px" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" @click="createTask">创建并执行</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="resultsVisible" size="78%" :title="`逐条结果 · ${activeTask?.id.slice(0, 8) ?? ''}`">
      <el-table v-loading="resultsLoading" :data="results" size="small">
        <el-table-column label="问题" min-width="200" prop="question" show-overflow-tooltip />
        <el-table-column label="类型" width="90">
          <template #default="{ row }: { row: EvalResultItem }">{{ QUESTION_TYPE_LABELS[row.question_type] ?? row.question_type }}</template>
        </el-table-column>
        <el-table-column label="命中" width="70">
          <template #default="{ row }: { row: EvalResultItem }">{{ row.hit_count }}</template>
        </el-table-column>
        <el-table-column v-for="metric in ALL_METRICS" :key="metric" :label="METRIC_LABELS[metric]" width="100">
          <template #default="{ row }: { row: EvalResultItem }">{{ scoreCell(row, metric) }}</template>
        </el-table-column>
        <el-table-column label="复核" width="100">
          <template #default="{ row }: { row: EvalResultItem }">
            <el-tag size="small" :type="REVIEW_STATUS_TONES[row.review_status]">
              {{ REVIEW_STATUS_LABELS[row.review_status] ?? row.review_status }}
            </el-tag>
          </template>
        </el-table-column>
        <template #empty><el-empty description="暂无结果（任务可能尚未执行）" :image-size="60" /></template>
      </el-table>
    </el-drawer>
  </div>
</template>

<style scoped>
.pager {
  display: flex;
  justify-content: flex-end;
  padding-top: 8px;
}
.danger-text {
  color: #d92d20;
}
</style>
