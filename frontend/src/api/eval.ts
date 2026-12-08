/**
 * 评测模块 API：数据集、样本、任务、结果、人工复核与回归对比。
 * 复用统一 http 封装（令牌、刷新、错误信封）。
 */
import { http } from './http'

export type EvalQuestionType =
  | 'factual'
  | 'multi_condition'
  | 'multi_hop'
  | 'ambiguous'
  | 'long'
  | 'no_answer'

export interface EvalDatasetItem {
  id: string
  name: string
  description: string | null
  version: number
  sample_count: number
  created_at: string
}

export interface EvalDatasetListResponse {
  items: EvalDatasetItem[]
  total: number
  page: number
  page_size: number
}

export interface EvalSampleItem {
  id: string
  dataset_id: string
  question: string
  question_type: string
  reference: string | null
  reference_complete: boolean
  risk_level: string
  doc_scope: Record<string, unknown>
  source: string
  status: string
  created_at: string
}

export interface EvalSampleListResponse {
  items: EvalSampleItem[]
  total: number
  page: number
  page_size: number
}

export interface EvalTaskItem {
  id: string
  dataset_id: string | null
  dataset_version: number
  name: string | null
  status: string
  config_snapshot: Record<string, unknown>
  stats: Record<string, unknown>
  error_message: string | null
  created_at: string
}

export interface EvalTaskListResponse {
  items: EvalTaskItem[]
  total: number
  page: number
  page_size: number
}

export interface EvalResultItem {
  id: string
  task_id: string
  question: string
  question_type: string
  reference: string | null
  response: string
  hit_count: number
  elapsed_ms: number
  scores: Record<string, number>
  reasons: Record<string, unknown>
  status: string
  review_status: string
  review_priority: string
  risk_level: string
  failure_reason: string | null
}

export interface EvalResultListResponse {
  items: EvalResultItem[]
  total: number
  page: number
  page_size: number
}

export interface EvalReviewItem {
  id: string
  result_id: string
  reviewer_name: string | null
  human_scores: Record<string, number>
  total_score: number
  veto: boolean
  error_types: string[]
  verdict: string
  reason: string | null
  created_at: string
}

export interface EvalQueueResponse {
  items: EvalResultItem[]
  total: number
}

export interface EvalCompareResponse {
  metric_diffs: Record<string, { base: number | null; candidate: number | null; diff: number | null }>
  improved: Array<Record<string, unknown>>
  regressed: Array<Record<string, unknown>>
}

export interface EvalTaskCreatePayload {
  dataset_id: string
  name?: string
  top_k?: number
  doc_type?: string
  generation_model?: string
  eval_model?: string
  metrics?: string[]
  review_threshold?: number
  gen_concurrency?: number
  judge_concurrency?: number
}

export interface EvalReviewSubmitPayload {
  human_scores: Record<string, number>
  veto: boolean
  error_types?: string[]
  reason?: string
  promote_to_dataset?: boolean
  target_dataset_id?: string
}

export const evalApi = {
  // ---- 数据集 ----
  listDatasets: (params: { name?: string; page?: number; page_size?: number }) =>
    http.get<EvalDatasetListResponse>('/eval/datasets', params),
  createDataset: (data: { name: string; description?: string }) =>
    http.post<EvalDatasetItem>('/eval/datasets', data),
  getDataset: (id: string) => http.get<EvalDatasetItem>(`/eval/datasets/${id}`),
  updateDataset: (id: string, data: { name?: string; description?: string }) =>
    http.put<EvalDatasetItem>(`/eval/datasets/${id}`, data),
  deleteDataset: (id: string) => http.delete<{ deleted: boolean }>(`/eval/datasets/${id}`),

  // ---- 样本 ----
  listSamples: (datasetId: string, params: { question_type?: string; status?: string; page?: number; page_size?: number }) =>
    http.get<EvalSampleListResponse>(`/eval/datasets/${datasetId}/samples`, params),
  addSample: (datasetId: string, data: Partial<EvalSampleItem>) =>
    http.post<EvalSampleItem>(`/eval/datasets/${datasetId}/samples`, data),
  updateSample: (datasetId: string, sampleId: string, data: Partial<EvalSampleItem>) =>
    http.put<EvalSampleItem>(`/eval/datasets/${datasetId}/samples/${sampleId}`, data),
  importRows: (datasetId: string, rows: Array<Record<string, unknown>>) =>
    http.post<{ created: number; errors: Array<{ row_index: number; message: string }> }>(
      `/eval/datasets/${datasetId}/samples/import`,
      { rows },
    ),
  importFile: (datasetId: string, form: FormData) =>
    http.upload<{ created: number; errors: Array<{ row_index: number; message: string }> }>(
      `/eval/datasets/${datasetId}/samples/import-file`,
      form,
    ),
  backfill: (datasetId: string, data: { qa_record_id: string; question_type: string; reference: string; risk_level?: string }) =>
    http.post<EvalSampleItem>(`/eval/datasets/${datasetId}/samples/backfill`, data),

  // ---- 任务 ----
  listTasks: (params: { status?: string; page?: number; page_size?: number }) =>
    http.get<EvalTaskListResponse>('/eval/tasks', params),
  createTask: (data: EvalTaskCreatePayload) => http.post<EvalTaskItem>('/eval/tasks', data),
  getTask: (id: string) => http.get<EvalTaskItem>(`/eval/tasks/${id}`),
  cancelTask: (id: string) => http.post<EvalTaskItem>(`/eval/tasks/${id}/cancel`),
  rerunFailed: (id: string) => http.post<EvalTaskItem>(`/eval/tasks/${id}/rerun-failed`),
  listResults: (taskId: string, params: { status?: string }) =>
    http.get<EvalResultListResponse>(`/eval/tasks/${taskId}/results`, params),
  compare: (base_task_id: string, candidate_task_id: string) =>
    http.post<EvalCompareResponse>('/eval/tasks/compare', { base_task_id, candidate_task_id }),

  // ---- 人工复核 ----
  reviewQueue: (params: { status?: string; priority?: string; page?: number; page_size?: number }) =>
    http.get<EvalQueueResponse>('/eval/reviews/queue', params),
  reviewDetail: (resultId: string) =>
    http.get<{ result: EvalResultItem; reviews: EvalReviewItem[] }>(
      `/eval/reviews/results/${resultId}`,
    ),
  submitReview: (resultId: string, data: EvalReviewSubmitPayload) =>
    http.post<EvalReviewItem>(`/eval/reviews/results/${resultId}/submit`, data),
}
