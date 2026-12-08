export const QUESTION_TYPE_LABELS: Record<string, string> = {
  factual: '事实性',
  multi_condition: '多条件',
  multi_hop: '多跳',
  ambiguous: '模糊',
  long: '长问题',
  no_answer: '无答案',
}

export const RISK_LABELS: Record<string, string> = {
  high: '高',
  medium: '中',
  low: '低',
}

export const RISK_TONES: Record<string, 'danger' | 'warning' | 'info'> = {
  high: 'danger',
  medium: 'warning',
  low: 'info',
}

export const ERROR_TYPE_LABELS: Record<string, string> = {
  retrieval_miss: '检索遗漏',
  retrieval_noise: '检索噪声',
  knowledge_error: '知识错误',
  knowledge_outdated: '知识过期',
  hallucination: '事实幻觉',
  answer_omission: '答案遗漏',
  off_topic: '答非所问',
  citation_error: '引用错误',
  business_rule_error: '业务规则错误',
}

export const TASK_STATUS_LABELS: Record<string, string> = {
  pending: '待执行',
  running: '执行中',
  succeeded: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

export const TASK_STATUS_TONES: Record<string, 'info' | 'primary' | 'success' | 'danger'> = {
  pending: 'info',
  running: 'primary',
  succeeded: 'success',
  failed: 'danger',
  cancelled: 'info',
}

export const REVIEW_STATUS_LABELS: Record<string, string> = {
  pending: '待复核',
  in_review: '复核中',
  passed: '合格',
  failed: '不合格',
  disputed: '有争议',
}

export const REVIEW_STATUS_TONES: Record<string, 'info' | 'warning' | 'success' | 'danger'> = {
  pending: 'warning',
  in_review: 'info',
  passed: 'success',
  failed: 'danger',
  disputed: 'warning',
}

export const METRIC_LABELS: Record<string, string> = {
  faithfulness: '忠实度',
  context_precision: '上下文精确率',
  context_recall: '上下文召回率',
  answer_correctness: '答案正确性',
  answer_relevancy: '答案相关性',
  no_answer_correct: '拒答正确',
}

export const ALL_METRICS = [
  'faithfulness',
  'context_precision',
  'context_recall',
  'answer_correctness',
  'answer_relevancy',
]

export function metricLabel(key: string): string {
  return METRIC_LABELS[key] ?? key
}

export function formatScore(value: unknown): string {
  if (typeof value !== 'number' || Number.isNaN(value)) return '—'
  return value.toFixed(3)
}
