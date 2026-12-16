<script setup>
import { ref, watch, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useTaskStore } from '@/stores/task'
import api from '@/api'
import { getWorkspaces } from '@/api/workspace'
import { getExecutions, cancelExecution, getScripts, batchDeleteExecutions } from '@/api/custom_script'

const route = useRoute()
const router = useRouter()
const store = useTaskStore()

const VALID_VIEWS = ['fio_tasks', 'script_executions']
const viewMode = ref(VALID_VIEWS.includes(route.query.view) ? route.query.view : 'fio_tasks')

function switchView(mode) {
  viewMode.value = mode
  router.replace({ query: { ...route.query, view: mode } })
}

// ===== FIO 任务状态 =====
const loading = ref(false)
const search = ref('')
const statusFilter = ref('')
const workspaceFilter = ref('')
const workspaces = ref([])
const page = ref(1)
const perPage = ref(20)
const total = ref(0)
const tasks = ref([])
const selectedIds = ref([])
const dashboardStats = ref({ nodes: 0, scenarios: 0, tasks: 0 })
let pollTimer = null

// ===== 脚本运行记录状态 =====
const scriptExecutions = ref([])
const scriptTotal = ref(0)
const scriptPage = ref(1)
const scriptPerPage = ref(20)
const scriptLoading = ref(false)
const scriptSearch = ref('')
const scriptStatusFilter = ref('')
let scriptPollTimer = null

// ===== 脚本视图统计 =====
const scriptStats = ref({ scriptCount: 0, runningCount: 0, completedRecent: 0 })

// ===== FIO 任务方法 =====
async function loadDashboardStats() {
  try {
    const res = await api.get('/api/dashboard/stats')
    if (res.success) dashboardStats.value = res.stats
  } catch { /* silent */ }
}

const statusOptions = [
  { value: '', label: '全部' }, { value: 'pending', label: '待执行' },
  { value: 'running', label: '运行中' }, { value: 'scheduled', label: '定时等待' },
  { value: 'completed', label: '已完成' },
  { value: 'failed', label: '失败' }, { value: 'partial_failed', label: '部分失败' },
  { value: 'cancelled', label: '已取消' }, { value: 'timeout', label: '超时' },
  { value: 'force_stopped', label: '强制停止' },
]

const scriptStatusOptions = [
  { value: '', label: '全部' }, { value: 'pending', label: '待执行' },
  { value: 'running', label: '执行中' }, { value: 'completed', label: '已完成' },
  { value: 'failed', label: '失败' }, { value: 'timeout', label: '超时' },
  { value: 'partial_failed', label: '部分失败' }, { value: 'cancelled', label: '已取消' },
  { value: 'collect_failed', label: '采集失败' },
]

function statusType(s) {
  const m = { completed: 'success', running: '', pending: 'info', failed: 'danger', partial_failed: 'warning', cancelled: 'info', timeout: 'danger', collect_failed: 'warning', force_stopped: 'danger', scheduled: 'warning' }
  return m[s] || 'info'
}

function statusLabel(s) {
  const m = { completed: '已完成', running: '执行中', pending: '待执行', failed: '失败', partial_failed: '部分失败', cancelled: '已取消', timeout: '超时', collect_failed: '采集失败', force_stopped: '强制停止', scheduled: '定时等待' }
  return m[s] || s
}

async function loadTasks() {
  loading.value = true
  try {
    const params = { page: page.value, per_page: perPage.value, search: search.value, status: statusFilter.value }
    if (workspaceFilter.value) params.workspace_id = workspaceFilter.value
    const res = await api.get('/api/tasks', { params })
    if (res.success !== false) {
      tasks.value = res.tasks || []
      total.value = res.total || 0
    }
  } finally { loading.value = false }
}

function handleSearch() { page.value = 1; loadTasks() }
function handlePageChange(p) { page.value = p; loadTasks() }

function goDetail(row) { router.push(`/tasks/${row.id}`) }

async function handleNewTask() {
  try {
    const name = new Date().toISOString().slice(0, 10).replace(/-/g, '') + '_' + new Date().toTimeString().slice(0, 8).replace(/:/g, '')
    const res = await api.post('/api/tasks/create', { mode: 'simple', task_name: name, scenario_id: 0, node_devices: {}, auto_start: false })
    if (res && res.success) { router.push(`/tasks/${res.task_id}`) }
    else { ElMessage.error(res?.message || '创建失败') }
  } catch (e) { ElMessage.error(e.message) }
}

