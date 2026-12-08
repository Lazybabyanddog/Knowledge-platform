<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { evalApi, type EvalCompareResponse, type EvalTaskItem } from '@/api/eval'
import { errorMessage } from '@/api/http'
import { formatTime } from '@/utils/format'
import { METRIC_LABELS, TASK_STATUS_LABELS, formatScore, metricLabel } from './options'

const tasks = ref<EvalTaskItem[]>([])
const baseId = ref('')
const candidateId = ref('')
const loading = ref(false)
const report = ref<EvalCompareResponse | null>(null)

const taskOptions = computed(() =>
  tasks.value.map((item) => ({
    value: item.id,
    label: `${item.id.slice(0, 8)} · ${item.name || '未命名'} · ${TASK_STATUS_LABELS[item.status] ?? item.status}`,
  })),
)

const diffRows = computed(() => {
  const diffs = report.value?.metric_diffs ?? {}
  return Object.entries(diffs).map(([metric, value]) => ({
    metric,
    label: METRIC_LABELS[metric] ?? metric,
    base: value.base,
    candidate: value.candidate,
    diff: value.diff,
  }))
})

async function loadTasks(): Promise<void> {
  try {
    const page = await evalApi.listTasks({ page: 1, page_size: 100 })
    tasks.value = page.items
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function compare(): Promise<void> {
  if (!baseId.value || !candidateId.value) {
    ElMessage.warning('请选择两个任务')
    return
  }
  loading.value = true
  try {
    report.value = await evalApi.compare(baseId.value, candidateId.value)
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    loading.value = false
  }
}

function deltaClass(diff: number | null): string {
  if (diff === null) return 'muted'
  if (diff > 0) return 'up'
  if (diff < 0) return 'down'
  return 'muted'
}

function entryNumber(entry: Record<string, unknown>, key: string): string {
  const value = entry[key]
  return typeof value === 'number' ? value.toFixed(3) : String(value ?? '—')
}

onMounted(loadTasks)
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">评测统计与回归对比</h1>
        <p class="page-sub">比较两个评测任务的各指标差异，定位分数上升 / 下降的样本，判断改动是变好还是变坏。</p>
      </div>
      <div class="toolbar">
        <el-button type="primary" plain @click="loadTasks">刷新任务</el-button>
      </div>
    </div>

    <div class="card card-pad">
      <div class="toolbar">
        <el-select v-model="baseId" filterable placeholder="基线任务" style="width: 260px">
          <el-option v-for="item in taskOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <span class="muted">对比</span>
        <el-select v-model="candidateId" filterable placeholder="候选任务" style="width: 260px">
          <el-option v-for="item in taskOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-button type="primary" :loading="loading" @click="compare">生成对比</el-button>
      </div>
    </div>

    <div v-if="report" class="grid">
      <div class="card">
        <div class="card-pad">
          <h3 class="section-title">指标差异</h3>
          <el-table :data="diffRows" size="small">
            <el-table-column label="指标" min-width="140">
              <template #default="{ row }">{{ row.label }}</template>
            </el-table-column>
            <el-table-column label="基线" width="100">
              <template #default="{ row }">{{ formatScore(row.base) }}</template>
            </el-table-column>
            <el-table-column label="候选" width="100">
              <template #default="{ row }">{{ formatScore(row.candidate) }}</template>
            </el-table-column>
            <el-table-column label="差值" width="110">
              <template #default="{ row }">
                <span :class="deltaClass(row.diff)">{{ row.diff === null ? '—' : (row.diff > 0 ? '+' : '') + row.diff.toFixed(3) }}</span>
              </template>
            </el-table-column>
            <template #empty><el-empty description="两任务没有可比样本" :image-size="60" /></template>
          </el-table>
        </div>
      </div>

      <div class="card">
        <div class="card-pad">
          <h3 class="section-title">上升样本（{{ report.improved.length }}）</h3>
          <el-table :data="report.improved" size="small" max-height="320">
            <el-table-column label="问题" min-width="220" prop="question" show-overflow-tooltip />
            <el-table-column label="基线" width="90">
              <template #default="{ row }">{{ entryNumber(row, 'base_score') }}</template>
            </el-table-column>
            <el-table-column label="候选" width="90">
              <template #default="{ row }">{{ entryNumber(row, 'candidate_score') }}</template>
            </el-table-column>
            <el-table-column label="Δ" width="80">
              <template #default="{ row }"><span class="up">+{{ entryNumber(row, 'delta') }}</span></template>
            </el-table-column>
            <template #empty><el-empty description="没有明显上升的样本" :image-size="50" /></template>
          </el-table>
        </div>
      </div>

      <div class="card">
        <div class="card-pad">
          <h3 class="section-title">下降样本（{{ report.regressed.length }}）</h3>
          <el-table :data="report.regressed" size="small" max-height="320">
            <el-table-column label="问题" min-width="220" prop="question" show-overflow-tooltip />
            <el-table-column label="基线" width="90">
              <template #default="{ row }">{{ entryNumber(row, 'base_score') }}</template>
            </el-table-column>
            <el-table-column label="候选" width="90">
              <template #default="{ row }">{{ entryNumber(row, 'candidate_score') }}</template>
            </el-table-column>
            <el-table-column label="Δ" width="80">
              <template #default="{ row }"><span class="down">{{ entryNumber(row, 'delta') }}</span></template>
            </el-table-column>
            <template #empty><el-empty description="没有明显下降的样本" :image-size="50" /></template>
          </el-table>
        </div>
      </div>
    </div>

    <div v-else class="card card-pad hint">
      <span class="muted">选择两个已完成的任务，点击「生成对比」查看回归结果。</span>
    </div>
  </div>
</template>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 14px;
}
.section-title {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-soft);
}
.up {
  color: #027a48;
  font-weight: 600;
}
.down {
  color: #d92d20;
  font-weight: 600;
}
.hint {
  text-align: center;
  padding: 30px;
}
</style>
