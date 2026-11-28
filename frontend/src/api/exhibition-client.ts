/** 跨模块会展引擎 API：执行历史、配额视图、进度推进等。 */
import { request } from './client'
import type { ExhibitionHistory, QuotaSummary, DAGStatus, HandoverResult } from '@/data/exhibition-types'

const EXHIBITION_BASE = '/api/exhibition'

export async function fetchBoothHistory(boothNo: string): Promise<ExhibitionHistory> {
  const response = await request(`${EXHIBITION_BASE}/${boothNo}/history`)
  if (!response.ok) throw new Error('执行历史查询失败')
  return await response.json()
}

export async function advanceConstructionNode(nodeId: number): Promise<{ ok: boolean; reason: string }> {
  const response = await request(`${EXHIBITION_BASE}/advance/${nodeId}`, { method: 'POST' })
  return await response.json()
}

export async function fetchQuotaSummary(): Promise<QuotaSummary> {
  const response = await request(`${EXHIBITION_BASE}/quota`)
  if (!response.ok) throw new Error('配额数据读取失败')
  return await response.json()
}

export async function signoffChecklist(checklistId: number): Promise<{ ok: boolean; reason: string }> {
  const response = await request(`${EXHIBITION_BASE}/checklist/${checklistId}/signoff`, { method: 'POST' })
  return await response.json()
}

export async function confirmHandover(handoverId: number): Promise<HandoverResult> {
  const response = await request(`${EXHIBITION_BASE}/handover/${handoverId}/confirm`, { method: 'POST' })
  return await response.json()
}

export async function issueChangeOrder(changeId: number): Promise<{ ok: boolean; reason: string }> {
  const response = await request(`${EXHIBITION_BASE}/change/${changeId}/issue`, { method: 'POST' })
  return await response.json()
}

export async function fetchSafetyStatus(boothNo: string): Promise<{ ok: boolean; reason: string }> {
  const response = await request(`${EXHIBITION_BASE}/safety/${boothNo}`)
  return await response.json()
}

export async function fetchDAGStatus(): Promise<DAGStatus> {
  const response = await request(`${EXHIBITION_BASE}/dag/validate`)
  return await response.json()
}

export async function fetchScheduleConflicts(): Promise<{ conflicts: Record<string, unknown>[]; count: number }> {
  const response = await request(`${EXHIBITION_BASE}/conflicts`)
  return await response.json()
}

// ---------- 变更影响筛选与撤回办理 ----------

export interface ImpactFilters {
  module?: string
  booth_no?: string
  keyword?: string
}

export interface ChangeImpact {
  ok: boolean
  change_id: number
  change_no: string
  affected_booths: string[]
  filters: Record<string, string>
  nodes: Record<string, unknown>[]
  checklists: Record<string, unknown>[]
  total: number
  reason?: string
}

export interface WithdrawalReceipt {
  id: number
  撤回号: string
  变更单id: number
  变更登记编号: string
  变更内容: string
  影响展位: string
  恢复节点: { id: number; name: string }[]
  恢复验收项: { id: number; item: string }[]
  已重办跳过: Record<string, unknown>[]
  恢复节点数: number
  恢复验收项数: number
  办理说明: string
  [field: string]: unknown
}

export interface WithdrawalResult {
  ok: boolean
  idempotent?: boolean
  reason: string
  receipt_no?: string
  receipt?: WithdrawalReceipt
  restored_nodes?: { id: number; name: string }[]
  restored_checklists?: { id: number; item: string }[]
  already_handled?: Record<string, unknown>[]
  detail?: string
}

function impactQuery(filters: ImpactFilters): string {
  const params = new URLSearchParams()
  if (filters.module) params.set('module', filters.module)
  if (filters.booth_no) params.set('booth_no', filters.booth_no)
  if (filters.keyword) params.set('keyword', filters.keyword)
  const query = params.toString()
  return query ? `?${query}` : ''
}

