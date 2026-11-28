import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  values: Record<string, unknown> = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, values }),
  })
  return await response.json()
}

export type EvidenceRequestView = {
  request_id: number
  request_code: string
  grant_id: number
  grant_code: string
  accident_code: string
  log_id: number
  log_code: string
  log_version: number
  fingerprint: string
  status: string
  original: boolean
  requester: string
  requested_at: string
  returned_at: string
  content: string
  permission_at_evidence: string
  permission_now: string
  grant_revoked_at: string
  sufficient: boolean
  reason: string
}

export type EvidenceChain = {
  ok: boolean
  accident_id: number
  accident_code: string
  accident_status: string
  closed: boolean
  can_close: boolean
  sufficient: boolean
  original_request_sufficient: boolean
  message: string
  selected_evidence: EvidenceRequestView[]
  logs: {
    log_id: number
    log_code: string
    versions: number[]
    selected_version: number | null
    selected_request_id: number | null
    original_request_id: number
    original_request_sufficient: boolean
    message: string
    requests: EvidenceRequestView[]
  }[]
  grants: {
    grant_id: number
    grant_code: string
    status: string
    log_code: string
    log_version: number
    revoked_at: string
    revoke_reason: string
  }[]
  conflicts: { log_code: string; versions: number[]; reason: string }[]
  invalid_requests: { request_id: number; reason: string }[]
  closure_snapshot: Record<string, string | number>[]
  closed_at: string
}

export async function loadEvidenceChain(accidentId: number): Promise<EvidenceChain> {
  const response = await request(`/api/accident_log/${accidentId}/evidence`)
  if (!response.ok) throw new Error('事故证据链读取失败')
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
