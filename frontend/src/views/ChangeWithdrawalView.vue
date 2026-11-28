<template>
  <section class="page" data-testid="change-withdrawal">
    <header class="page-head">
      <div>
        <h2>变更影响筛选与撤回办理</h2>
        <p class="page-desc">
          按变更单筛选受影响的搭建进度与验收明细，只撤回该变更曾经触及且仍待重办的记录；
          撤回生成带唯一撤回号的办理回执，旧撤回号只对应一次办理。
        </p>
      </div>
    </header>

    <form class="filter-bar" @submit.prevent="loadImpact">
      <label class="filter-item">
        <span>变更单ID</span>
        <input v-model="changeId" data-testid="change-id" inputmode="numeric" />
      </label>
      <label class="filter-item">
        <span>受影响展位</span>
        <input v-model="boothNo" data-testid="impact-booth" placeholder="如 BOOT-A01" />
      </label>
      <label class="filter-item">
        <span>明细类型</span>
        <select v-model="moduleFilter" data-testid="impact-module">
          <option value="">全部明细</option>
          <option value="construction">仅搭建进度</option>
          <option value="checklist">仅验收清单</option>
        </select>
      </label>
      <label class="filter-item">
        <span>关键词</span>
        <input v-model="keyword" data-testid="impact-keyword" placeholder="如 桁架/基础结构" />
      </label>
      <button class="btn primary" data-testid="query-impact" type="submit">查询受影响明细</button>
    </form>

    <p v-if="message" :class="messageError ? 'error-text' : 'success-text'" data-testid="withdraw-message">
      {{ message }}
    </p>

    <template v-if="impact">
      <section class="info-card">
        <h4>
          变更 {{ impact.change_no }} 的受影响明细（共 {{ impact.total }} 条）
          <span class="muted">影响展位：{{ impact.affected_booths.join('、') || '—' }}</span>
        </h4>

        <div class="action-row">
          <button
            class="btn primary"
            data-testid="submit-withdraw"
            type="button"
            :disabled="impact.total === 0 || withdrawing"
            @click="submitWithdraw"
          >
            {{ withdrawing ? '办理中…' : '按当前筛选提交撤回' }}
          </button>
          <span class="muted">只撤回下表中带「变更回退待重办」标记的记录，未被牵连的明细照常办理。</span>
        </div>

        <h5>搭建进度节点（{{ impact.nodes.length }}）</h5>
        <table class="data-table compact">
          <thead>
            <tr><th>ID</th><th>节点名称</th><th>展位</th><th>当前状态</th><th>撤回标记</th></tr>
          </thead>
          <tbody>
            <tr v-for="node in impact.nodes" :key="`n-${node.id}`" :data-status="String(node.status)">
              <td>{{ node.id }}</td>
              <td>{{ node['节点名称'] }}</td>
              <td>{{ boothOf(node['备注说明']) }}</td>
              <td>{{ node.status }}</td>
              <td>
                <span :class="node['撤回状态'] ? 'tag warn' : 'tag ok'">
                  {{ node['撤回状态'] || '已重新办理' }}
                </span>
              </td>
            </tr>
            <tr v-if="!impact.nodes.length"><td colspan="5" class="empty-state">无匹配进度节点</td></tr>
          </tbody>
        </table>

        <h5>验收清单项（{{ impact.checklists.length }}）</h5>
        <table class="data-table compact">
          <thead>
            <tr><th>ID</th><th>验收条目</th><th>负责班组</th><th>当前状态</th><th>撤回标记</th></tr>
          </thead>
          <tbody>
            <tr v-for="item in impact.checklists" :key="`c-${item.id}`" :data-status="String(item.status)">
              <td>{{ item.id }}</td>
              <td>{{ item['验收条目'] }}</td>
              <td>{{ item['负责班组'] }}</td>
              <td>{{ item.status }}</td>
              <td>
                <span :class="item['撤回状态'] ? 'tag warn' : 'tag ok'">
                  {{ item['撤回状态'] || '已重新办理' }}
                </span>
              </td>
            </tr>
            <tr v-if="!impact.checklists.length"><td colspan="5" class="empty-state">无匹配验收项</td></tr>
          </tbody>
        </table>
      </section>
    </template>

    <section class="info-card">
      <h4>撤回办理回执回查</h4>
      <form class="filter-bar" @submit.prevent="lookupReceipt">
        <label class="filter-item">
          <span>撤回号</span>
          <input v-model="receiptNo" data-testid="receipt-no" placeholder="如 WITH-0001" />
        </label>
        <button class="btn" data-testid="query-receipt" type="submit">按撤回号回查</button>
      </form>
      <form class="filter-bar" @submit.prevent="lookupByBooth">
        <label class="filter-item">
          <span>受影响展位</span>
          <input v-model="receiptBooth" data-testid="receipt-booth" placeholder="如 BOOT-A01" />
        </label>
        <button class="btn" data-testid="query-receipt-booth" type="submit">从受影响节点查回执</button>
      </form>

      <table v-if="receipts.length" class="data-table compact">
        <thead>
          <tr>
            <th>撤回号</th><th>变更编号</th><th>影响展位</th>
            <th>恢复节点</th><th>恢复验收项</th><th>办理说明</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="receipt in receipts" :key="receipt.id" data-testid="receipt-row">
            <td>{{ receipt['撤回号'] }}</td>
            <td>{{ receipt['变更登记编号'] }}</td>
            <td>{{ receipt['影响展位'] }}</td>
            <td>{{ receipt['恢复节点数'] }}</td>
            <td>{{ receipt['恢复验收项数'] }}</td>
            <td>{{ receipt['办理说明'] }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="empty-state">暂无回执数据</p>
    </section>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import {
  fetchChangeImpact,
  withdrawChange,
  fetchWithdrawalByNo,
  fetchWithdrawalsByBooth,
  type ChangeImpact,
  type WithdrawalReceipt,
  type ImpactFilters,
} from '@/api/exhibition-client'

const changeId = ref('2')
const boothNo = ref('BOOT-A01')
const moduleFilter = ref('')
const keyword = ref('')
const impact = ref<ChangeImpact | null>(null)
const receipts = ref<WithdrawalReceipt[]>([])
const receiptNo = ref('')
const receiptBooth = ref('BOOT-A01')
const message = ref('')
const messageError = ref(false)
const withdrawing = ref(false)

function filters(): ImpactFilters {
  return {
    module: moduleFilter.value || undefined,
    booth_no: boothNo.value || undefined,
    keyword: keyword.value || undefined,
  }
}

function boothOf(text: unknown): string {
  const match = String(text ?? '').match(/BOOT-[A-Z0-9]+/)
  return match ? match[0] : '—'
}

function flash(text: string, isError = false): void {
  message.value = text
  messageError.value = isError
}

async function loadImpact(): Promise<void> {
  message.value = ''
  try {
    impact.value = await fetchChangeImpact(Number(changeId.value), filters())
  } catch (error) {
    flash(error instanceof Error ? error.message : '受影响明细查询失败', true)
  }
}

async function submitWithdraw(): Promise<void> {
  withdrawing.value = true
  try {
    const result = await withdrawChange(Number(changeId.value), filters())
    if (!result.ok) {
      flash(result.reason, true)
    } else if (result.idempotent) {
      flash(result.reason, false)
    } else {
      flash(result.reason, false)
    }
    await loadImpact()
    if (result.receipt) receipts.value = [result.receipt, ...receipts.value]
  } finally {
    withdrawing.value = false
  }
}

async function lookupReceipt(): Promise<void> {
  message.value = ''
  if (!receiptNo.value) return
  const result = await fetchWithdrawalByNo(receiptNo.value.trim())
  if (result.ok && result.receipt) {
    receipts.value = [result.receipt]
    flash(`已回查撤回号 ${result.receipt['撤回号']}`)
  } else {
    receipts.value = []
    flash(result.reason ?? '撤回号不存在', true)
  }
}

async function lookupByBooth(): Promise<void> {
  message.value = ''
  if (!receiptBooth.value) return
  try {
    const result = await fetchWithdrawalsByBooth(receiptBooth.value.trim())
    receipts.value = result.receipts
    if (!result.count) flash(`展位 ${receiptBooth.value} 暂无撤回回执`, true)
  } catch (error) {
    flash(error instanceof Error ? error.message : '回执查询失败', true)
  }
}

loadImpact()
</script>

<style scoped>
.info-card { background: #f8f9fa; border-radius: 8px; padding: 16px; margin-bottom: 16px; }
.info-card h4 { margin: 0 0 12px; color: #333; display: flex; gap: 12px; align-items: baseline; flex-wrap: wrap; }
.info-card h5 { margin: 16px 0 8px; color: #555; }
.muted { color: #999; font-size: 12px; font-weight: 400; }
.action-row { display: flex; align-items: center; gap: 12px; margin-bottom: 8px; flex-wrap: wrap; }
.data-table.compact { font-size: 13px; }
.tag { padding: 2px 8px; border-radius: 4px; font-size: 12px; }
.tag.warn { background: #fff7e6; color: #fa8c16; }
.tag.ok { background: #f6ffed; color: #52c41a; }
.success-text { color: #52c41a; }
.error-text { color: #f5222d; }
</style>