export async function fetchChangeImpact(changeId: number, filters: ImpactFilters = {}): Promise<ChangeImpact> {
  const response = await request(`${EXHIBITION_BASE}/change/${changeId}/impact${impactQuery(filters)}`)
  if (!response.ok) throw new Error('变更影响明细查询失败')
  return await response.json()
}

export async function withdrawChange(changeId: number, filters: ImpactFilters = {}): Promise<WithdrawalResult> {
  const response = await request(`${EXHIBITION_BASE}/change/${changeId}/withdraw${impactQuery(filters)}`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
  const data = await response.json()
  if (!response.ok) return { ok: false, reason: data.detail ?? '撤回办理失败' }
  return data
}

export async function fetchWithdrawalByNo(receiptNo: string): Promise<{ ok: boolean; receipt?: WithdrawalReceipt; reason?: string }> {
  const response = await request(`${EXHIBITION_BASE}/withdrawals/by-no/${encodeURIComponent(receiptNo)}`)
  if (response.status === 404) {
    const data = await response.json()
    return { ok: false, reason: data.detail }
  }
  return await response.json()
}

export async function fetchWithdrawalsByChange(changeId: number): Promise<{ receipts: WithdrawalReceipt[]; count: number }> {
  const response = await request(`${EXHIBITION_BASE}/withdrawals/by-change/${changeId}`)
  return await response.json()
}

export async function fetchWithdrawalsByBooth(boothNo: string): Promise<{ receipts: WithdrawalReceipt[]; count: number }> {
  const response = await request(`${EXHIBITION_BASE}/withdrawals/by-booth/${encodeURIComponent(boothNo)}`)
  return await response.json()
}

// ---------- 图纸签结 ----------

export interface DrawingSignoff {
  id: number
  签结编号: string
  图纸类型: string
  关联展位: string
  图纸名称: string
  基础检查: string
  吊挂点负荷凭据: string
  负荷凭据状态: string
  [field: string]: unknown
}

export async function fetchSignoffByNo(signoffNo: string): Promise<{ signoff: DrawingSignoff; load_qualified: boolean } | { detail: string }> {
  const response = await request(`${EXHIBITION_BASE}/signoffs/${encodeURIComponent(signoffNo)}`)
  return await response.json()
}

// ---------- 交场核销与吊装受理 ----------

export interface HandoverSignoffStatus {
  ok: boolean
  handover_id: number
  slot: string
  bound_signoff_no: string
  signoff: DrawingSignoff | null
  load_qualified: boolean
  slot_competitors: Record<string, unknown>[]
  reason?: string
}

export async function fetchHandoverSignoffStatus(handoverId: number): Promise<HandoverSignoffStatus> {
  const response = await request(`${EXHIBITION_BASE}/handover/${handoverId}/signoff`)
  return await response.json()
}

export async function confirmHandoverWithSignoff(
  handoverId: number,
  signoffNo: string,
  supersede = false,
): Promise<Record<string, unknown> & { detail?: string }> {
  const response = await request(
    `${EXHIBITION_BASE}/handover/${handoverId}/confirm-with-signoff/${encodeURIComponent(signoffNo)}`,
    { method: 'POST', body: JSON.stringify({ supersede }) },
  )
  return await response.json()
}

export interface HoistingEvaluation {
  ok: boolean
  reason: string
  booth_no?: string
  candidates?: Record<string, unknown>[]
  eligible?: Record<string, unknown>[]
  accepted_signoff_no?: string
}

export async function fetchHoistingEvaluation(nodeId: number): Promise<HoistingEvaluation> {
  const response = await request(`${EXHIBITION_BASE}/construction/${nodeId}/hoisting-evaluation`)
  return await response.json()
}

export async function doHoisting(nodeId: number): Promise<Record<string, unknown> & { detail?: string }> {
  const response = await request(`${EXHIBITION_BASE}/construction/${nodeId}/hoisting`, { method: 'POST' })
  return await response.json()
}