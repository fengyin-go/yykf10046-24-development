<template>
  <section class="page settlement-page" data-module="settlement">
    <header class="page-head">
      <div>
        <h2>指标结算单</h2>
        <p class="page-desc">
          质检班长核对一笔物流改判时，可看到预测错例从哪一版对照的哪一格移走、这一变化归哪次结算；
          东站与西站指向同一误分类案例的改判只扣一次，旧报告始终能按原格还原。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="load-scenario" type="button" :disabled="scenarioLoading" @click="loadScenario">
          {{ scenarioLoading ? `场景载入中：${scenarioStep}` : '载入 C16/C17 验收场景' }}
        </button>
        <button class="btn" data-testid="refresh-board" type="button" @click="reload">刷新核对</button>
        <button class="btn primary" data-testid="open-create-sheet" type="button" @click="openSheetModal">
          登记结算单
        </button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" role="alert">{{ errorMessage }}</p>
    <p v-if="notice" class="notice-text" role="status">{{ notice }}</p>

    <div class="stat-row" data-testid="settlement-stats">
      <article class="stat-card">
        <span class="stat-label">基线模型误分数</span>
        <strong class="stat-value">{{ metric.基线误分数 ?? '—' }}</strong>
      </article>
      <article class="stat-card stat-highlight">
        <span class="stat-label">复算模型误分数（按实际接纳）</span>
        <strong class="stat-value" data-testid="recomputed-count">{{ metric.复算误分数 ?? '—' }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">本次接纳改判（去重案例）</span>
        <strong class="stat-value">{{ metric.接纳改判数 ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已采纳票 / 待核票</span>
        <strong class="stat-value">{{ summary.已采纳票 ?? 0 }} / {{ summary.待核票 ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">办结引用 / 重复送达拦截</span>
        <strong class="stat-value">{{ summary.已办结引用 ?? 0 }} / {{ summary.重复送达拦截 ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">对照报告 / 改判票</span>
        <strong class="stat-value">{{ summary.报告数 ?? 0 }} / {{ summary.票据数 ?? 0 }}</strong>
      </article>
    </div>

    <div class="formula-bar" data-testid="recompute-formula">
      <span>{{ metric.公式 || '尚未建立基线对照报告（可先载入验收场景）' }}</span>
      <button class="link" data-testid="recompute" type="button" :disabled="busyKey === 'recompute'" @click="recomputeApply">
        按实际接纳改判重新复算并回写性能指标
      </button>
    </div>

    <h3 class="section-title">改判移动与结算归属</h3>
    <div class="table-scroll">
      <table class="data-table" data-testid="movements-table">
        <thead>
          <tr>
            <th>案例</th><th>站点 / 票号</th><th>从哪一版对照</th><th>从哪一格（原数字）</th>
            <th>移至</th><th>归属结算单</th><th>采纳时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="move in movements" :key="`${move.引用编号}-${move.案例编号}`" :data-testid="`movement-${move.案例编号}`">
            <td><b>{{ move.案例编号 }}</b><span class="muted"> {{ move.案例类别 }}</span></td>
            <td>{{ move.站点 }}<br /><span class="muted">{{ move.票号 }}</span></td>
            <td>{{ move.从版本 }}</td>
            <td>{{ move.从格子名称 }}<br /><span class="muted">{{ move.从格子编号 }} · 原数字 {{ move.原格子数字 }}</span></td>
            <td>{{ move.到格子 }}</td>
            <td><span class="settle-no">{{ move.结算单号 }}</span></td>
            <td>{{ move.采纳时间 }}</td>
          </tr>
          <tr v-if="!movements.length">
            <td colspan="7" class="empty-state">暂无已接纳的改判移动；载入场景并办理东站已交回原件后，这里会显示格移动与结算归属</td>
          </tr>
        </tbody>
      </table>
    </div>

    <h3 class="section-title">异地改判票台账（东站 / 西站，指向同一误分类案例）</h3>
    <div class="table-scroll">
      <table class="data-table" data-testid="tickets-table">
        <thead>
          <tr>
            <th>票号</th><th>站点</th><th>案例</th><th>来源版本 / 格子</th><th>送达</th>
            <th>连接</th><th>实收材料</th><th>异地办理</th><th>核对结果</th><th>结算单 / 引用</th><th>流程操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="ticket in tickets"
            :key="ticket.id"
            :data-testid="`ticket-row-${ticket.票号}`"
            :data-result="String(ticket.办理结果)"
          >
            <td>{{ ticket.票号 }}<br /><span class="muted">纠错反馈 #{{ ticket.id }}</span></td>
            <td>{{ ticket.站点 }}</td>
            <td>{{ ticket.案例编号 }}<br /><span class="muted">{{ ticket.案例类别 }}</span></td>
            <td>{{ ticket.来源版本 }}<br /><span class="muted">{{ ticket.来源格子名称 }}</span></td>
            <td>{{ ticket.送达次数 }} 次</td>
            <td><span :class="['tag', ticket.连接状态 === '断线' ? 'tag-off' : 'tag-on']">{{ ticket.连接状态 }}</span></td>
            <td>
              {{ ticket.回交状态 }}
              <span v-if="materialCount(ticket) > 0" class="muted">（{{ materialCount(ticket) }} 项）</span>
            </td>
            <td>
              {{ ticket.异地办理 ? '已办理（分支）' : '未办理' }}
              <br v-if="ticket.异地办理" /><span v-if="ticket.异地办理" class="muted">{{ ticket.异地办理状态 }}</span>
            </td>
            <td>
              <span :class="['tag', resultClass(String(ticket.办理结果))]" data-testid="ticket-result">{{ ticket.办理结果 }}</span>
              <br v-if="ticket.冲突票号" /><span v-if="ticket.冲突票号" class="muted">冲突对象：{{ ticket.冲突票号 }}</span>
            </td>
            <td>{{ ticket.结算单号 || '—' }}<br /><span class="muted">{{ ticket.引用编号 || '—' }}</span></td>
            <td class="row-actions ticket-actions">
              <button class="link" type="button" :data-testid="`ticket-action-${ticket.票号}-claim`" :disabled="busyKey === `claim-${ticket.票号}`" @click="claim(ticket)">领取</button>
              <button class="link" type="button" :data-testid="`ticket-action-${ticket.票号}-disconnect`" @click="disconnect(ticket)">断线</button>
              <button class="link" type="button" :data-testid="`ticket-action-${ticket.票号}-remote-process`" @click="remoteProcess(ticket)">异地办理</button>
              <button class="link" type="button" :data-testid="`ticket-action-${ticket.票号}-return-materials`" @click="openMaterials(ticket)">回交材料</button>
              <button class="link primary-link" type="button" :data-testid="`ticket-action-${ticket.票号}-feedback-confirm`" @click="confirmFeedback(ticket)">办理反馈原件</button>
              <button class="link primary-link" type="button" :data-testid="`ticket-action-${ticket.票号}-adopt`" @click="adopt(ticket)">采纳结算</button>
              <button class="link danger-link" type="button" :data-testid="`ticket-action-${ticket.票号}-review-pending`" @click="markPending(ticket)">核对待核</button>
            </td>
          </tr>
          <tr v-if="!tickets.length">
            <td colspan="11" class="empty-state">暂无改判票；点击右上角「载入 C16/C17 验收场景」按题面顺序准备数据</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="check-grid">
      <section class="check-card" data-testid="check-taken">
        <h4>本次取用的改判</h4>
        <ul>
          <li v-for="line in takenLines" :key="`taken-${line.引用编号}`">
            {{ line.站点 }}票 {{ line.票号 }}：案例 <b>{{ line.案例编号 }}</b> 从 {{ line.从版本 }} / {{ line.从格子名称 }} 移走 → 归入 {{ line.结算单号 }}
          </li>
          <li v-if="!takenLines.length" class="muted">本次还没有接纳任何改判</li>
        </ul>
      </section>
      <section class="check-card" data-testid="check-west-pending">
        <h4>仍待确认的西站原件</h4>
        <ul>
          <li v-for="item in westPending" :key="`west-${item.ticket.票号}`">
            {{ item.ticket.票号 }}（案例 {{ item.ticket.案例编号 }}）：{{ item.核对结论 }}
          </li>
          <li v-if="!westPending.length" class="muted">没有待确认的西站原件</li>
        </ul>
      </section>
      <section class="check-card" data-testid="check-old-reports">
        <h4>旧报告（可还原案例与当时误分格）</h4>
        <ul>
          <li v-for="report in oldReports" :key="`old-${report.报告编号}`">
            <button class="link" type="button" :data-testid="`restore-${report.报告编号}`" @click="toggleReport(report.报告编号)">
              {{ report.报告编号 }} · {{ report.对照版本 }} · 案例 {{ report.案例总数 }}
            </button>
            <span class="muted">（格子数字 {{ formatCellNumbers(report.格子数字) }}）</span>
          </li>
          <li v-if="!oldReports.length" class="muted">暂无报告</li>
        </ul>
      </section>
    </div>

    <section v-if="expandedReport" class="report-panel" :data-testid="`report-panel-${expandedReport}`">
      <div class="report-head">
        <h4>报告 {{ expandedReport }} 发布快照还原</h4>
        <button class="btn ghost" type="button" data-testid="collapse-report" @click="expandedReport = ''; reportDetail = null">收起</button>
      </div>
      <template v-if="reportDetail">
        <p class="muted">
          {{ reportDetail.report.报告名称 }} ｜ {{ reportDetail.report.报告类型 }} ｜
          {{ reportDetail.report.对照版本 }} ｜ 发布于 {{ reportDetail.report.发布时间 }}
        </p>
        <div class="table-scroll">
          <table class="data-table" data-testid="restore-cells-table">
            <thead>
              <tr><th>格子编号</th><th>格子名称</th><th>预测类别</th><th>真实类别</th><th>当时数字</th><th>格子内案例</th></tr>
            </thead>
            <tbody>
              <tr v-for="cell in reportDetail.restored_cells" :key="cell.cell_id" :data-testid="`cell-${expandedReport}-${cell.cell_id}`">
                <td>{{ cell.cell_id }}</td>
                <td>{{ cell.格子名称 }}</td>
                <td>{{ cell.预测类别 || '—' }}</td>
                <td>{{ cell.真实类别 || '—' }}</td>
                <td><b data-testid="cell-number">{{ cell.数字 }}</b></td>
                <td>{{ cellCaseIds(cell).join('、') || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <h5>案例名册（按当时原格）</h5>
        <ul class="roster">
          <li v-for="caseItem in reportDetail.restored_cases" :key="`case-${caseItem.案例编号}`">
            <span class="case-chip">{{ caseItem.案例编号 }}</span>
            {{ caseItem.案例类别 }} → 原格 {{ caseItem.格子编号 }} {{ caseItem.格子名称 }}
          </li>
        </ul>
        <h5>格子变化轨迹</h5>
        <ul class="changes">
          <li v-for="(change, index) in reportDetail.cell_changes" :key="`change-${index}`">
            [{{ change.类型 }}] 案例 {{ change.案例编号 }} · {{ change.格子名称 || change.格子编号 }} · {{ change.结论 }}
            <span v-if="change.结算单号"> · 结算单 {{ change.结算单号 }}</span>
          </li>
          <li v-if="!reportDetail.cell_changes.length" class="muted">该报告发布后暂无关联变化</li>
        </ul>
      </template>
      <p v-else class="muted">正在还原报告快照…</p>
    </section>

    <h3 class="section-title">指标结算单清单</h3>
    <div class="table-scroll">
      <table class="data-table" data-testid="sheets-table">
        <thead>
          <tr><th>结算单号</th><th>结算名称</th><th>日期</th><th>负责人</th><th>基线</th><th>复算</th><th>接纳</th><th>状态</th><th>清单状态</th></tr>
        </thead>
        <tbody>
          <tr v-for="sheet in sheets" :key="sheet.id" :data-testid="`sheet-row-${sheet.id}`">
            <td>{{ sheet.结算单号 }}</td>
            <td>{{ sheet.结算名称 }}</td>
            <td>{{ sheet.结算日期 }}</td>
            <td>{{ sheet.负责人 }}</td>
            <td>{{ sheet.基线误分数 }}</td>
            <td><b>{{ sheet.复算误分数 }}</b></td>
            <td>{{ sheet.接纳改判数 }}</td>
            <td>{{ sheet.status }}</td>
            <td>{{ sheet.清单状态 }}</td>
          </tr>
          <tr v-if="!sheets.length">
            <td colspan="9" class="empty-state">还没有结算单；东站改判被采纳时会自动建立，也可手动登记</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="materialsModal" class="modal-backdrop" data-testid="materials-modal">
      <form class="modal" @submit.prevent="submitMaterials">
        <h3>回交实收材料 · {{ materialsModal.ticketKey }}</h3>
        <p class="muted">东站恢复后以实收材料交回结算；提交后异地分支已办的错例与引用会同步回写主台账。</p>
        <label class="create-field">
          <span>材料清单（每行一项）</span>
          <textarea v-model="materialsModal.text" rows="5" data-testid="materials-textarea" class="wide-input"></textarea>
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="materialsModal = null">取消</button>
          <button class="btn primary" data-testid="submit-materials" type="submit" :disabled="busyKey === 'materials'">
            {{ busyKey === 'materials' ? '回写中…' : '回交并同步回写' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showSheetModal" class="modal-backdrop" data-testid="sheet-modal">
      <form class="modal" @submit.prevent="submitSheet">
        <h3>登记指标结算单</h3>
        <label class="create-field"><span>结算名称</span><input v-model="sheetForm.结算名称" data-testid="sheet-name" required /></label>
        <label class="create-field"><span>结算单号（留空自动生成）</span><input v-model="sheetForm.结算单号" data-testid="sheet-no" /></label>
        <label class="create-field"><span>基线模型误分数（留空按初版报告格子数字合计）</span>
          <input v-model="sheetForm.基线误分数" data-testid="sheet-baseline" inputmode="numeric" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showSheetModal = false">取消</button>
          <button class="btn primary" data-testid="submit-sheet" type="submit">建立结算单</button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>所有去重、冲突裁决与复算均在后端事务内完成；前端只负责核对与办理</span>
      <span v-if="loading" class="muted">加载中…</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { runAction as runModuleAction } from '@/api/backend-service'
import { settlementApi, type JsonRecord } from '@/api/settlement'

const board = ref<JsonRecord | null>(null)
const loading = ref(false)
const errorMessage = ref('')
const notice = ref('')
const busyKey = ref('')

const showSheetModal = ref(false)
const sheetForm = ref({ 结算名称: '', 结算单号: '', 基线误分数: '' })

const materialsModal = ref<{ ticketKey: string; text: string } | null>(null)

const expandedReport = ref('')
const reportDetail = ref<JsonRecord | null>(null)

const scenarioLoading = ref(false)
const scenarioStep = ref('')

const metric = computed<JsonRecord>(() => board.value?.metric ?? {})
const summary = computed<JsonRecord>(() => board.value?.summary ?? {})
const tickets = computed<JsonRecord[]>(() => (board.value?.tickets as JsonRecord[]) ?? [])
const sheets = computed<JsonRecord[]>(() => (board.value?.sheets as JsonRecord[]) ?? [])
const movements = computed<JsonRecord[]>(() => (board.value?.movements as JsonRecord[]) ?? [])
const takenLines = computed<JsonRecord[]>(() => (board.value?.check?.本次取用的改判 as JsonRecord[]) ?? [])
const westPending = computed<JsonRecord[]>(() => (board.value?.check?.仍待确认的西站原件 as JsonRecord[]) ?? [])
const oldReports = computed<JsonRecord[]>(() => (board.value?.check?.旧报告 as JsonRecord[]) ?? [])

function materialCount(ticket: JsonRecord): number {
  return Array.isArray(ticket.回交材料) ? ticket.回交材料.length : 0
}

function cellCaseIds(cell: JsonRecord): string[] {
  if (!Array.isArray(cell.cases)) return []
  return cell.cases
    .map((item: JsonRecord | string) => (typeof item === 'string' ? item : String(item.案例编号 ?? '')))
    .filter(Boolean)
}

function formatCellNumbers(map: JsonRecord): string {
  if (!map || typeof map !== 'object') return ''
  return Object.entries(map)
    .map(([key, value]) => `${key}=${String(value)}`)
    .join('，')
}

function resultClass(result: string): string {
  if (result === '已采纳') return 'tag-ok'
  if (result === '待核') return 'tag-warn'
  if (result === '断线待回交') return 'tag-off'
  return 'tag-info'
}

async function reload(): Promise<void> {
  loading.value = true
  errorMessage.value = ''
  try {
    board.value = await settlementApi.board()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '结算看板读取失败'
  } finally {
    loading.value = false
  }
}

async function runBusy(key: string, task: () => Promise<JsonRecord | { ok?: boolean; message?: string }>): Promise<void> {
  busyKey.value = key
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await task()
    notice.value = (result as JsonRecord).message ?? '操作已完成'
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    busyKey.value = ''
  }
}

function claim(ticket: JsonRecord): void {
  const key = String(ticket.票号)
  void runBusy(`claim-${key}`, () => settlementApi.claimTicket(key, String(ticket.领取工作台 || '东站独立结算工作台')))
}

function disconnect(ticket: JsonRecord): void {
  const key = String(ticket.票号)
  void runBusy(`disconnect-${key}`, () => settlementApi.disconnectTicket(key, '独立工作台与主报告连接中断'))
}

function remoteProcess(ticket: JsonRecord): void {
  const key = String(ticket.票号)
  void runBusy(`remote-${key}`, () => settlementApi.remoteProcessTicket(key))
}

function adopt(ticket: JsonRecord): void {
  const key = String(ticket.票号)
  void runBusy(`adopt-${key}`, () => settlementApi.adoptTicket(key))
}

function markPending(ticket: JsonRecord): void {
  const key = String(ticket.票号)
  void runBusy(`pending-${key}`, () =>
    settlementApi.reviewTicket(key, '待核', '质检班长核对：同案例存在东站实收材料票，本票转待核'),
  )
}

async function confirmFeedback(ticket: JsonRecord): Promise<void> {
  busyKey.value = `feedback-${ticket.票号}`
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await runModuleAction('feedback', Number(ticket.id), '确认纠错')
    if (!result.ok) throw new Error(result.message)
    notice.value = result.message || '纠错反馈已办理并完成结算'
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '纠错反馈办理失败'
  } finally {
    busyKey.value = ''
  }
}

function openMaterials(ticket: JsonRecord): void {
  const key = String(ticket.票号)
  const preset =
    key === 'T-EAST-C16'
      ? '东站实收材料：C16 物流错例原件照片（含模型判定截图）\n东站独立结算工作台交接单：实际参与模型错例 C16、引用 REF-T-EAST-C16'
      : ''
  materialsModal.value = { ticketKey: key, text: preset }
}

async function submitMaterials(): Promise<void> {
  if (!materialsModal.value) return
  const { ticketKey, text } = materialsModal.value
  const materials = text.split('\n').map((line) => line.trim()).filter(Boolean)
  if (!materials.length) {
    errorMessage.value = '请至少填写一项实收材料'
    return
  }
  await runBusy('materials', () => settlementApi.returnMaterials(ticketKey, materials))
  materialsModal.value = null
}

function openSheetModal(): void {
  sheetForm.value = { 结算名称: `${new Date().toISOString().slice(0, 10)} 模型误分指标结算单`, 结算单号: '', 基线误分数: '' }
  showSheetModal.value = true
}

async function submitSheet(): Promise<void> {
  const payload: JsonRecord = {
    结算名称: sheetForm.value.结算名称.trim(),
    结算单号: sheetForm.value.结算单号.trim(),
  }
  if (sheetForm.value.基线误分数.trim()) {
    payload.基线误分数 = Number(sheetForm.value.基线误分数.trim())
  }
  await runBusy('create-sheet', () => settlementApi.createSheet(payload))
  showSheetModal.value = false
}

async function recomputeApply(): Promise<void> {
  await runBusy('recompute', () => settlementApi.recomputeApply())
}

async function toggleReport(reportNo: string): Promise<void> {
  if (expandedReport.value === reportNo) {
    expandedReport.value = ''
    reportDetail.value = null
    return
  }
  expandedReport.value = reportNo
  reportDetail.value = null
  try {
    reportDetail.value = await settlementApi.reportDetail(reportNo)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '报告还原失败'
  }
}

/** 一键按题面顺序载入 C16/C17 初始场景（幂等：固定编号重复点击不会产生重复引用）。 */
async function loadScenario(): Promise<void> {
  scenarioLoading.value = true
  errorMessage.value = ''
  notice.value = ''
  const steps: Array<[string, () => Promise<unknown>]> = [
    ['建立初版报告 RPT-S11-INIT（C16=7 格、C17=4 格）', () => settlementApi.createReport({
      报告编号: 'RPT-S11-INIT',
      报告名称: '物流售后误分格初版报告',
      报告类型: '初版报告',
      对照版本: 'V1-主对照',
      版本号: 'v1',
      版本A: '模型v3-线上',
      版本B: 'V1-主对照',
      负责人: '质检班长',
      cells: [
        { 格子编号: 'G-LOG', 格子名称: '物流误分格', 预测类别: '售后', 真实类别: '物流', 数字: 7,
          cases: [{ 案例编号: 'C16', 案例类别: '物流', 描述: '东站物流改判案例 C16' }] },
        { 格子编号: 'G-AFT', 格子名称: '售后误分格', 预测类别: '物流', 真实类别: '售后', 数字: 4,
          cases: [{ 案例编号: 'C17', 案例类别: '售后', 描述: '售后错例 C17' }] },
      ],
    })],
    ['东站送达 C16 票 D-E-1', () => settlementApi.deliverTicket({
      票号: 'T-EAST-C16', 站点: '东站', 案例编号: 'C16', 案例类别: '物流',
      预测编号: 'PRED-C16', 正确类别: '物流',
      错误说明: '物流错例 C16 被模型误分到售后格',
      来源报告编号: 'RPT-S11-INIT', 来源格子编号: 'G-LOG',
      送达编号: 'D-E-1', 送达来源: '东站纠错台',
      领取工作台: '东站独立结算工作台', 负责人: '东站质检员',
    })],
    ['独立工作台领取东站票', () => settlementApi.claimTicket('T-EAST-C16', '东站独立结算工作台')],
    ['东站工作台断线', () => settlementApi.disconnectTicket('T-EAST-C16', '独立工作台与主报告网络中断')],
    ['西站对同一 C16 送达另一改判', () => settlementApi.deliverTicket({
      票号: 'T-WEST-C16', 站点: '西站', 案例编号: 'C16', 案例类别: '物流',
      预测编号: 'PRED-C16', 正确类别: '物流',
      错误说明: '西站对同一条 C16 发出的另一改判',
      来源报告编号: 'RPT-S11-INIT', 来源格子编号: 'G-LOG',
      送达编号: 'D-W-1', 送达来源: '西站质检台', 负责人: '西站质检员',
    })],
    ['西站发布 V2 更新对照', () => settlementApi.createReport({
      报告编号: 'RPT-S11-WEST-UPDATE',
      报告名称: '西站更新对照结果（C16 改判后）',
      报告类型: '更新对照',
      对照版本: 'V2-西站更新对照',
      版本号: 'v2-west',
      版本A: 'V1-主对照',
      版本B: 'V2-西站更新对照',
      基于报告: 'RPT-S11-INIT',
      负责人: '西站另一位质检员',
      cells: [
        { 格子编号: 'G-LOG', 格子名称: '物流误分格', 预测类别: '售后', 真实类别: '物流', 数字: 6 },
        { 格子编号: 'G-AFT', 格子名称: '售后误分格', 预测类别: '物流', 真实类别: '售后', 数字: 4,
          cases: [{ 案例编号: 'C17', 案例类别: '售后' }] },
      ],
      cases: [
        { 案例编号: 'C16', 案例类别: '物流', 格子编号: 'G-LOG-FIX', 格子名称: '西站改判后·物流正确格',
          描述: '西站改判 C16 应归物流' },
        { 案例编号: 'C17', 案例类别: '售后', 格子编号: 'G-AFT', 格子名称: '售后误分格' },
      ],
      改判记录: [
        { 案例编号: 'C16', 站点: '西站', 票号: 'T-WEST-C16',
          到格子编号: 'G-LOG-FIX', 到格子名称: '西站改判后·物流正确格',
          结论: '分支发布更新·待结算核对' },
      ],
    })],
    ['东站同票第二次送达 D-E-2', () => settlementApi.deliverTicket({
      票号: 'T-EAST-C16', 站点: '东站', 案例编号: 'C16',
      送达编号: 'D-E-2', 送达来源: '东站纠错台（重发）',
    })],
  ]
  try {
    for (const [label, step] of steps) {
      scenarioStep.value = label
      await step()
    }
    notice.value = 'C16/C17 验收场景已载入：下一步可对东站票依次「异地办理 → 回交材料 → 办理反馈原件」，再对西站票「核对待核」'
    await reload()
  } catch (error) {
    errorMessage.value = `场景载入中断：${error instanceof Error ? error.message : '未知错误'}`
    await reload()
  } finally {
    scenarioLoading.value = false
    scenarioStep.value = ''
  }
}

onMounted(() => {
  void reload()
})
</script>

<style scoped>
.settlement-page .section-title {
  margin: 18px 0 8px;
  font-size: 15px;
}
.stat-highlight {
  border-color: #1f6feb;
  background: #f0f6ff;
}
.stat-highlight .stat-value {
  color: #1f6feb;
}
.formula-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  background: #fff;
  border: 1px dashed var(--border);
  border-radius: 8px;
  padding: 10px 14px;
  margin-bottom: 12px;
  font-size: 13px;
  color: #334155;
}
.notice-text {
  background: #ecfdf3;
  border: 1px solid #abefc6;
  color: #067647;
  padding: 8px 12px;
  border-radius: 6px;
  font-size: 13px;
}
.muted {
  color: var(--muted);
  font-size: 12px;
}
.settle-no {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: #1f6feb;
}
.tag {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 12px;
  white-space: nowrap;
}
.tag-on { background: #e7f6ec; color: #15803d; }
.tag-off { background: #fef3c7; color: #b45309; }
.tag-ok { background: #e7f6ec; color: #15803d; }
.tag-warn { background: #fdecec; color: #b42318; }
.tag-info { background: #eef2ff; color: #4338ca; }
.ticket-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  min-width: 260px;
}
.primary-link { font-weight: 600; }
.danger-link { color: #b42318; }
.check-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin: 14px 0;
}
.check-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px 14px;
}
.check-card h4 {
  margin: 0 0 8px;
  font-size: 13px;
  color: #0f172a;
}
.check-card ul {
  margin: 0;
  padding-left: 18px;
  font-size: 12.5px;
  line-height: 1.7;
}
.report-panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px 16px;
  margin: 12px 0;
}
.report-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.report-head h4 { margin: 0; }
.roster, .changes {
  font-size: 13px;
  line-height: 1.8;
  padding-left: 18px;
}
.case-chip {
  display: inline-block;
  background: #eef2ff;
  color: #4338ca;
  border-radius: 4px;
  padding: 0 6px;
  font-weight: 600;
  margin-right: 4px;
}
.wide-input {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 8px;
  font: inherit;
  resize: vertical;
}
@media (max-width: 1100px) {
  .check-grid { grid-template-columns: 1fr; }
}
</style>