async function handleCancel(task) {
  await ElMessageBox.confirm(`确定取消任务 ${task.name}?`, '确认', { type: 'warning' })
  try {
    const res = await store.cancelTask(task.id)
    if (res.success !== false) { ElMessage.success('已取消'); await loadTasks() }
    else ElMessage.error(res.message || '取消失败')
  } catch (e) { ElMessage.error(e.message) }
}

async function handleDelete(task) {
  try {
    const res = await store.deleteTask(task.id)
    if (res.success === false) { ElMessage.error(res.message || '删除失败'); return }
    ElMessage.success('删除成功')
    await loadTasks()
  } catch (e) { ElMessage.error(e.message) }
}

async function handleBatchDelete() {
  if (!selectedIds.value.length) return
  await ElMessageBox.confirm(`确定删除 ${selectedIds.value.length} 个任务？`, '确认', { type: 'warning' })
  try {
    const res = await store.batchDeleteTasks(selectedIds.value)
    if (res.success === false) { ElMessage.error(res.message || '删除失败'); return }
    ElMessage.success('删除成功')
    selectedIds.value = []
    await loadTasks()
  } catch (e) { ElMessage.error(e.message) }
}

function handleSelectionChange(rows) { selectedIds.value = rows.map(r => r.id) }

function startPolling() {
  if (pollTimer) return
  pollTimer = setInterval(async () => {
    const active = tasks.value.filter(t => ['pending', 'running', 'checking', 'cancelling', 'pausing', 'force_stopping'].includes(t.status))
    if (!active.length) { clearInterval(pollTimer); pollTimer = null; return }
    for (const task of active) {
      try {
        const data = await store.pollTaskStatus(task.id)
        if (data.success !== false) {
          const idx = tasks.value.findIndex(t => t.id === task.id)
          if (idx >= 0) {
            Object.assign(tasks.value[idx], {
              status: data.status, progress: data.progress,
              started_at: data.started_at, finished_at: data.finished_at,
              total_iops: data.total_iops, error_msg: data.error_msg,
            })
          }
        }
      } catch { /* ignore */ }
    }
  }, 10000)
}

// ===== 脚本运行记录方法 =====
async function loadScriptExecutions() {
  scriptLoading.value = true
  try {
    const params = { page: scriptPage.value, per_page: scriptPerPage.value }
    if (scriptStatusFilter.value) params.status = scriptStatusFilter.value
    const res = await getExecutions(params)
    if (res.success !== false) {
      scriptExecutions.value = res.data?.executions || res.executions || []
      scriptTotal.value = res.data?.total || res.total || 0
    }
  } finally { scriptLoading.value = false }
}

async function loadScriptStats() {
  try {
    const scriptsRes = await getScripts({ page: 1, per_page: 1 })
    scriptStats.value.scriptCount = scriptsRes.data?.total || scriptsRes.total || 0

    const [runningRes, pendingRes] = await Promise.all([
      getExecutions({ status: 'running', page: 1, per_page: 1 }),
      getExecutions({ status: 'pending', page: 1, per_page: 1 }),
    ])
    const rTotal = runningRes.data?.total || runningRes.total || 0
    const pTotal = pendingRes.data?.total || pendingRes.total || 0
    scriptStats.value.runningCount = rTotal + pTotal

    const sevenDaysAgo = new Date(Date.now() - 7 * 86400000).toISOString().slice(0, 10)
    const completedRes = await getExecutions({ status: 'completed', from_date: sevenDaysAgo, page: 1, per_page: 1 })
    scriptStats.value.completedRecent = completedRes.data?.total || completedRes.total || 0
  } catch { /* silent */ }
}

