import { http } from './http'
import type {
  FaqCandidateListResponse,
  FaqEntry,
  FaqEntryListResponse,
  FaqHitLogListResponse,
  FaqPublishPayload,
} from './types'

export interface FaqListParams {
  status?: string
  page?: number
  page_size?: number
}

export const faqApi = {
  listCandidates: (params: FaqListParams) =>
    http.get<FaqCandidateListResponse>('/faq-candidates', params),
  candidateDetail: (id: string) => http.get<FaqEntry>(`/faq-candidates/${id}`),
  updateCandidate: (
    id: string,
    body: { representative_question?: string; answer?: string; sources?: unknown[] },
  ) => http.put<Record<string, unknown>>(`/faq-candidates/${id}`, body),
  publishCandidate: (id: string, body: FaqPublishPayload = {}) =>
    http.post<FaqEntry>(`/faq-candidates/${id}/publish`, body),
  rejectCandidate: (id: string, note?: string) =>
    http.post<Record<string, unknown>>(`/faq-candidates/${id}/reject`, { note }),
  reopenCandidate: (id: string, note?: string) =>
    http.post<Record<string, unknown>>(`/faq-candidates/${id}/reopen`, { note }),

  listEntries: (params: FaqListParams) => http.get<FaqEntryListResponse>('/faq', params),
  entryDetail: (id: string) => http.get<FaqEntry>(`/faq/${id}`),
  updateEntry: (id: string, body: { answer?: string; sources?: unknown[] }) =>
    http.put<FaqEntry>(`/faq/${id}`, body),
  offlineEntry: (id: string) => http.post<FaqEntry>(`/faq/${id}/offline`, {}),
  republishEntry: (id: string) => http.post<FaqEntry>(`/faq/${id}/publish`, {}),
  addAlias: (id: string, question: string) =>
    http.post<FaqEntry>(`/faq/${id}/aliases`, { question }),
  deleteAlias: (id: string, aliasId: string) =>
    http.delete<FaqEntry>(`/faq/${id}/aliases/${aliasId}`),
  hitLogs: (id: string, params: { page?: number; page_size?: number }) =>
    http.get<FaqHitLogListResponse>(`/faq/${id}/hit-logs`, params),
}
