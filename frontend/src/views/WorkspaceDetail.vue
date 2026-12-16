<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getWorkspace, updateWorkspace, deleteWorkspace } from '@/api/workspace'
import { getScripts, executeScript } from '@/api/custom_script'
import { getNodes } from '@/api/node'
import api from '@/api'

const route = useRoute()
const router = useRouter()
const workspaceId = computed(() => Number(route.params.id))
const workspace = ref({})
const loading = ref(false)
const activeTab = ref('tasks')
const editingName = ref(false)
const nameInput = ref('')

const tasks = ref([])
const tasksLoading = ref(false)
const taskPage = ref(1)
const taskPerPage = ref(20)
const taskTotal = ref(0)
const taskSearch = ref('')
const taskStatusFilter = ref('')

const scripts = ref([])
const scriptsLoading = ref(false)
const execVisible = ref(false)
const execForm = ref({ name: '', timeout: 300, executionMode: 'parallel', selectedNodeIds: [], scriptId: null, params: [] })
const nodesList = ref([])

let pollTimer = null

const statusOptions = [
  { value: '', label: '全部' }, { value: 'pending', label: '待执行' },
  { value: 'running', label: '运行中' }, { value: 'completed', label: '已完成' },
  { value: 'failed', label: '失败' }, { value: 'partial_failed', label: '部分失败' },
  { value: 'cancelled', label: '已取消' }, { value: 'timeout', label: '超时' },
  { value: 'force_stopped', label: '强制停止' },
]

function statusType(s) {
  return { completed: 'success', running: '', pending: 'info', failed: 'danger', partial_failed: 'warning', cancelled: 'info', timeout: 'danger', force_stopped: 'danger' }[s] || 'info'
}

async function loadWorkspace() {
  try {
    const res = await getWorkspace(workspaceId.value)
    if (res.success !== false) workspace.value = res.workspace || {}
    else { ElMessage.error('空间不存在'); router.push('/workspaces') }
  } catch { ElMessage.error('加载失败') }
}

async function loadTasks() {
  tasksLoading.value = true
  try {
    const params = { page: taskPage.value, per_page: taskPerPage.value, workspace_id: workspaceId.value, search: taskSearch.value, status: taskStatusFilter.value }
    const res = await api.get('/api/tasks', { params })
    if (res.success !== false) { tasks.value = res.tasks || []; taskTotal.value = res.total || 0 }
  } finally { tasksLoading.value = false }
}

async function loadScripts() {
  scriptsLoading.value = true
  try {
    const res = await getScripts({ workspace_id: workspaceId.value, per_page: 100 })
    if (res.success !== false) scripts.value = res.data?.scripts || res.scripts || []
  } finally { scriptsLoading.value = false }
}

function handleTaskSearch() { taskPage.value = 1; loadTasks() }
function handleTaskPageChange(p) { taskPage.value = p; loadTasks() }
function goTaskDetail(row) { router.push(`/tasks/${row.id}`) }

function openExecModal(script) {
  execForm.value.scriptId = script.id
  execForm.value.name = script.name + '_run_' + Date.now()
  execForm.value.selectedNodeIds = []
  execForm.value.executionMode = 'parallel'
  execForm.value.params = script.latest_version?.input_params?.map(p => ({ key: p.name, value: p.default || '' })) || []
  execVisible.value = true
}

function removeTargetIp(i) { execForm.value.targetIps.splice(i, 1) }

async function loadNodesList() {
  try {
    const res = await getNodes()
    if (res.success !== false) nodesList.value = res.nodes || res.data || []
  } catch { /* */ }
}

async function submitExecution() {
  if (!execForm.value.name) return ElMessage.warning('请输入执行名称')
  if (!execForm.value.selectedNodeIds.length) return ElMessage.warning('请至少选择一个目标节点')
  const inputValues = {}
  execForm.value.params.forEach(p => { if (p.key.trim()) inputValues[p.key.trim()] = p.value })
  try {
    const res = await executeScript(execForm.value.scriptId, {
      name: execForm.value.name, node_ids: execForm.value.selectedNodeIds, input_values: inputValues,
      timeout: execForm.value.timeout, execution_mode: execForm.value.executionMode,
    })
    if (res.success !== false) {
      ElMessage.success('执行已提交'); execVisible.value = false; loadScripts()
      const eid = res.data?.execution_id || res.execution_id
      if (eid) router.push(`/script-executions/${eid}`)
    } else ElMessage.error(res.error || '执行失败')
  } catch (e) { ElMessage.error(e.message || '执行失败') }
}