function formatSeconds(s) {
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m ${s % 60}s`
}

function formatDuration(row) {
  if (!row.started_at) return '-'
  if (row.status === 'running' || row.status === 'pending') {
    const elapsed = Math.floor((Date.now() - new Date(row.started_at).getTime()) / 1000)
    return formatSeconds(elapsed) + ' (运行中)'
  }
  if (!row.finished_at) return '-'
  const ms = new Date(row.finished_at).getTime() - new Date(row.started_at).getTime()
  return formatSeconds(Math.max(0, Math.floor(ms / 1000)))
}

function startScriptPolling() {
  if (scriptPollTimer) return
  scriptPollTimer = setInterval(async () => {
    const active = scriptExecutions.value.filter(e => ['pending', 'running'].includes(e.status))
    if (!active.length) { clearInterval(scriptPollTimer); scriptPollTimer = null; return }
    await loadScriptExecutions()
  }, 10000)
}

async function handleScriptCancel(exec) {
  await ElMessageBox.confirm(`确定取消执行 ${exec.name}?`, '确认', { type: 'warning' })
  try {
    const res = await cancelExecution(exec.id)
    if (res.success !== false) { ElMessage.success('已取消'); await loadScriptExecutions() }
    else ElMessage.error(res.error || '取消失败')
  } catch (e) { ElMessage.error(e.message || '取消失败') }
}

function handleScriptSearch() { scriptPage.value = 1; loadScriptExecutions() }
function handleScriptPageChange(p) { scriptPage.value = p; loadScriptExecutions() }
function goExecDetail(row) { router.push(`/script-executions/${row.id}`) }

const scriptSelectedIds = ref([])
function handleScriptSelectionChange(rows) { scriptSelectedIds.value = rows.map(r => r.id) }

async function handleScriptBatchDelete() {
  if (!scriptSelectedIds.value.length) return
  await ElMessageBox.confirm(`确定删除选中的 ${scriptSelectedIds.value.length} 条执行记录？`, '确认删除', { type: 'warning' })
  try {
    const res = await batchDeleteExecutions(scriptSelectedIds.value)
    if (res.success !== false) {
      const d = res.data || res
      ElMessage.success(`已删除 ${d.deleted} 个${d.skipped ? '，跳过 ' + d.skipped + ' 个' : ''}`)
      scriptSelectedIds.value = []
      loadScriptExecutions()
    } else {
      ElMessage.error(res.error || '批量删除失败')
    }
  } catch (e) { ElMessage.error(e.message || '批量删除失败') }
}

function filterByStatus(status) {
  scriptStatusFilter.value = status
  handleScriptSearch()
}

// ===== 视图切换联动 =====
watch(viewMode, (mode) => {
  if (mode === 'script_executions') {
    if (scriptExecutions.value.length === 0 && scriptTotal.value === 0) {
      loadScriptExecutions()
    }
    loadScriptStats()
    startScriptPolling()
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
  } else {
    if (scriptPollTimer) { clearInterval(scriptPollTimer); scriptPollTimer = null }
    startPolling()
  }
})

// ===== 生命周期 =====
onMounted(async () => {
  if (viewMode.value === 'fio_tasks') {
    await loadTasks()
    loadDashboardStats()
    startPolling()
  } else {
    await loadScriptExecutions()
    loadScriptStats()
    startScriptPolling()
  }
  try {
    const res = await getWorkspaces()
    workspaces.value = res.workspaces || []
  } catch { /* silent */ }
})

onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer)
  if (scriptPollTimer) clearInterval(scriptPollTimer)
})
</script>

<template>
  <div>
    <!-- 统计卡片 -->
    <div style="display:flex;gap:16px;margin-bottom:16px">
      <!-- FIO 任务视图统计 -->
      <template v-if="viewMode === 'fio_tasks'">
        <el-card shadow="hover" style="flex:1;border-radius:8px;cursor:pointer" @click="router.push('/nodes')">
          <div style="text-align:center">
            <div style="font-size:28px;font-weight:700;color:#409eff">{{ dashboardStats.nodes }}</div>
            <div style="font-size:13px;color:#888;margin-top:4px">节点数</div>
          </div>
        </el-card>
        <el-card shadow="hover" style="flex:1;border-radius:8px;cursor:pointer" @click="router.push('/scenarios')">
          <div style="text-align:center">
            <div style="font-size:28px;font-weight:700;color:#67c23a">{{ dashboardStats.scenarios }}</div>
            <div style="font-size:13px;color:#888;margin-top:4px">场景数</div>
          </div>
        </el-card>
        <el-card shadow="hover" style="flex:1;border-radius:8px">
          <div style="text-align:center">
            <div style="font-size:28px;font-weight:700;color:#e6a23c">{{ dashboardStats.tasks }}</div>
            <div style="font-size:13px;color:#888;margin-top:4px">任务数</div>
          </div>
        </el-card>
      </template>
      <!-- 脚本运行记录视图统计 -->
      <template v-else>
        <el-card shadow="hover" style="flex:1;border-radius:8px;cursor:pointer" @click="router.push('/custom-scripts')">
          <div style="text-align:center">
            <div style="font-size:28px;font-weight:700;color:#409eff">{{ scriptStats.scriptCount }}</div>
            <div style="font-size:13px;color:#888;margin-top:4px">脚本总数</div>
          </div>
        </el-card>
        <el-card shadow="hover" style="flex:1;border-radius:8px;cursor:pointer" @click="filterByStatus('running')">
          <div style="text-align:center">
            <div style="font-size:28px;font-weight:700;color:#e6a23c">{{ scriptStats.runningCount }}</div>
            <div style="font-size:13px;color:#888;margin-top:4px">运行中</div>
          </div>
        </el-card>
        <el-card shadow="hover" style="flex:1;border-radius:8px;cursor:pointer" @click="filterByStatus('completed')">
          <div style="text-align:center">
            <div style="font-size:28px;font-weight:700;color:#67c23a">{{ scriptStats.completedRecent }}</div>
            <div style="font-size:13px;color:#888;margin-top:4px">近7天完成</div>
          </div>
        </el-card>
      </template>
    </div>

    <!-- 视图切换 Segmented Control -->
    <div class="view-toggle">
      <div
        class="toggle-item"
        :class="{ active: viewMode === 'fio_tasks' }"
        @click="switchView('fio_tasks')"
      >
        <el-icon><DataLine /></el-icon>
        <span>FIO 任务</span>
      </div>
      <div
        class="toggle-item"
        :class="{ active: viewMode === 'script_executions' }"
        @click="switchView('script_executions')"
      >
        <el-icon><VideoPlay /></el-icon>
        <span>脚本运行记录</span>
      </div>
    </div>

    <!-- FIO 任务视图 -->
    <template v-if="viewMode === 'fio_tasks'">
      <div class="flex-between mb-16">
        <div style="display:flex;gap:10px;align-items:center">
          <el-input v-model="search" placeholder="搜索任务名称/场景" clearable style="width:240px" @keyup.enter="handleSearch" @clear="handleSearch">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-select v-model="statusFilter" @change="handleSearch" style="width:120px" clearable placeholder="状态">
            <el-option v-for="opt in statusOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
          <el-select v-model="workspaceFilter" @change="handleSearch" style="width:140px" clearable placeholder="任务空间">
            <el-option v-for="ws in workspaces" :key="ws.id" :label="ws.name" :value="ws.id" />
          </el-select>
          <el-button type="danger" plain :disabled="!selectedIds.length" @click="handleBatchDelete">删除选中 ({{ selectedIds.length }})</el-button>
        </div>
        <div>
          <el-button type="primary" @click="handleNewTask"><el-icon><Plus /></el-icon> 新建任务</el-button>
          <el-button @click="loadTasks" :loading="loading" style="margin-left:8px"><el-icon><Refresh /></el-icon></el-button>
        </div>
      </div>

      <el-table :data="tasks" stripe v-loading="loading" @selection-change="handleSelectionChange" size="small" style="width:100%" @row-click="goDetail" highlight-current-row>
        <el-table-column type="selection" width="40" />
        <el-table-column prop="id" label="ID" width="70" align="center" />
        <el-table-column prop="name" label="任务名称" min-width="180" show-overflow-tooltip />
        <el-table-column label="空间" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.workspace_name" size="small" type="info" style="cursor:pointer" @click.stop="router.push(`/workspaces/${row.workspace_id}`)">{{ row.workspace_name }}</el-tag>
            <span v-else style="color:#c0c4cc">-</span>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" label="创建时间" width="170" />
        <el-table-column prop="started_at" label="开始时间" width="170">
          <template #default="{ row }">{{ row.started_at || '-' }}</template>
        </el-table-column>
        <el-table-column prop="finished_at" label="结束时间" width="170">
          <template #default="{ row }">{{ row.finished_at || '-' }}</template>
        </el-table-column>
        <el-table-column label="进度" width="180">
          <template #default="{ row }">
            <el-progress :percentage="row.progress || 0" :status="row.status === 'completed' ? 'success' : row.status === 'failed' ? 'exception' : row.status === 'cancelled' ? 'exception' : ''" :stroke-width="14" :text-inside="true" />
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }"><el-tag :type="statusType(row.status)" size="small">{{ row.status }}</el-tag></template>
        </el-table-column>
        <el-table-column label="操作" width="140" fixed="right">
          <template #default="{ row }">
            <el-button size="small" text type="primary" @click.stop="goDetail(row)">详情</el-button>
            <el-button v-if="['running','pending'].includes(row.status)" size="small" text type="warning" @click.stop="handleCancel(row)">取消</el-button>
            <el-popconfirm v-if="!['running','pending'].includes(row.status)" title="确定删除?" @confirm="handleDelete(row)">
              <template #reference><el-button size="small" text type="danger" @click.stop>删除</el-button></template>
            </el-popconfirm>
          </template>
        </el-table-column>
      </el-table>

      <div style="margin-top:16px;display:flex;justify-content:flex-end">
        <el-pagination v-model:current-page="page" :page-size="perPage" :total="total" layout="total, prev, pager, next" @current-change="handlePageChange" />
      </div>
    </template>

    <!-- 脚本运行记录视图 -->
    <template v-if="viewMode === 'script_executions'">
      <div class="flex-between mb-16">
        <div style="display:flex;gap:10px;align-items:center">
          <el-input v-model="scriptSearch" placeholder="搜索执行名称/脚本名称" clearable style="width:240px" @keyup.enter="handleScriptSearch" @clear="handleScriptSearch">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-select v-model="scriptStatusFilter" @change="handleScriptSearch" style="width:130px" clearable placeholder="状态">
            <el-option v-for="opt in scriptStatusOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
        </div>
        <div>
          <el-button type="primary" @click="router.push('/custom-scripts')"><el-icon><Plus /></el-icon> 新建脚本</el-button>
          <el-button type="danger" plain :disabled="!scriptSelectedIds.length" @click="handleScriptBatchDelete" style="margin-left:8px">删除选中 ({{ scriptSelectedIds.length }})</el-button>
          <el-button @click="loadScriptExecutions" :loading="scriptLoading" style="margin-left:8px"><el-icon><Refresh /></el-icon></el-button>
        </div>
      </div>

      <el-table v-if="scriptExecutions.length || scriptLoading" :data="scriptExecutions" stripe v-loading="scriptLoading" size="small" style="width:100%" @row-click="goExecDetail" @selection-change="handleScriptSelectionChange" highlight-current-row>
        <el-table-column type="selection" width="40" />
        <el-table-column label="执行名称" min-width="160">
          <template #default="{ row }">
            <el-link type="primary" @click.stop="goExecDetail(row)">{{ row.name }}</el-link>
          </template>
        </el-table-column>
        <el-table-column label="脚本" min-width="140">
          <template #default="{ row }">
            <el-link type="primary" @click.stop="router.push(`/custom-scripts/${row.script_id}`)">{{ row.script_name || '#' + row.script_id }}<span style="color:#909399;font-size:12px">(v{{ row.script_version }})</span></el-link>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }"><el-tag :type="statusType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag></template>
        </el-table-column>
        <el-table-column label="节点数" width="90" align="center">
          <template #default="{ row }">{{ row.node_count || 0 }}个节点</template>
        </el-table-column>
        <el-table-column label="超时" width="70" align="center">
          <template #default="{ row }">{{ row.timeout }}s</template>
        </el-table-column>
        <el-table-column label="开始时间" width="160">
          <template #default="{ row }">{{ row.started_at || '-' }}</template>
        </el-table-column>
        <el-table-column label="结束时间" width="160">
          <template #default="{ row }">{{ row.finished_at || '-' }}</template>
        </el-table-column>
        <el-table-column label="耗时" width="120">
          <template #default="{ row }">{{ formatDuration(row) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="120" fixed="right">
          <template #default="{ row }">
            <el-button size="small" text type="primary" @click.stop="goExecDetail(row)">详情</el-button>
            <el-button v-if="['running','pending'].includes(row.status)" size="small" text type="warning" @click.stop="handleScriptCancel(row)">取消</el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-empty v-else description="暂无脚本运行记录">
        <el-button type="primary" @click="router.push('/custom-scripts')">前往自定义脚本</el-button>
      </el-empty>

      <div v-if="scriptExecutions.length" style="margin-top:16px;display:flex;justify-content:flex-end">
        <el-pagination v-model:current-page="scriptPage" :page-size="scriptPerPage" :total="scriptTotal" layout="total, prev, pager, next" @current-change="handleScriptPageChange" />
      </div>
    </template>
  </div>
</template>

<style scoped>
.view-toggle {
  display: inline-flex;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid #dcdfe6;
  margin-bottom: 16px;
}
.toggle-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 28px;
  cursor: pointer;
  font-size: 14px;
  font-weight: 500;
  color: #606266;
  background: #f5f7fa;
  transition: all 0.25s ease;
  user-select: none;
}
.toggle-item:hover:not(.active) {
  background: #ecf5ff;
  color: #409eff;
}
.toggle-item.active {
  background: #409eff;
  color: #fff;
}
</style>
