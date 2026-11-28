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
              v-if="meta.receipt"
              class="link"
              type="button"
              :data-testid="`receipt-${row.id}`"
              @click="openReceipt(row)"
            >
              查看回执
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
        <label v-for="field in createFields" :key="field" class="create-field">
          <span>{{ field }}<em v-if="isRequired(field)" class="required-mark">*</em></span>
          <input
            v-model="createValues[field]"
            :data-testid="`create-${field}`"
            :required="isRequired(field)"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="pendingAction" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitAction">
        <h3>{{ pendingAction.action }} · {{ pendingAction.row['报告编号'] || pendingAction.row['补勘单号'] || pendingAction.row.id }}</h3>
        <p class="hint-text">{{ actionHint }}</p>
        <label v-for="field in pendingAction.fields" :key="field" class="create-field">
          <span>{{ field || '（说明）' }}</span>
          <input
            v-model="actionValues[field]"
            :data-testid="`action-field-${field}`"
            :required="!isActionOptional(field)"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="pendingAction = null">取消</button>
          <button class="btn primary" data-testid="submit-action" type="submit" :disabled="acting">
            {{ acting ? '提交中…' : '确认提交' }}
          </button>
        </div>
      </form>
    </div>

    <section v-if="receipt" class="receipt-card" data-testid="receipt-panel">
      <header class="receipt-head">
        <h3>校核 / 补勘回执</h3>
        <button class="btn ghost" type="button" data-testid="close-receipt" @click="closeReceipt">关闭</button>
      </header>
      <dl class="receipt-grid">
        <template v-for="item in receiptRows" :key="item.label">
          <dt>{{ item.label }}</dt>
          <dd>{{ item.value }}</dd>
        </template>
      </dl>
      <div v-if="receipt['已签收岩样']?.length" class="receipt-list">
        <h4>本轮计入签收的岩样</h4>
        <ul>
          <li v-for="sample in receipt['已签收岩样']" :key="String(sample['岩样编号'])">
            {{ sample['岩样编号'] }}（{{ sample['取样钻孔'] }}，{{ formatDepth(sample['取样深度(m)']) }}，{{ sample['状态'] }}）
          </li>
        </ul>
      </div>
      <div v-if="receipt['未计入岩样']?.length" class="receipt-list receipt-warn">
        <h4>未计入签收的岩样</h4>
        <ul>
          <li v-for="sample in receipt['未计入岩样']" :key="String(sample['岩样编号'])">
            {{ sample['岩样编号'] }}（{{ sample['取样钻孔'] }}，{{ formatDepth(sample['取样深度(m)']) }}）：{{ sample['原因'] }}
          </li>
        </ul>
      </div>
      <div v-if="receipt['到件']?.length" class="receipt-list">
        <h4>到件流水</h4>
        <ul>
          <li v-for="arrival in receipt['到件']" :key="String(arrival['到件编号'])">
            {{ arrival['到件编号'] }}：计入 {{ arrival['计入区段(m)'] }}（{{ arrival['计入覆盖(m)'] }} 米）
          </li>
        </ul>
      </div>
      <div v-if="segments.length" class="receipt-list">
        <h4>同一报告的可分别校核分段</h4>
        <ul>
          <li v-for="segment in segments" :key="String(segment.id)">
            {{ segment['报告章节'] }}：{{ segment['校核区段(m)'] || '未填区段' }}
            · {{ segment['办件结果'] || '尚未校核' }}
            <span v-if="segment['欠缺区段(m)']">· 欠缺 {{ segment['欠缺区段(m)'] }}</span>
            <span v-if="segment['缺证补勘单号']">· {{ segment['缺证补勘单号'] }}</span>
          </li>
        </ul>
      </div>
      <p v-if="receipt['说明']" class="receipt-note">{{ receipt['说明'] }}</p>
    </section>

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
  loadReceipt,
  loadSegments,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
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
const createFields = meta.createFields ?? meta.fields
const requiredFields = meta.requiredFields ?? meta.fields

type PendingAction = { action: string; row: EntryRow; fields: string[] }
const pendingAction = ref<PendingAction | null>(null)
const actionValues = ref<Record<string, string>>({})
const acting = ref(false)
const receipt = ref<Record<string, any> | null>(null)
const segments = ref<Record<string, any>[]>([])

