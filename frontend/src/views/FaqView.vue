<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { errorMessage } from '@/api/http'
import { faqApi } from '@/api/faq'
import type { FaqCandidate, FaqEntry, FaqHitLog } from '@/api/types'
import { formatTime } from '@/utils/format'

type TabName = 'candidates' | 'entries'

const activeTab = ref<TabName>('candidates')
const candidateFilters = reactive({ status: 'draft', page: 1, page_size: 20 })
const entryFilters = reactive({ status: 'published', page: 1, page_size: 20 })

const candidates = ref<FaqCandidate[]>([])
const candidateTotal = ref(0)
const entries = ref<FaqEntry[]>([])
const entryTotal = ref(0)
const loading = ref(false)

const publishVisible = ref(false)
const publishTarget = ref<FaqCandidate | null>(null)
const publishForm = reactive({ question: '', answer: '', aliases: '' })

const editVisible = ref(false)
const editTarget = ref<FaqEntry | null>(null)
const editAnswer = ref('')

const aliasVisible = ref(false)
const aliasTarget = ref<FaqEntry | null>(null)
const newAlias = ref('')

const logsVisible = ref(false)
const currentLogFaqId = ref('')
const logRows = ref<FaqHitLog[]>([])
const logTotal = ref(0)
const logPage = reactive({ page: 1, page_size: 20 })

const candidateStatus = [
  { value: 'draft', label: '待确认' },
  { value: 'published', label: '已发布' },
  { value: 'rejected', label: '已驳回' },
]
const entryStatus = [
  { value: 'published', label: '已发布' },
  { value: 'offline', label: '已下架' },
]

async function loadCandidates(): Promise<void> {
  loading.value = true
  try {
    const data = await faqApi.listCandidates(candidateFilters)
    candidates.value = data.items
    candidateTotal.value = data.total
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    loading.value = false
  }
}

async function loadEntries(): Promise<void> {
  loading.value = true
  try {
    const data = await faqApi.listEntries(entryFilters)
    entries.value = data.items
    entryTotal.value = data.total
  } catch (error) {
    ElMessage.error(errorMessage(error))
  } finally {
    loading.value = false
  }
}

async function reload(): Promise<void> {
  if (activeTab.value === 'candidates') await loadCandidates()
  else await loadEntries()
}

function openPublish(row: FaqCandidate): void {
  publishTarget.value = row
  publishForm.question = row.representative_question
  publishForm.answer = row.answer
  publishForm.aliases = ''
  publishVisible.value = true
}