async function handleNewTask() {
  try {
    const name = new Date().toISOString().slice(0, 10).replace(/-/g, '') + '_' + new Date().toTimeString().slice(0, 8).replace(/:/g, '')
    const res = await api.post('/api/tasks/create', { mode: 'simple', task_name: name, scenario_id: 0, node_devices: {}, auto_start: false, workspace_id: workspaceId.value })
    if (res && res.success) router.push(`/tasks/${res.task_id}`)
    else ElMessage.error(res?.message || '创建失败')
  } catch (e) { ElMessage.error(e.message) }
}

function startEditName() { nameInput.value = workspace.value.name; editingName.value = true }
async function saveName() {
  if (!nameInput.value.trim()) { editingName.value = false; return }
  try {
    const res = await updateWorkspace(workspaceId.value, { name: nameInput.value, description: workspace.value.description || '', color: workspace.value.color || '' })
    if (res.success !== false) { workspace.value.name = nameInput.value; editingName.value = false }
    else ElMessage.error(res.message || '更新失败')
  } catch (e) { ElMessage.error(e.message) }
}

async function handleDeleteWorkspace() {
  try {
    await deleteWorkspace(workspaceId.value)
    ElMessage.success('已删除')
    router.push('/workspaces')
  } catch (e) { ElMessage.error(e.message) }
}

function startPolling() {
  pollTimer = setInterval(async () => {
    const active = tasks.value.filter(t => ['pending', 'running', 'checking', 'cancelling', 'pausing', 'force_stopping'].includes(t.status))
    if (!active.length) return
    for (const task of active) {
      try {
        const res = await api.get(`/api/tasks/${task.id}/status`)
        if (res.success !== false) {
          const idx = tasks.value.findIndex(t => t.id === task.id)
          if (idx >= 0) Object.assign(tasks.value[idx], { status: res.status, progress: res.progress, started_at: res.started_at, finished_at: res.finished_at, error_msg: res.error_msg })
        }
      } catch { /* ignore */ }
    }
  }, 10000)
}

onMounted(async () => {
  loading.value = true
  try { await loadWorkspace() } finally { loading.value = false }
  await loadTasks()
  await loadScripts()
  await loadNodesList()
  startPolling()
})
onUnmounted(() => { if (pollTimer) clearInterval(pollTimer) })
</script>

