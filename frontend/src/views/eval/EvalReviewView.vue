<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { evalApi, type EvalDatasetItem, type EvalResultItem } from '@/api/eval'
import { errorMessage } from '@/api/http'
import ScoreRate from '@/components/ScoreRate.vue'
import {
  ERROR_TYPE_LABELS,
  QUESTION_TYPE_LABELS,
  REVIEW_STATUS_LABELS,
  REVIEW_STATUS_TONES,
  RISK_LABELS,
  RISK_TONES,
  formatScore,
  metricLabel,
} from './options'

const DIMENSIONS = [
  { key: 'correctness', label: '答案正确性' },
  { key: 'completeness', label: '答案完整性' },
  { key: 'relevance', label: '答案相关性' },
  { key: 'usability', label: '答案可用性' },
] as const

const loading = ref(false)
const rows = ref<EvalResultItem[]>([])
const total = ref(0)
const query = reactive({ priority: '', page: 1, page_size: 10 })

const detailVisible = ref(false)
const active = ref<EvalResultItem | null>(null)
const form = reactive({
  scores: { correctness: 1, completeness: 1, relevance: 1, usability: 1 } as Record<string, number>,
  veto: false,
  error_types: [] as string[],
  reason: '',
  promote: false,
  target_dataset_id: '',
})
const datasets = ref<EvalDatasetItem[]>([])

const totalScore = computed(() => Object.values(form.scores).reduce((sum, value) => sum + value, 0))
const errorOptions = Object.entries(ERROR_TYPE_LABELS).map(([value, label]) => ({ value, label }))
const datasetOptions = computed(() => datasets.value.map((item) => ({ value: item.id, label: item.name })))
const scoreEntries = computed(() =>
  Object.entries(active.value?.scores ?? {}).map(([key, value]) => ({ key, label: metricLabel(key), value })),
)

async function load(): Promise<void> {
  loading.value = true
  try {
    const page = await evalApi.reviewQueue({ priority: query.priority || undefined, page: query.page, page_size: query.page_size })
    rows.value = page.items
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
  } catch {
    /* 静默：回填数据集为可选功能 */
  }
}

function openDetail(row: EvalResultItem): void {
  active.value = row
  form.scores = { correctness: 1, completeness: 1, relevance: 1, usability: 1 }
  form.veto = false
  form.error_types = []
  form.reason = ''
  form.promote = false
  form.target_dataset_id = ''
  detailVisible.value = true
}

async function submit(): Promise<void> {
  if (!active.value) return
  if (form.promote && !form.target_dataset_id) {
    ElMessage.warning('勾选回流时请选择目标数据集')
    return
  }
  try {
    await evalApi.submitReview(active.value.id, {
      human_scores: form.scores,
      veto: form.veto,
      error_types: form.error_types,
      reason: form.reason || undefined,
      promote_to_dataset: form.promote,
      target_dataset_id: form.promote ? form.target_dataset_id : undefined,
    })
    ElMessage.success(form.veto ? '已判定不合格（一票否决）' : '复核已提交')
    detailVisible.value = false
    await load()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

onMounted(() => {
  void load()
  void loadDatasets()
})
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">人工复核</h1>
        <p class="page-sub">对自动评测的低分/高风险/应拒未拒样本进行人工判定：四维评分 + 关键业务事实一票否决 + 错误归因。</p>
      </div>
      <div class="toolbar">
        <el-select v-model="query.priority" placeholder="全部优先级" clearable style="width: 140px" @change="load">
          <el-option label="高" value="high" />
          <el-option label="中" value="medium" />
          <el-option label="低" value="low" />
        </el-select>
        <el-button type="primary" plain @click="load">刷新</el-button>
      </div>
    </div>

    <div class="card">
      <el-table v-loading="loading" :data="rows">
        <el-table-column label="优先级" width="90">
          <template #default="{ row }: { row: EvalResultItem }">
            <el-tag size="small" :type="RISK_TONES[row.review_priority] ?? 'info'">
              {{ RISK_LABELS[row.review_priority] ?? row.review_priority }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="问题" min-width="220" prop="question" show-overflow-tooltip />
        <el-table-column label="类型" width="90">
          <template #default="{ row }: { row: EvalResultItem }">{{ QUESTION_TYPE_LABELS[row.question_type] ?? row.question_type }}</template>
        </el-table-column>
        <el-table-column label="忠实度" width="100">
          <template #default="{ row }: { row: EvalResultItem }">{{ formatScore(row.scores?.faithfulness) }}</template>
        </el-table-column>
        <el-table-column label="复核状态" width="110">
          <template #default="{ row }: { row: EvalResultItem }">
            <el-tag size="small" :type="REVIEW_STATUS_TONES[row.review_status]">
              {{ REVIEW_STATUS_LABELS[row.review_status] ?? row.review_status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="120" align="right">
          <template #default="{ row }: { row: EvalResultItem }">
            <el-button link type="primary" @click="openDetail(row)">复核</el-button>
          </template>
        </el-table-column>
        <template #empty><el-empty description="暂无待复核样本" :image-size="70" /></template>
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

    <el-drawer v-model="detailVisible" size="55%" title="人工复核">
      <div v-if="active" class="drawer-body">
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="问题" :span="2">{{ active.question }}</el-descriptions-item>
          <el-descriptions-item label="系统答案" :span="2">{{ active.response }}</el-descriptions-item>
          <el-descriptions-item label="标准答案" :span="2">{{ active.reference ?? '（无答案）' }}</el-descriptions-item>
        </el-descriptions>

        <div class="scores-row">
          <el-tag v-for="item in scoreEntries" :key="item.key" size="small" effect="plain">
            {{ item.label }}: {{ formatScore(item.value) }}
          </el-tag>
        </div>

        <section>
          <h3 class="section-title">四维评分（0-2 分）</h3>
          <div v-for="dim in DIMENSIONS" :key="dim.key" class="dim-row">
            <span class="dim-label">{{ dim.label }}</span>
            <ScoreRate v-model="form.scores[dim.key]" :max="2" />
            <span class="muted small">{{ form.scores[dim.key] }} 分</span>
          </div>
          <div class="muted small">点击星星打分；再次点击当前档位的星星可减 1 分（2→1→0）。总分 {{ totalScore }} / 8（&lt; 6 判不合格）</div>
        </section>

        <section>
          <h3 class="section-title">关键业务事实错误</h3>
          <el-switch v-model="form.veto" active-text="一票否决（直接判不合格）" />
        </section>

        <section>
          <h3 class="section-title">错误归因</h3>
          <el-select v-model="form.error_types" multiple filterable style="width: 100%" placeholder="选择错误类型（可多选）">
            <el-option v-for="item in errorOptions" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </section>

        <section>
          <h3 class="section-title">复核说明</h3>
          <el-input v-model="form.reason" type="textarea" :rows="2" />
        </section>

        <section>
          <el-checkbox v-model="form.promote">判定合格后加入评测数据集</el-checkbox>
          <el-select
            v-if="form.promote"
            v-model="form.target_dataset_id"
            filterable
            style="width: 100%; margin-top: 8px"
            placeholder="选择目标数据集"
          >
            <el-option v-for="item in datasetOptions" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </section>

        <div class="actions">
          <el-button @click="detailVisible = false">取消</el-button>
          <el-button type="primary" @click="submit">提交复核</el-button>
        </div>
      </div>
    </el-drawer>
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
  gap: 14px;
}
.section-title {
  margin: 0 0 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-soft);
}
.scores-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.dim-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 6px;
}
.dim-label {
  width: 96px;
  font-size: 13px;
}
.actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
