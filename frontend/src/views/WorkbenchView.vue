<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="meta.key === 'accident_log'"
              class="link"
              type="button"
              :data-testid="`evidence-${row.id}`"
              @click="openEvidence(row)"
            >
              查看证据链
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}<em v-if="isRequired(field)"> *</em></span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="isRequired(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <section v-if="meta.key === 'accident_log'" class="evidence-panel" data-testid="evidence-panel">
      <header class="evidence-head">
        <div>
          <h3>事故取证与结案证据链</h3>
          <p class="page-desc">
            仅事故证据授权单覆盖的原日志可计入结案；同一结案不能同时引用同一日志的两个版本。
          </p>
        </div>
        <button v-if="chainRow" class="btn ghost" data-testid="close-evidence" type="button" @click="chainRow = null">
          收起
        </button>
      </header>
      <p v-if="!chainRow" class="empty-state">在下方列表点击「查看证据链」，核对原取证申请是否足以继续结案。</p>
      <template v-else>
        <p class="evidence-summary" :class="{ ok: chain?.can_close, warn: chain && !chain.can_close }" data-testid="evidence-message">
          {{ chain?.message }}
        </p>
        <p class="evidence-checks">
          <span>原取证申请是否足以结案：<strong>{{ chain?.original_request_sufficient ? '是' : '否' }}</strong></span>
          <span v-if="chain?.closed">结案时间：{{ chain.closed_at }}</span>
        </p>
        <table v-if="chain?.logs.length" class="data-table">
          <thead>
            <tr><th>日志</th><th>版本</th><th>原取证申请</th><th>能否继续结案</th><th>当前许可</th></tr>
          </thead>
          <tbody>
            <tr v-for="log in chain.logs" :key="log.log_id" :data-testid="`evidence-log-${log.log_code}`">
              <td>{{ log.log_code }}</td>
              <td>{{ log.versions.map((v) => `v${v}`).join(' / ') }}</td>
              <td>{{ log.requests.find((item) => item.original)?.request_code ?? '—' }}</td>
              <td>{{ log.message }}</td>
              <td>
                <span v-for="item in log.requests" :key="item.request_id" class="evidence-tag">
                  {{ item.request_code }} {{ item.status }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-if="chain?.conflicts.length" class="evidence-conflicts">
          <p v-for="conflict in chain.conflicts" :key="conflict.log_code">{{ conflict.reason }}</p>
        </div>
        <div v-if="chain?.closure_snapshot.length" class="evidence-snapshot">
          <h4>结案证据快照（保留取证时的许可与版本）</h4>
          <p v-for="item in chain.closure_snapshot" :key="String(item.证据申请号)">
            日志 {{ item.日志编号 }} v{{ item.日志版本 }}｜取证时许可：{{ item.取证时授权状态 }}｜结案时许可：{{ item.结案时授权状态 }}
          </p>
        </div>
        <form v-if="chain && !chain.closed" class="evidence-close" @submit.prevent="submitClosure">
          <label v-for="item in chain.selected_evidence" :key="item.request_id" class="evidence-pick">
            <input v-model="closeSelection" type="checkbox" :value="item.request_id" />
            采用 {{ item.log_code }} v{{ item.log_version }}（{{ item.request_code }}）
          </label>
          <button class="btn primary" data-testid="submit-closure" type="submit" :disabled="!chain.can_close || !closeSelection.length">
            提交 {{ chain.accident_code }} 结案
          </button>
        </form>
        <p v-if="chain && !chain.closed && !chain.selected_evidence.length" class="page-desc">
          目前没有可消费的原日志证据，请先完成取证返回。
        </p>
      </template>
    </section>

    <div v-if="pendingAction" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitAction">
        <h3>{{ pendingAction.action }} · {{ meta.entity }} {{ pendingAction.row.id }}</h3>
        <p class="page-desc">{{ actionHint(pendingAction.action) }}</p>
        <label v-for="field in pendingAction.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="pendingAction.values[field]" :data-testid="`action-${field}`" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="pendingAction = null">取消</button>
          <button class="btn primary" data-testid="submit-action" type="submit" :disabled="runningAction">
            {{ runningAction ? '提交中…' : '确认执行' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  loadEvidenceChain,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EvidenceChain } from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const chainRow = ref<EntryRow | null>(null)
const chain = ref<EvidenceChain | null>(null)
const closeSelection = ref<number[]>([])
const runningAction = ref(false)

type PendingAction = {
  action: string
  row: EntryRow
  fields: string[]
  values: Record<string, string>
}

const pendingAction = ref<PendingAction | null>(null)

// 需要业务参数的动作先弹出小表单；无参数动作直接执行。
const ACTION_FIELDS: Record<string, string[]> = {
  '开通取证授权': ['日志编号', '授权人', '备注说明'],
  '撤回取证授权': ['日志编号', '撤回原因'],
  '提交取证申请': ['日志编号', '申请人', '申请说明'],
  '撤回授权': ['撤回原因'],
  '返回证据': ['证据内容', '经办人'],
  '中止申请': ['备注说明'],
  '修正记录': ['更正原因', '记录时刻', '船位经纬度', '事件描述'],
}

const ACTION_HINTS: Record<string, string> = {
  '开通取证授权': '按事故为指定日志开通受控共享，日志编号填 V40。',
  '撤回取证授权': '撤回后尚未返回的取证申请立即中止，原授权覆盖的版本不能再提交新申请；不填授权单号时按日志查找有效授权。',
  '提交取证申请': '调查员凭本事故的有效授权锁定日志版本；I10 不能使用 I9 的授权单。',
  '撤回授权': '撤回授权单会同步中止其下所有尚未返回的取证申请。',
  '返回证据': '只有已返回的证据才能被结案消费；授权撤回后不能补交。',
  '修正记录': '更正会生成新版本，原版本进入历史；至少填写一个被更正的内容字段。已有授权只覆盖原版本。',
}

function isRequired(field: string) {
  return (meta.requiredFields ?? meta.fields.slice(0, 3)).includes(field)
}

function actionHint(action: string) {
  return ACTION_HINTS[action] ?? '确认执行该动作。'
}

// 少数模块的统计口径不是「第二个状态 / 最后一个状态」，单独给出要统计的状态。
const STAT_STATUSES: Record<string, [string | null, string | null]> = {
  evidence_grant: ['授权中', '已撤回'],
  evidence_request: ['取证中', '已返回'],
}

const stats = computed(() => {
  const [middle, last] = STAT_STATUSES[meta.key] ?? [
    meta.statuses[1],
    meta.statuses[meta.statuses.length - 1],
  ]
  return [
    { label: meta.metrics[0], value: total.value },
    { label: meta.metrics[1], value: middle ? rows.value.filter((row) => row.status === middle).length : 0 },
    { label: meta.metrics[2], value: last ? rows.value.filter((row) => row.status === last).length : 0 },
  ]
})
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  const fields = ACTION_FIELDS[action] ?? []
  if (fields.length) {
    pendingAction.value = {
      action,
      row,
      fields,
      values: Object.fromEntries(fields.map((field) => [field, ''])),
    }
    return
  }
  await executeAction(action, row, {})
}

async function submitAction() {
  if (!pendingAction.value) return
  const { action, row, values } = pendingAction.value
  await executeAction(action, row, values)
}

async function executeAction(action: string, row: EntryRow, values: Record<string, string>) {
  errorMessage.value = ''
  runningAction.value = true
  try {
    const cleaned = Object.fromEntries(
      Object.entries(values).filter(([, value]) => String(value ?? '').trim() !== ''),
    )
    const result = await applyAction(meta.key, Number(row.id), action, cleaned)
    if (!result.ok) throw new Error(result.message)
    pendingAction.value = null
    await reload()
    if (meta.key === 'accident_log' && chainRow.value) {
      await openEvidence(chainRow.value)
    }
    if (['evidence_grant', 'evidence_request', 'accident_log', 'voyage_log'].includes(meta.key)) {
      await reloadEvidencePanel()
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    runningAction.value = false
  }
}

async function openEvidence(row: EntryRow) {
  chainRow.value = row
  errorMessage.value = ''
  try {
    chain.value = await loadEvidenceChain(Number(row.id))
    closeSelection.value = chain.value.selected_evidence.map((item) => item.request_id)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '证据链读取失败'
  }
}

async function reloadEvidencePanel() {
  if (chainRow.value) {
    try {
      chain.value = await loadEvidenceChain(Number(chainRow.value.id))
      const allowed = new Set(chain.value.selected_evidence.map((item) => item.request_id))
      closeSelection.value = closeSelection.value.filter((id) => allowed.has(id))
    } catch {
      // 证据链刷新失败不覆盖列表主流程的错误提示
    }
  }
}

async function submitClosure() {
  if (!chainRow.value) return
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(chainRow.value.id), '提交结案', {
      证据申请: closeSelection.value,
    })
    if (!result.ok) throw new Error(result.message)
    await reload()
    await openEvidence(chainRow.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '结案失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