<template>
  <div v-loading="loading">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">
      <div style="display:flex;align-items:center;gap:10px">
        <el-button size="small" @click="router.push('/workspaces')"><el-icon><ArrowLeft /></el-icon> 返回</el-button>
        <span :style="{display:'inline-block',width:'14px',height:'14px',borderRadius:'50%',backgroundColor:workspace.color||'#409EFF'}"></span>
        <template v-if="editingName">
          <el-input v-model="nameInput" size="small" style="width:200px" @keyup.enter="saveName" />
          <el-button size="small" type="primary" @click="saveName">保存</el-button>
          <el-button size="small" @click="editingName = false">取消</el-button>
        </template>
        <template v-else>
          <h2 style="margin:0;font-size:18px;cursor:pointer" @dblclick="startEditName">{{ workspace.name || '任务空间' }}</h2>
        </template>
        <span style="color:#909399;font-size:13px">{{ workspace.description }}</span>
        <el-tag size="small" type="info">{{ workspace.task_count || 0 }} 个任务</el-tag>
        <el-tag size="small" type="warning">{{ workspace.script_count || 0 }} 个脚本</el-tag>
      </div>
      <div style="display:flex;gap:8px">
        <el-button type="primary" size="small" @click="handleNewTask"><el-icon><Plus /></el-icon> 新建任务</el-button>
        <el-popconfirm :title="`确定删除空间 ${workspace.name}?`" @confirm="handleDeleteWorkspace">
          <template #reference><el-button size="small" type="danger" plain>删除空间</el-button></template>
        </el-popconfirm>
      </div>
    </div>

    <el-card>
      <el-tabs v-model="activeTab">
        <el-tab-pane label="任务列表" name="tasks">
          <div style="display:flex;gap:10px;align-items:center;margin-bottom:12px">
            <el-input v-model="taskSearch" placeholder="搜索任务" clearable style="width:200px" @keyup.enter="handleTaskSearch" @clear="handleTaskSearch">
              <template #prefix><el-icon><Search /></el-icon></template>
            </el-input>
            <el-select v-model="taskStatusFilter" @change="handleTaskSearch" style="width:120px" clearable placeholder="状态">
              <el-option v-for="opt in statusOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
            </el-select>
            <el-button @click="loadTasks" :loading="tasksLoading"><el-icon><Refresh /></el-icon></el-button>
          </div>

          <el-table :data="tasks" stripe v-loading="tasksLoading" size="small" style="width:100%" @row-click="goTaskDetail" highlight-current-row>
            <el-table-column prop="id" label="ID" width="70" align="center" />
            <el-table-column prop="name" label="任务名称" min-width="180" show-overflow-tooltip />
            <el-table-column prop="created_at" label="创建时间" width="170" />
            <el-table-column prop="started_at" label="开始时间" width="170">
              <template #default="{ row }">{{ row.started_at || '-' }}</template>
            </el-table-column>
            <el-table-column label="进度" width="160">
              <template #default="{ row }">
                <el-progress :percentage="row.progress || 0" :status="row.status === 'completed' ? 'success' : row.status === 'failed' ? 'exception' : ''" :stroke-width="14" :text-inside="true" />
              </template>
            </el-table-column>
            <el-table-column label="状态" width="100">
              <template #default="{ row }"><el-tag :type="statusType(row.status)" size="small">{{ row.status }}</el-tag></template>
            </el-table-column>
            <el-table-column label="操作" width="80" fixed="right">
              <template #default="{ row }">
                <el-button size="small" text type="primary" @click.stop="goTaskDetail(row)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>

          <div style="margin-top:16px;display:flex;justify-content:flex-end">
            <el-pagination v-model:current-page="taskPage" :page-size="taskPerPage" :total="taskTotal" layout="total, prev, pager, next" @current-change="handleTaskPageChange" />
          </div>
        </el-tab-pane>

        <el-tab-pane label="运行脚本" name="scripts">
          <div v-if="!scripts.length && !scriptsLoading" style="text-align:center;padding:40px 0">
            <el-empty description="该空间下暂无脚本">
              <el-button type="primary" @click="router.push('/custom-scripts')">去创建脚本</el-button>
            </el-empty>
          </div>
          <el-table v-else :data="scripts" stripe v-loading="scriptsLoading" size="small" style="width:100%">
            <el-table-column prop="name" label="脚本名称" min-width="160">
              <template #default="{ row }">
                <el-link type="primary" @click="router.push(`/custom-scripts/${row.id}`)">{{ row.name }}</el-link>
              </template>
            </el-table-column>
            <el-table-column prop="description" label="描述" min-width="120" show-overflow-tooltip />
            <el-table-column prop="current_version" label="版本" width="70" align="center" />
            <el-table-column prop="execution_count" label="执行次数" width="90" align="center" />
            <el-table-column label="操作" width="120" align="center">
              <template #default="{ row }">
                <el-button size="small" type="primary" @click="openExecModal(row)">运行</el-button>
                <el-button size="small" text @click="router.push(`/custom-scripts/${row.id}`)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <el-dialog v-model="execVisible" title="运行脚本" width="580px" :close-on-click-modal="false">
      <el-form label-width="100px" style="max-height:60vh;overflow-y:auto;padding-right:8px">
        <el-form-item label="执行名称" required>
          <el-input v-model="execForm.name" placeholder="名称" />
        </el-form-item>
        <el-form-item label="执行模式">
          <el-radio-group v-model="execForm.executionMode">
            <el-radio-button value="parallel">并行</el-radio-button>
            <el-radio-button value="serial">串行</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="超时(秒)">
          <el-input-number v-model="execForm.timeout" :min="10" :max="3600" style="width:200px" />
        </el-form-item>
        <el-form-item label="目标节点" required>
          <el-select v-model="execForm.selectedNodeIds" multiple placeholder="选择目标节点" style="width:100%" filterable>
            <el-option v-for="n in nodesList" :key="n.id" :label="`${n.name || n.host} (${n.host})`" :value="n.id">
              <div style="display:flex;justify-content:space-between;align-items:center">
                <span>{{ n.name || n.host }}</span>
                <span style="color:#909399;font-size:12px">{{ n.host }}</span>
              </div>
            </el-option>
          </el-select>
        </el-form-item>
        <el-form-item v-if="execForm.params.length" label="输入参数">
          <div v-for="p in execForm.params" :key="p.key" style="margin-bottom:8px;width:100%">
            <el-input v-model="p.value" :placeholder="p.key" style="width:100%">
              <template #prepend>{{ p.key }}</template>
            </el-input>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="execVisible = false">取消</el-button>
        <el-button type="primary" @click="submitExecution">确认运行</el-button>
      </template>
    </el-dialog>
  </div>
</template>
