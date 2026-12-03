/** 指标结算单专用接口封装：看板、格子报告、改判票生命周期与复算。 */
import { request } from './client'

export type JsonRecord = Record<string, any>

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) {
    throw new Error(`接口返回 ${response.status}，结算数据读取失败`)
  }
  return (await response.json()) as T
}

async function postJson<T>(path: string, body: JsonRecord = {}): Promise<T> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  const data = (await response.json().catch(() => ({}))) as JsonRecord
  if (!response.ok || data.ok === false) {
    throw new Error(data.message || `结算操作失败（HTTP ${response.status}）`)
  }
  return data as T
}

export const settlementApi = {
  board(): Promise<JsonRecord> {
    return getJson<JsonRecord>('/api/settlement/board')
  },
  recomputePreview(): Promise<JsonRecord> {
    return getJson<JsonRecord>('/api/settlement/recompute')
  },
  recomputeApply(): Promise<JsonRecord> {
    return postJson<JsonRecord>('/api/settlement/recompute', {})
  },
  createSheet(payload: JsonRecord): Promise<JsonRecord> {
    return postJson<JsonRecord>('/api/settlement/sheets', payload)
  },
  createReport(payload: JsonRecord): Promise<JsonRecord> {
    return postJson<JsonRecord>('/api/settlement/reports', payload)
  },
  reportDetail(reportKey: string): Promise<JsonRecord> {
    return getJson<JsonRecord>(`/api/settlement/reports/${encodeURIComponent(reportKey)}`)
  },
  deliverTicket(payload: JsonRecord): Promise<JsonRecord> {
    return postJson<JsonRecord>('/api/settlement/tickets/deliver', payload)
  },
  claimTicket(ticketKey: string, workbench: string): Promise<JsonRecord> {
    return postJson<JsonRecord>(
      `/api/settlement/tickets/${encodeURIComponent(ticketKey)}/claim`,
      { 工作台: workbench, 操作员: '结算工作台员' },
    )
  },
  disconnectTicket(ticketKey: string, reason: string): Promise<JsonRecord> {
    return postJson<JsonRecord>(
      `/api/settlement/tickets/${encodeURIComponent(ticketKey)}/disconnect`,
      { 原因: reason },
    )
  },
  remoteProcessTicket(ticketKey: string): Promise<JsonRecord> {
    return postJson<JsonRecord>(
      `/api/settlement/tickets/${encodeURIComponent(ticketKey)}/remote-process`,
      { 说明: '异地独立工作台断线期间完成核对办理' },
    )
  },
  returnMaterials(ticketKey: string, materials: string[]): Promise<JsonRecord> {
    return postJson<JsonRecord>(
      `/api/settlement/tickets/${encodeURIComponent(ticketKey)}/return-materials`,
      { 材料清单: materials, 回交人: '东站联络员' },
    )
  },
  adoptTicket(ticketKey: string): Promise<JsonRecord> {
    return postJson<JsonRecord>(
      `/api/settlement/tickets/${encodeURIComponent(ticketKey)}/adopt`,
      { 操作员: '质检班长' },
    )
  },
  reviewTicket(ticketKey: string, result: '采纳' | '待核', note: string): Promise<JsonRecord> {
    return postJson<JsonRecord>(
      `/api/settlement/tickets/${encodeURIComponent(ticketKey)}/review`,
      { 结果: result, 说明: note },
    )
  },
}
