<template>
  <section class="page" data-testid="hoisting-workbench">
    <header class="page-head">
      <div>
        <h2>交场签结核销与桁架吊装受理</h2>
        <p class="page-desc">
          先核销基础验收并把图纸签结绑定到交场唯一签结位置，再为同一桁架办理吊装；
          吊装只受理自身含实测合格吊挂点负荷凭据的签结，两份签结均可按编号回查。
        </p>
      </div>
    </header>

    <!-- 第一步：交场核销并绑定签结 -->
    <section class="info-card">
      <h4>① 交场核销（基础验收门禁 + 唯一签结位置）</h4>
      <form class="filter-bar" @submit.prevent="loadHandoverStatus">
        <label class="filter-item">
          <span>交场单ID</span>
          <input v-model="handoverId" data-testid="handover-id" inputmode="numeric" />
        </label>
        <button class="btn" data-testid="query-handover" type="submit">查看签结位置</button>
      </form>

      <div v-if="handoverStatus" data-testid="handover-status">
        <p>
          签结位置：<strong>{{ handoverStatus.slot }}</strong>
          ｜ 当前绑定：
          <strong :class="handoverStatus.bound_signoff_no ? '' : 'muted'">
            {{ handoverStatus.bound_signoff_no || '（空位）' }}
          </strong>
          <span v-if="handoverStatus.bound_signoff_no"
                :class="handoverStatus.load_qualified ? 'tag ok' : 'tag warn'">
            {{ handoverStatus.load_qualified ? '负荷凭据合格' : '缺负荷凭据' }}
          </span>
        </p>
      </div>

      <form class="filter-bar" @submit.prevent="confirmSignoff(false)">
        <label class="filter-item">
          <span>签结编号</span>
          <input v-model="signoffNo" data-testid="bind-signoff-no" placeholder="如 DRAW-SIGN-0002" />
        </label>
        <button class="btn primary" data-testid="bind-signoff" type="submit">核销交场并绑定签结</button>
        <button class="btn" data-testid="bind-signoff-supersede" type="button" @click="confirmSignoff(true)">
          位置冲突时显式接替
        </button>
      </form>
    </section>

    <!-- 第二步：签结按编号回查 -->
    <section class="info-card">
      <h4>② 图纸签结按编号回查</h4>
      <form class="filter-bar" @submit.prevent="lookupSignoff">
        <label class="filter-item">
          <span>签结编号</span>
          <input v-model="lookupSignoffNo" data-testid="lookup-signoff-no" placeholder="如 DRAW-SIGN-0001" />
        </label>
        <button class="btn" data-testid="lookup-signoff" type="submit">回查签结</button>
      </form>
      <table v-if="signoffDetail" class="data-table compact" data-testid="signoff-detail">
        <tbody>
          <tr><th>签结编号</th><td>{{ signoffDetail['签结编号'] }}</td></tr>
          <tr><th>图纸类型</th><td>{{ signoffDetail['图纸类型'] }}</td></tr>
          <tr><th>关联展位</th><td>{{ signoffDetail['关联展位'] }}</td></tr>
          <tr><th>基础检查</th><td>{{ signoffDetail['基础检查'] }}</td></tr>
          <tr><th>吊挂点负荷凭据</th><td>{{ signoffDetail['吊挂点负荷凭据'] }}</td></tr>
          <tr>
            <th>负荷凭据状态</th>
            <td>
              {{ signoffDetail['负荷凭据状态'] }}
              <span :class="signoffLoadQualified ? 'tag ok' : 'tag warn'">
                {{ signoffLoadQualified ? '可受理吊装' : '不可受理吊装' }}
              </span>
            </td>
          </tr>
        </tbody>
      </table>
    </section>

    <!-- 第三步：吊装受理评估与办理 -->
    <section class="info-card">
      <h4>③ 桁架吊装受理（签结负荷凭据门禁）</h4>
      <form class="filter-bar" @submit.prevent="evaluate">
        <label class="filter-item">
          <span>吊装节点ID</span>
          <input v-model="hoistNodeId" data-testid="hoist-node-id" inputmode="numeric" />
        </label>
        <button class="btn" data-testid="evaluate-hoist" type="submit">评估能否受理</button>
        <button class="btn primary" data-testid="do-hoist" type="button" @click="handleHoist">办理吊装</button>
      </form>

      <div v-if="evaluation" data-testid="hoist-evaluation">
        <p :class="evaluation.ok ? 'success-text' : 'error-text'">
          {{ evaluation.ok ? '✓ ' : '✗ ' }}{{ evaluation.reason }}
        </p>
        <table v-if="evaluation.candidates?.length" class="data-table compact">
          <thead>
            <tr>
              <th>交场单</th><th>签结编号</th><th>图纸类型</th>
              <th>基础检查</th><th>负荷凭据</th><th>是否受理</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="candidate in evaluation.candidates" :key="String(candidate.signoff_no)">
              <td>{{ candidate.handover_no }}</td>
              <td>{{ candidate.signoff_no }}</td>
              <td>{{ candidate.drawing_type }}</td>
              <td>{{ candidate.basic_check }}</td>
              <td>{{ candidate.load_status }}（{{ candidate.load_certificate }}）</td>
              <td>
                <span :class="candidate.qualified ? 'tag ok' : 'tag warn'">
                  {{ candidate.qualified ? '可受理' : '缺证驳回' }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="evaluation.ok" class="muted">
          受理签结：{{ evaluation.accepted_signoff_no }}
        </p>
      </div>
    </section>

    <p v-if="message" :class="messageError ? 'error-text' : 'success-text'" data-testid="hoist-message">
      {{ message }}
    </p>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import {
  fetchHandoverSignoffStatus,
  confirmHandoverWithSignoff,
  fetchSignoffByNo,
  fetchHoistingEvaluation,
  doHoisting,
  type HandoverSignoffStatus,
  type DrawingSignoff,
  type HoistingEvaluation,
} from '@/api/exhibition-client'

const handoverId = ref('3')
const signoffNo = ref('DRAW-SIGN-0002')
const handoverStatus = ref<HandoverSignoffStatus | null>(null)

const lookupSignoffNo = ref('DRAW-SIGN-0001')
const signoffDetail = ref<DrawingSignoff | null>(null)
const signoffLoadQualified = ref(false)

const hoistNodeId = ref('6')
const evaluation = ref<HoistingEvaluation | null>(null)

const message = ref('')
const messageError = ref(false)

function flash(text: string, isError = false): void {
  message.value = text
  messageError.value = isError
}

async function loadHandoverStatus(): Promise<void> {
  try {
    handoverStatus.value = await fetchHandoverSignoffStatus(Number(handoverId.value))
  } catch (error) {
    flash(error instanceof Error ? error.message : '签结位置查询失败', true)
  }
}

async function confirmSignoff(supersede: boolean): Promise<void> {
  message.value = ''
  const result = await confirmHandoverWithSignoff(
    Number(handoverId.value), signoffNo.value.trim(), supersede,
  )
  if (result.detail) {
    flash(result.detail, true)
  } else {
    flash(String(result.reason ?? '交场核销完成'), false)
    await loadHandoverStatus()
  }
}

async function lookupSignoff(): Promise<void> {
  message.value = ''
  const result = await fetchSignoffByNo(lookupSignoffNo.value.trim())
  if ('detail' in result) {
    signoffDetail.value = null
    flash(result.detail, true)
    return
  }
  signoffDetail.value = result.signoff
  signoffLoadQualified.value = result.load_qualified
}

async function evaluate(): Promise<void> {
  message.value = ''
  try {
    evaluation.value = await fetchHoistingEvaluation(Number(hoistNodeId.value))
  } catch (error) {
    flash(error instanceof Error ? error.message : '吊装评估失败', true)
  }
}

async function handleHoist(): Promise<void> {
  message.value = ''
  const result = await doHoisting(Number(hoistNodeId.value))
  if (result.detail) {
    flash(result.detail, true)
  } else {
    flash(String(result.reason ?? '吊装已办理'), false)
  }
  await evaluate()
}

loadHandoverStatus()
</script>

<style scoped>
.info-card { background: #f8f9fa; border-radius: 8px; padding: 16px; margin-bottom: 16px; }
.info-card h4 { margin: 0 0 12px; color: #333; }
.muted { color: #999; }
.data-table.compact { font-size: 13px; margin-top: 8px; }
.tag { padding: 2px 8px; border-radius: 4px; font-size: 12px; margin-left: 6px; }
.tag.warn { background: #fff7e6; color: #fa8c16; }
.tag.ok { background: #f6ffed; color: #52c41a; }
.success-text { color: #52c41a; }
.error-text { color: #f5222d; }
</style>