const stats = computed(() => {
  const defaultStatuses: (string | null)[] = [
    null,
    meta.statuses[1] ?? null,
    meta.statuses[meta.statuses.length - 1] ?? null,
  ]
  const metricStatuses = meta.metricStatuses ?? defaultStatuses
  return meta.metrics.map((label, index) => {
    const status = metricStatuses[index]
    return {
      label,
      value: status ? rows.value.filter((row) => row.status === status).length : total.value,
    }
  })
})
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)
const actionHint = computed(() => {
  if (!pendingAction.value) return ''
  if (meta.key === 'survey_report' && pendingAction.value.action === '提交校核') {
    return '校核区段按本章实际范围填写，例如 19.0-22.0；系统只签收已有岩样真实覆盖的钻深，缺芯区间转入缺证补勘单。'
  }
  if (meta.key === 'supplement_order' && pendingAction.value.action === '提交到件') {
    return '到件必须同项目同钻孔；覆盖区段按本次实际钻深填写，例如 20.0-20.5，只计入本单欠缺范围。'
  }
  return '请补充本次办理需要的业务字段。'
})
const receiptRows = computed(() => {
  if (!receipt.value) return []
  const skipped = new Set(['已签收岩样', '未计入岩样', '到件', '说明'])
  return Object.entries(receipt.value)
    .filter(([key, value]) => !skipped.has(key) && (typeof value !== 'object' || value === null))
    .map(([key, value]) => ({ label: key, value: String(value ?? '—') }))
})

function isRequired(field: string) {
  return requiredFields.includes(field)
}

function isActionOptional(field: string) {
  return meta.actionOptionalFields?.includes(field) ?? field === '备注说明'
}

function formatDepth(value: unknown): string {
  return Array.isArray(value) ? value.join('、') : String(value ?? '—')
}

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
  createValues.value = Object.fromEntries(createFields.map((field) => [field, '']))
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
  errorMessage.value = ''
  receipt.value = null
  segments.value = []
  const fields = meta.actionFields?.[action] ?? []
  if (!fields.length) {
    await submitActionValues(action, row, {})
    return
  }
  actionValues.value = Object.fromEntries(fields.map((field) => [field, String(row[field] ?? '')]))
  pendingAction.value = { action, row, fields }
}

async function submitAction() {
  if (!pendingAction.value) return
  const { action, row } = pendingAction.value
  await submitActionValues(action, row, { ...actionValues.value })
}

async function submitActionValues(action: string, row: EntryRow, values: Record<string, string>) {
  acting.value = true
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action, values)
    if (!result.ok) throw new Error(result.message)
    pendingAction.value = null
    await reload()
    await showReceipt(Number(row.id))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    acting.value = false
  }
}

async function openReceipt(row: EntryRow) {
  await showReceipt(Number(row.id))
}

async function showReceipt(id: number) {
  if (!meta.receipt) return
  try {
    receipt.value = await loadReceipt(meta.key, id)
    segments.value = meta.key === 'survey_report' ? await loadSegments(meta.key, id) : []
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回执读取失败'
  }
}

function closeReceipt() {
  receipt.value = null
  segments.value = []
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

onMounted(async () => {
  await reload()
  if (meta.receipt) {
    const checked = rows.value.find((row) => Boolean(row['办件结果']))
    if (checked) await showReceipt(Number(checked.id))
  }
})
</script>

<style scoped>
.required-mark { color: #b42318; margin-left: 2px; }
.hint-text { color: var(--muted); font-size: 12px; margin: 0 0 12px; }
.receipt-card {
  margin-top: 16px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: #fff;
  padding: 14px 16px;
}
.receipt-head { display: flex; justify-content: space-between; align-items: center; }
.receipt-head h3 { margin: 0; font-size: 15px; }
.receipt-grid { display: grid; grid-template-columns: max-content 1fr; gap: 4px 16px; font-size: 13px; }
.receipt-grid dt { color: var(--muted); }
.receipt-grid dd { margin: 0; }
.receipt-list { margin-top: 10px; font-size: 13px; }
.receipt-list h4 { margin: 0 0 4px; font-size: 13px; }
.receipt-list ul { margin: 0; padding-left: 18px; }
.receipt-warn { color: #b42318; }
.receipt-note { margin-top: 10px; font-size: 12px; color: var(--muted); }
</style>