async function submitPublish(): Promise<void> {
  const target = publishTarget.value
  if (!target) return
  const aliases = publishForm.aliases
    .split('\n')
    .map((item) => item.trim())
    .filter(Boolean)
  try {
    await faqApi.publishCandidate(target.id, {
      question: publishForm.question,
      answer: publishForm.answer,
      aliases,
    })
    ElMessage.success('FAQ 已发布')
    publishVisible.value = false
    await loadCandidates()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function reject(row: FaqCandidate): Promise<void> {
  try {
    await ElMessageBox.confirm('驳回该候选？之后仍可重开。', '确认', { type: 'warning' })
    await faqApi.rejectCandidate(row.id)
    ElMessage.success('已驳回')
    await loadCandidates()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(errorMessage(error))
  }
}

async function reopen(row: FaqCandidate): Promise<void> {
  try {
    await faqApi.reopenCandidate(row.id)
    ElMessage.success('已重开')
    await loadCandidates()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

function openEdit(row: FaqEntry): void {
  editTarget.value = row
  editAnswer.value = row.answer
  editVisible.value = true
}

async function submitEdit(): Promise<void> {
  const target = editTarget.value
  if (!target) return
  try {
    await faqApi.updateEntry(target.id, { answer: editAnswer.value })
    ElMessage.success('FAQ 已更新')
    editVisible.value = false
    await loadEntries()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function offline(row: FaqEntry): Promise<void> {
  try {
    await ElMessageBox.confirm('下架后该 FAQ 将不再命中，确认继续？', '确认', { type: 'warning' })
    await faqApi.offlineEntry(row.id)
    ElMessage.success('已下架')
    await loadEntries()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(errorMessage(error))
  }
}

async function republish(row: FaqEntry): Promise<void> {
  try {
    await faqApi.republishEntry(row.id)
    ElMessage.success('已重新发布')
    await loadEntries()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function openAliases(row: FaqEntry): Promise<void> {
  try {
    aliasTarget.value = await faqApi.entryDetail(row.id)
    newAlias.value = ''
    aliasVisible.value = true
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function submitAlias(): Promise<void> {
  const target = aliasTarget.value
  if (!target || !newAlias.value.trim()) return
  try {
    aliasTarget.value = await faqApi.addAlias(target.id, newAlias.value.trim())
    newAlias.value = ''
    ElMessage.success('别名已新增')
    await loadEntries()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function removeAlias(aliasId: string): Promise<void> {
  const target = aliasTarget.value
  if (!target) return
  try {
    aliasTarget.value = await faqApi.deleteAlias(target.id, aliasId)
    ElMessage.success('别名已删除')
    await loadEntries()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function openLogs(row: FaqEntry): Promise<void> {
  logPage.page = 1
  try {
    const data = await faqApi.hitLogs(row.id, logPage)
    logRows.value = data.items
    logTotal.value = data.total
    logsVisible.value = true
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function loadLogs(): Promise<void> {
  if (!currentLogFaqId.value) return
  try {
    const data = await faqApi.hitLogs(currentLogFaqId.value, logPage)
    logRows.value = data.items
    logTotal.value = data.total
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

async function openLogsWithId(row: FaqEntry): Promise<void> {
  currentLogFaqId.value = row.id
  await openLogs(row)
}

onMounted(() => {
  void loadCandidates()
})
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">FAQ 缓存管理</h1>
        <p class="page-sub">
          高频问答先形成候选，确认后发布到 PostgreSQL，并由 Redis 缓存加速命中。
        </p>
      </div>
      <div class="toolbar">
        <el-button @click="reload">刷新</el-button>
      </div>
    </div>

    <div class="card card-pad">
      <el-tabs v-model="activeTab" @tab-change="reload">
        <el-tab-pane label="候选确认" name="candidates">
          <div class="filter-bar">
            <el-select v-model="candidateFilters.status" clearable placeholder="全部状态" style="width: 130px">
              <el-option v-for="item in candidateStatus" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <div class="spacer" />
            <el-button type="primary" plain @click="loadCandidates">查询</el-button>
          </div>

          <el-table v-loading="loading" :data="candidates">
            <el-table-column label="代表问题" min-width="260">
              <template #default="{ row }: { row: FaqCandidate }">
                <div class="question">{{ row.representative_question }}</div>
                <div class="muted small">{{ row.sensitivity }} · {{ row.hit_count }} 次</div>
              </template>
            </el-table-column>
            <el-table-column label="建议答案" min-width="260">
              <template #default="{ row }: { row: FaqCandidate }">
                <div class="answer-excerpt">{{ row.answer }}</div>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="100">
              <template #default="{ row }: { row: FaqCandidate }">
                <el-tag size="small" effect="light">{{ row.status }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="最近发生" width="150">
              <template #default="{ row }: { row: FaqCandidate }">
                <span class="muted small">{{ formatTime(row.last_seen_at) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="210" align="right">
              <template #default="{ row }: { row: FaqCandidate }">
                <el-button v-if="row.status !== 'published'" link type="primary" @click="openPublish(row)">发布</el-button>
                <el-button v-if="row.status !== 'rejected'" link type="warning" @click="reject(row)">驳回</el-button>
                <el-button v-if="row.status === 'rejected'" link @click="reopen(row)">重开</el-button>
              </template>
            </el-table-column>
            <template #empty>
              <el-empty description="暂无 FAQ 候选" :image-size="70" />
            </template>
          </el-table>
          <div class="pager">
            <el-pagination
              v-model:current-page="candidateFilters.page"
              v-model:page-size="candidateFilters.page_size"
              :total="candidateTotal"
              layout="total, prev, pager, next"
              background
              @current-change="loadCandidates"
            />
          </div>
        </el-tab-pane>

        <el-tab-pane label="已发布 FAQ" name="entries">
          <div class="filter-bar">
            <el-select v-model="entryFilters.status" clearable placeholder="全部状态" style="width: 130px">
              <el-option v-for="item in entryStatus" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <div class="spacer" />
            <el-button type="primary" plain @click="loadEntries">查询</el-button>
          </div>

          <el-table v-loading="loading" :data="entries">
            <el-table-column label="问题 / 答案" min-width="320">
              <template #default="{ row }: { row: FaqEntry }">
                <div class="question">{{ row.question }}</div>
                <div class="answer-excerpt">{{ row.answer }}</div>
                <div v-if="row.stale_reason" class="stale">可能过期：{{ row.stale_reason }}</div>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="100">
              <template #default="{ row }: { row: FaqEntry }">
                <el-tag size="small" :type="row.status === 'published' ? 'success' : 'info'" effect="light">
                  {{ row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="版本 / 密级" width="120">
              <template #default="{ row }: { row: FaqEntry }">
                <span class="muted small">v{{ row.version }} · {{ row.sensitivity }}</span>
              </template>
            </el-table-column>
            <el-table-column label="更新时间" width="150">
              <template #default="{ row }: { row: FaqEntry }">
                <span class="muted small">{{ formatTime(row.updated_at) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="280" align="right">
              <template #default="{ row }: { row: FaqEntry }">
                <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
                <el-button link @click="openAliases(row)">别名</el-button>
                <el-button link @click="openLogsWithId(row)">命中日志</el-button>
                <el-button v-if="row.status === 'published'" link type="warning" @click="offline(row)">下架</el-button>
                <el-button v-else link type="primary" @click="republish(row)">重新发布</el-button>
              </template>
            </el-table-column>
            <template #empty>
              <el-empty description="暂无已发布 FAQ" :image-size="70" />
            </template>
          </el-table>
          <div class="pager">
            <el-pagination
              v-model:current-page="entryFilters.page"
              v-model:page-size="entryFilters.page_size"
              :total="entryTotal"
              layout="total, prev, pager, next"
              background
              @current-change="loadEntries"
            />
          </div>
        </el-tab-pane>
      </el-tabs>
    </div>

    <el-dialog v-model="publishVisible" title="发布 FAQ" width="620px">
      <el-form label-width="72px">
        <el-form-item label="问题">
          <el-input v-model="publishForm.question" />
        </el-form-item>
        <el-form-item label="答案">
          <el-input v-model="publishForm.answer" type="textarea" :rows="6" />
        </el-form-item>
        <el-form-item label="别名">
          <el-input v-model="publishForm.aliases" type="textarea" :rows="3" placeholder="每行一个别名" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="publishVisible = false">取消</el-button>
        <el-button type="primary" @click="submitPublish">发布</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="editVisible" title="编辑 FAQ 答案" width="620px">
      <el-input v-model="editAnswer" type="textarea" :rows="8" />
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" @click="submitEdit">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="aliasVisible" title="FAQ 别名" width="620px">
      <div class="alias-add">
        <el-input v-model="newAlias" placeholder="新增问法别名" @keyup.enter="submitAlias" />
        <el-button type="primary" @click="submitAlias">新增</el-button>
      </div>
      <el-table :data="aliasTarget?.aliases ?? []">
        <el-table-column label="问法" min-width="240">
          <template #default="{ row }: { row: { normalized_question: string } }">
            {{ row.normalized_question }}
          </template>
        </el-table-column>
        <el-table-column label="向量" width="90">
          <template #default="{ row }: { row: { has_vector: boolean } }">
            {{ row.has_vector ? '有' : '无' }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="90" align="right">
          <template #default="{ row }: { row: { id: string } }">
            <el-button link type="danger" @click="removeAlias(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <el-dialog v-model="logsVisible" title="FAQ 命中日志" width="760px">
      <el-table :data="logRows">
        <el-table-column label="问题" min-width="260" prop="question" />
        <el-table-column label="匹配" width="90" prop="match_type" />
        <el-table-column label="时间" width="160">
          <template #default="{ row }: { row: FaqHitLog }">
            {{ formatTime(row.created_at) }}
          </template>
        </el-table-column>
      </el-table>
      <div class="pager">
        <el-pagination
          v-model:current-page="logPage.page"
          v-model:page-size="logPage.page_size"
          :total="logTotal"
          layout="total, prev, pager, next"
          background
          @current-change="loadLogs"
        />
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
.question {
  font-weight: 600;
  line-height: 1.5;
}
.answer-excerpt {
  margin-top: 4px;
  color: var(--el-text-color-regular);
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.stale {
  margin-top: 4px;
  color: var(--el-color-warning);
  font-size: 12px;
}
.alias-add {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}
.muted {
  color: var(--el-text-color-secondary);
}
.small {
  font-size: 12px;
}
.spacer {
  flex: 1;
}
.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
</style>
