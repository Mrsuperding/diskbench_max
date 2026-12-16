<script setup>
import { ref, computed, onMounted, onUnmounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Edit, Check, Close } from '@element-plus/icons-vue'
import { getExecution, getLog, cancelExecution, forceStopExecution, rerunExecution, addNodes, getScriptsList, getLiveLog, startExecution, updateNodeConfig, getScript, startAddonNodes, reorderNodes, updateExecutionName, cloneExecution } from '@/api/custom_script'
import { getNodes } from '@/api/node'

const route = useRoute()
const router = useRouter()
const execId = computed(() => route.params.id)
const execution = ref({})
const nodeExecs = ref([])
const logs = ref({})
const logTruncated = ref({})
const nodeActiveTabs = ref({})
const nodeSshStatus = ref({})
const terminalRefs = ref({})
const isUserScrolling = ref({})

const TERMINAL_STATES = ['completed', 'failed', 'timeout', 'cancelled', 'partial_failed', 'collect_failed', 'stopped', 'force_stopped']
const isRunning = computed(() =>
  execution.value.status === 'running' || execution.value.status === 'pending'
)
const isPendingExec = computed(() => execution.value.status === 'pending')
const hasPendingAddonNodes = computed(() => {
  if (!execution.value || execution.value.status === 'pending') return false
  return nodeExecs.value.some(n => n.status === 'pending')
})
const isTerminal = computed(() => TERMINAL_STATES.includes(execution.value.status))
const isLongRunning = computed(() => (execution.value.timeout || 0) > 3600)

const hasInputValues = computed(() =>
  execution.value.input_values && Object.keys(execution.value.input_values).length > 0
)

const nodeSummary = computed(() => {
  const total = nodeExecs.value.length
  const completed = nodeExecs.value.filter(n => n.status === 'completed').length
  return `${completed}/${total} 节点完成`
})

const allCompleted = computed(() =>
  nodeExecs.value.length > 0 && nodeExecs.value.every(n => n.status === 'completed')
)

const autoRefresh = computed(() => isRunning.value)

const rerunLoading = ref(false)

const addNodeDialogVisible = ref(false)
const addNodeLoading = ref(false)
const addNodeForm = ref({ selectedNodeIds: [], scriptId: null })
const availableNodes = ref([])
const availableScripts = ref([])
const existingNodeIds = computed(() => new Set(nodeExecs.value.map(n => n.node_id)))
const startMode = ref('parallel')
const nodeConfigDialogVisible = ref(false)
const nodeConfigForm = ref({ nodeExecId: null, scriptId: null, uploadFio: null, params: [], defaultScriptId: null, currentNodeId: null, targetNodeId: null })
const allNodesList = ref([])
const allScripts = ref([])

function hasNodeOverride(node) {
  return !!node.script_id || node.upload_fio !== null || (node.input_values && Object.keys(node.input_values).length > 0)
}

async function loadScriptParams(scriptId) {
  if (!scriptId) { nodeConfigForm.value.params = []; return }
  try {
    const res = await getScript(scriptId)
    if (res.success !== false) {
      const d = res.data || res
      const inputParams = d.latest_version?.input_params || []
      const nodeIv = nodeConfigForm.value._nodeInputValues || {}
      nodeConfigForm.value.params = inputParams.map(p => ({
        key: p.name,
        value: nodeIv[p.name] !== undefined ? nodeIv[p.name] : (p.default || ''),
      }))
    }
  } catch { /* */ }
}

async function openNodeConfigDialog(node) {
  const effectiveScriptId = node.script_id || execution.value.script_id
  const nodeIv = (node.input_values && typeof node.input_values === 'object') ? node.input_values : {}
  nodeConfigForm.value = {
    nodeExecId: node.id,
    scriptId: effectiveScriptId || null,
    uploadFio: node.upload_fio !== null ? !!node.upload_fio : null,
    defaultScriptId: execution.value.script_id,
    params: [],
    _nodeInputValues: nodeIv,
    currentNodeId: node.node_id,
    targetNodeId: node.node_id,
  }
  if (!allScripts.value.length) {
    try {
      const res = await getScriptsList({ per_page: 200 })
      if (res.success !== false) allScripts.value = (res.data?.scripts || res.scripts || [])
    } catch { /* */ }
  }
  if (!allNodesList.value.length) {
    try {
      const res = await getNodes()
      allNodesList.value = res.nodes || res.data?.nodes || []
    } catch { /* */ }
  }
  await loadScriptParams(effectiveScriptId)
  nodeConfigDialogVisible.value = true
}

function onNodeConfigScriptChange(scriptId) {
  loadScriptParams(scriptId)
}

async function onStartModeChange(val) {
  try {
    const res = await startExecution(execId.value, { _update_config_only: true, execution_mode: val })
    if (res.success === false) {
      startMode.value = execution.value.execution_mode || 'parallel'
    }
  } catch { /* */ }
}

async function handleSaveNodeConfig() {
  const data = {}
  if (nodeConfigForm.value.scriptId && nodeConfigForm.value.scriptId !== nodeConfigForm.value.defaultScriptId) {
    data.script_id = nodeConfigForm.value.scriptId
  } else if (!nodeConfigForm.value.scriptId) {
    data.script_id = null
  }
  if (nodeConfigForm.value.uploadFio !== null) data.upload_fio = nodeConfigForm.value.uploadFio ? 1 : 0
  if (nodeConfigForm.value.targetNodeId && nodeConfigForm.value.targetNodeId !== nodeConfigForm.value.currentNodeId) {
    data.node_id = nodeConfigForm.value.targetNodeId
  }
  const inputValues = {}
  nodeConfigForm.value.params.forEach(p => { if (p.key.trim()) inputValues[p.key.trim()] = p.value })
  if (Object.keys(inputValues).length) data.input_values = inputValues
  try {
    const res = await updateNodeConfig(execId.value, nodeConfigForm.value.nodeExecId, data)
    if (res.success !== false) {
      ElMessage.success('配置已更新'); nodeConfigDialogVisible.value = false; loadData()
    } else ElMessage.error(res.error || '更新失败')
  } catch (e) { ElMessage.error(e.message || '更新失败') }
}

async function loadData() {
  try {
    const res = await getExecution(execId.value)
    if (res.success !== false) {
      const d = res.data || res
      execution.value = d
      nodeExecs.value = d.nodes || []
      for (const n of nodeExecs.value) {
        loadLog(n.node_id, 'stdout')
        loadLog(n.node_id, 'stderr')
      }
    }
  } catch { /* silent */ }
}

async function loadLog(nodeId, type) {
  const key = `${nodeId}_${type}`
  try {
    const node = nodeExecs.value.find(n => n.node_id === nodeId)
    const nodeIsRunning = node && (node.status === 'running' || node.status === 'pending')

    if (isLongRunning.value && nodeIsRunning) {
      const res = await getLiveLog(execId.value, nodeId, type)
      if (res.success !== false) {
        const d = res.data || res
        logs.value[key] = d.content || '等待脚本输出...'
        if (d.truncated) logTruncated.value[key] = true
        nodeSshStatus.value[nodeId] = { connected: d.ssh_connected }
      }
    } else {
      const res = await getLog(execId.value, nodeId, type)
      if (res.success !== false) {
        const d = res.data || res
        logs.value[key] = d.content || '(无日志)'
        if (d.truncated) logTruncated.value[key] = true
      }
    }
  } catch {
    logs.value[key] = '(日志不可用)'
  }
}

function isNodeRunning(node) {
  return node.status === 'running' || node.status === 'pending'
}

function isNodeConnected(node) {
  return nodeSshStatus.value[node.node_id]?.connected !== false
}

function getLogContent(node) {
  const key = `${node.node_id}_${getNodeTab(node.node_id)}`
  const content = logs.value[key]
  if (isLongRunning.value && isNodeRunning(node)) {
    return content && content !== '(无日志)' ? content : '等待脚本输出...'
  }
  return content || '(无日志)'
}

function setTerminalRef(nodeId, el) {
  if (el) terminalRefs.value[nodeId] = el
}

function handleTerminalScroll(nodeId) {
  const el = terminalRefs.value[nodeId]
  if (!el) return
  const isAtBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 30
  isUserScrolling.value[nodeId] = !isAtBottom
}

function scrollToBottom(nodeId) {
  const el = terminalRefs.value[nodeId]
  if (el) {
    el.scrollTop = el.scrollHeight
    isUserScrolling.value[nodeId] = false
  }
}

async function refreshNodeLog(nodeId) {
  const tab = getNodeTab(nodeId)
  await loadLog(nodeId, tab)
  nextTick(() => scrollToBottom(nodeId))
}

async function handleCancel() {
  const res = await cancelExecution(execId.value)
  if (res.success !== false) { ElMessage.success('已取消'); loadData() }
  else ElMessage.error(res.error || '取消失败')
}

async function handleForceStop() {
  try { await ElMessageBox.confirm('强制停止将终止远端进程并删除所有远端文件（包括上传的 FIO 二进制），确认继续？', '强制停止', { type: 'warning', confirmButtonText: '确认强制停止', confirmButtonClass: 'el-button--danger' }) } catch { return }
  const res = await forceStopExecution(execId.value)
  if (res.success !== false) { ElMessage.success('已强制停止'); loadData() }
  else ElMessage.error(res.error || '强制停止失败')
}

async function handleRerun() {
  const nodeNames = nodeExecs.value
    .map(n => n.node_name || n.node_host || `Node#${n.node_id}`)
    .join('、')
  const summary = [
    `执行名称: ${execution.value.name}`,
    `脚本版本: v${execution.value.script_version}`,
    `目标节点: ${nodeNames}`,
    `超时: ${execution.value.timeout}s`,
  ].join('\n')

  try {
    await ElMessageBox.confirm(summary, '确认重新运行', { confirmButtonText: '确认', cancelButtonText: '取消', type: 'warning' })
  } catch { return }

  rerunLoading.value = true
  try {
    const res = await rerunExecution(execId.value)
    if (res.success !== false) {
      const data = res.data || res
      if (data.need_confirm && data.conflicts?.length) {
        const conflictMsg = data.conflicts.map(c => `${c.node_name || '节点'}: ${c.task_info}`).join('\n')
        try {
          await ElMessageBox.confirm(conflictMsg + '\n是否继续？', '节点冲突', { confirmButtonText: '继续', cancelButtonText: '取消', type: 'warning' })
        } catch { return }
        const res2 = await rerunExecution(execId.value, { force: true })
        const d2 = res2.data || res2
        if (res2.success !== false && d2.execution_id) {
          router.push(`/script-executions/${d2.execution_id}`)
        } else {
          ElMessage.error(d2.error || res2.error || '重新运行失败')
        }
      } else if (data.execution_id) {
        router.push(`/script-executions/${data.execution_id}`)
      }
    } else {
      ElMessage.error(res.error || '重新运行失败')
    }
  } catch (e) {
    ElMessage.error('重新运行请求失败')
  } finally {
    rerunLoading.value = false
  }
}

async function handleStart() {
  const nodeNames = nodeExecs.value
    .map(n => n.node_name || n.node_host || `Node#${n.node_id}`)
    .join('、')
  const modeLabel = startMode.value === 'parallel' ? '并行' : '串行'
  const summary = [
    `执行名称: ${execution.value.name}`,
    `目标节点: ${nodeNames}`,
    `超时: ${execution.value.timeout}s`,
    `执行模式: ${modeLabel}`,
  ].join('\n')

  try {
    await ElMessageBox.confirm(summary, '确认开始执行', { confirmButtonText: '开始', cancelButtonText: '取消', type: 'warning' })
  } catch { return }

  try {
    const res = await startExecution(execId.value, {
      execution_mode: startMode.value,
    })
    if (res.success !== false) {
      const data = res.data || res
      if (data.need_confirm && data.conflicts?.length) {
        const conflictMsg = data.conflicts.map(c => `${c.node_name || '节点'}: ${c.task_info}`).join('\n')
        try {
          await ElMessageBox.confirm(conflictMsg + '\n是否继续？', '节点冲突', { confirmButtonText: '继续', cancelButtonText: '取消', type: 'warning' })
        } catch { return }
        const res2 = await startExecution(execId.value, { force: true, execution_mode: startMode.value })
        if (res2.success !== false) {
          ElMessage.success('执行已开始'); loadData()
        } else {
          ElMessage.error((res2.data || res2).error || res2.error || '开始失败')
        }
      } else {
        ElMessage.success('执行已开始'); loadData()
      }
    } else {
      ElMessage.error(res.error || '开始失败')
    }
  } catch (e) {
    ElMessage.error('开始执行请求失败')
  }
}

async function openAddNodeDialog() {
  if (addNodeDialogVisible.value) return
  try {
    const [nodesRes, scriptsRes] = await Promise.all([getNodes(), getScriptsList({ per_page: 200 })])
    if (nodesRes.success !== false) availableNodes.value = nodesRes.nodes || nodesRes.data || []
    if (scriptsRes.success !== false) {
      const d = scriptsRes.data || scriptsRes
      availableScripts.value = d.scripts || []
    }
  } catch {
    ElMessage.error('获取数据失败'); return
  }
  addNodeForm.value = { selectedNodeIds: [], scriptId: null }
  addNodeDialogVisible.value = true
}

function isNodeDisabled(node) {
  return existingNodeIds.value.has(node.id) || (node.ssh_status !== 'available' && node.ssh_status !== 'online')
}

async function handleAddNodes() {
  const { selectedNodeIds, scriptId } = addNodeForm.value
  if (!selectedNodeIds.length) { ElMessage.warning('请至少选择一个节点'); return }
  if (!scriptId) { ElMessage.warning('请选择脚本'); return }

  addNodeLoading.value = true
  try {
    const formData = new FormData()
    formData.append('node_ids', JSON.stringify(selectedNodeIds))
    formData.append('script_id', String(scriptId))

    const res = await addNodes(execId.value, formData)
    if (res.success !== false) {
      _onAddNodesSuccess()
    } else {
      ElMessage.error(res.error || '增加节点失败')
    }
  } catch (e) {
    ElMessage.error('增加节点请求失败')
  } finally {
    addNodeLoading.value = false
  }
}

function _onAddNodesSuccess() {
  ElMessage.success('节点已添加，请手动确认启动')
  addNodeDialogVisible.value = false
  loadData()
}

function handleStartEditName() {
  editNameInput.value = execution.value.name
  isEditingName.value = true
}

async function handleSaveName() {
  const newName = editNameInput.value.trim()
  if (!newName) { ElMessage.warning('名称不能为空'); return }
  if (newName === execution.value.name) { isEditingName.value = false; return }
  try {
    const res = await updateExecutionName(execId.value, { name: newName })
    if (res.success === false) { ElMessage.error(res.error || '修改失败'); return }
    execution.value.name = newName
    isEditingName.value = false
    ElMessage.success('名称已修改')
  } catch (e) {
    ElMessage.error(e?.message || '修改失败')
  }
}

async function handleClone() {
  try {
    await ElMessageBox.confirm('确认克隆该执行？新执行创建后为待执行状态，可修改配置后再启动。', '确认克隆', { type: 'info' })
  } catch { return }
  cloneLoading.value = true
  try {
    const res = await cloneExecution(execId.value)
    const data = res.data || res
    if (data.need_confirm && data.conflicts?.length) {
      const conflictMsg = data.conflicts.map(c => `${c.node_name}: ${c.task_info}`).join('\n')
      try {
        await ElMessageBox.confirm(conflictMsg + '\n是否继续？', '节点冲突', { type: 'warning' })
        const res2 = await cloneExecution(execId.value, { force: true })
        const data2 = res2.data || res2
        if (data2.execution_id) { router.push('/script-executions/' + data2.execution_id) }
        else { ElMessage.error('克隆失败') }
      } catch { return }
    } else if (data.execution_id) {
      ElMessage.success('克隆成功')
      router.push('/script-executions/' + data.execution_id)
    } else {
      ElMessage.error(res.error || '克隆失败')
    }
  } catch (e) {
    ElMessage.error(e?.message || '克隆失败')
  } finally {
    cloneLoading.value = false
  }
}

const startingAddon = ref(false)
const isEditingName = ref(false)
const editNameInput = ref('')
const cloneLoading = ref(false)

async function handleStartAddonNodes() {
  const pendingNodes = nodeExecs.value.filter(n => n.status === 'pending')
  if (!pendingNodes.length) return
  try {
    await ElMessageBox.confirm(`确认启动 ${pendingNodes.length} 个新增节点？`, '启动新增节点', { type: 'info' })
  } catch { return }

  startingAddon.value = true
  try {
    const res = await startAddonNodes(execId.value)
    const data = res.data || res
    if (data.need_confirm && data.conflicts?.length) {
      const conflictMsg = data.conflicts.map(c => `${c.node_name}: ${c.task_info}`).join('\n')
      try {
        await ElMessageBox.confirm(conflictMsg + '\n是否继续？', '节点冲突', { type: 'warning' })
        const res2 = await startAddonNodes(execId.value, { force: true })
        if (res2.success === false) { ElMessage.error(res2.error || '启动失败'); return }
      } catch { return }
    }
    ElMessage.success('新增节点已启动')
    loadData()
  } catch (e) {
    ElMessage.error(e?.message || '启动失败')
  } finally {
    startingAddon.value = false
  }
}

async function handleReorder(newOrder) {
  try {
    const res = await reorderNodes(execId.value, { node_exec_ids: newOrder })
    const data = res.data || res
    if (data.reordered) {
      loadData()
    } else {
      ElMessage.error('排序保存失败')
      loadData()
    }
  } catch {
    ElMessage.error('排序保存失败')
    loadData()
  }
}

function moveNodeUp(index) {
  if (index <= 0) return
  const pendingIds = nodeExecs.value.filter(n => n.status === 'pending').map(n => n.id)
  const currentId = nodeExecs.value[index].id
  const pIdx = pendingIds.indexOf(currentId)
  if (pIdx <= 0) return
  const temp = pendingIds[pIdx]
  pendingIds[pIdx] = pendingIds[pIdx - 1]
  pendingIds[pIdx - 1] = temp
  handleReorder(pendingIds)
}

function moveNodeDown(index) {
  if (index >= nodeExecs.value.length - 1) return
  const pendingIds = nodeExecs.value.filter(n => n.status === 'pending').map(n => n.id)
  const currentId = nodeExecs.value[index].id
  const pIdx = pendingIds.indexOf(currentId)
  if (pIdx < 0 || pIdx >= pendingIds.length - 1) return
  const temp = pendingIds[pIdx]
  pendingIds[pIdx] = pendingIds[pIdx + 1]
  pendingIds[pIdx + 1] = temp
  handleReorder(pendingIds)
}

function statusType(s) {
  const m = { completed: 'success', failed: 'danger', running: '', pending: 'info', timeout: 'warning', partial_failed: 'warning', cancelled: 'info', collect_failed: 'warning', force_stopping: 'danger', force_stopped: 'danger' }
  return m[s] || 'info'
}

function statusLabel(s) {
  const m = { completed: '已完成', failed: '失败', running: '执行中', pending: '待执行', timeout: '超时', partial_failed: '部分失败', cancelled: '已取消', collect_failed: '采集失败', force_stopping: '强制停止中', force_stopped: '强制停止' }
  return m[s] || s
}

function getBorderColor(status) {
  const m = { completed: '#67c23a', failed: '#f56c6c', running: '#409eff', pending: '#c0c4cc', timeout: '#e6a23c', collect_failed: '#f56c6c', cancelled: '#c0c4cc', partial_failed: '#e6a23c' }
  return m[status] || '#c0c4cc'
}

function formatSeconds(s) {
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m ${s % 60}s`
}

function getNodeDuration(node) {
  if (!node.started_at) return ''
  if (node.status === 'running' || node.status === 'pending') {
    const elapsed = Math.floor((Date.now() - new Date(node.started_at).getTime()) / 1000)
    return formatSeconds(elapsed) + ' (运行中)'
  }
  if (!node.finished_at) return ''
  const ms = new Date(node.finished_at).getTime() - new Date(node.started_at).getTime()
  return formatSeconds(Math.max(0, Math.floor(ms / 1000)))
}

function getNodeOutputValues(node) {
  if (!node.output_values || typeof node.output_values !== 'object') return []
  return Object.entries(node.output_values).map(([name, value]) => ({ name, value }))
}

function showOutputParams(node) {
  const values = getNodeOutputValues(node)
  return values.length > 0 && ['completed', 'failed', 'timeout', 'partial_failed', 'collect_failed'].includes(node.status)
}

function showErrorMsg(node) {
  return ['failed', 'collect_failed'].includes(node.status) && node.error_msg
}

function isPending(node) { return node.status === 'pending' }

function getNodeTab(nodeId) { return nodeActiveTabs.value[nodeId] || 'stdout' }
function setNodeTab(nodeId, tab) { nodeActiveTabs.value[nodeId] = tab }

function downloadLog(nodeId, type) {
  window.open(`/api/script-executions/${execId.value}/log/${nodeId}/${type}`, '_blank')
}

let timer = null
let _initialized = false
onMounted(async () => {
  await loadData()
  startMode.value = execution.value.execution_mode || 'parallel'
  _initialized = true
  timer = setInterval(() => {
    if (autoRefresh.value) loadData()
  }, 10000)
})

onUnmounted(() => { if (timer) clearInterval(timer) })
</script>

<template>
  <div class="exec-detail-page">
    <!-- 页面标题行 -->
    <div class="page-header">
      <div class="header-left">
        <el-button text @click="router.push('/script-executions')">
          <el-icon><ArrowLeft /></el-icon> 返回
        </el-button>
        <span class="page-title">执行详情: </span>
        <span v-if="!isEditingName" class="page-title">{{ execution.name }}
          <el-icon style="cursor:pointer;margin-left:4px;vertical-align:middle" @click="handleStartEditName"><Edit /></el-icon>
        </span>
        <span v-else style="display:inline-flex;align-items:center;gap:4px">
          <el-input v-model="editNameInput" size="small" style="width:300px" @keyup.enter="handleSaveName" @keyup.esc="isEditingName=false" />
          <el-icon style="cursor:pointer;color:#67c23a" @click="handleSaveName"><Check /></el-icon>
          <el-icon style="cursor:pointer;color:#f56c6c" @click="isEditingName=false"><Close /></el-icon>
        </span>
        <el-tag :type="statusType(execution.status)" size="default">{{ statusLabel(execution.status) }}</el-tag>
        <el-tag v-if="isLongRunning" type="warning" size="small">长运行脚本</el-tag>
      </div>
      <div style="display:flex;gap:8px;align-items:center">
        <template v-if="isPendingExec">
          <el-dropdown split-button type="success" size="small" @click="handleStart">
            {{ startMode === 'parallel' ? '并行执行' : '串行执行' }}
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item :class="{ 'is-active': startMode === 'parallel' }" @click="startMode = 'parallel'">并行执行</el-dropdown-item>
                <el-dropdown-item :class="{ 'is-active': startMode === 'serial' }" @click="startMode = 'serial'">串行执行</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
        <el-button v-if="isTerminal" size="small" type="primary" :loading="rerunLoading" @click="handleRerun">重新运行</el-button>
        <el-button v-if="isTerminal || isPendingExec" size="small" type="success" :loading="cloneLoading" @click="handleClone">克隆</el-button>
        <el-button v-if="isRunning" size="small" type="danger" @click="handleCancel">取消执行</el-button>
        <el-button v-if="isRunning" size="small" type="danger" plain @click="handleForceStop">强制停止</el-button>
      </div>
    </div>

    <!-- 来源追溯 -->
    <div v-if="execution.ext_meta?.pipeline_source" class="source-trace-bar">
      来源：流水线
      <router-link :to="'/pipelines/' + execution.ext_meta.pipeline_source.pipeline_id" class="source-link">
        {{ execution.ext_meta.pipeline_source.pipeline_name || '#' + execution.ext_meta.pipeline_source.pipeline_id }}
      </router-link>
      &gt; 节点
      <span class="source-link">{{ execution.ext_meta.pipeline_source.node_name || '#' + execution.ext_meta.pipeline_source.pipeline_node_id }}</span>
    </div>

    <!-- 主体区域：左右布局 -->
    <div class="main-content">
      <!-- 左侧：执行概览 -->
      <div class="left-panel">
        <el-card class="overview-card">
          <template #header><span class="card-title">执行概览</span></template>
          <el-descriptions :column="1" size="small" border>
            <el-descriptions-item label="状态">
              <el-tag :type="statusType(execution.status)" size="small">{{ statusLabel(execution.status) }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="脚本版本">v{{ execution.script_version }}</el-descriptions-item>
            <el-descriptions-item label="超时">{{ execution.timeout }}s</el-descriptions-item>
            <el-descriptions-item label="执行模式">
              <template v-if="isPendingExec">
                <el-radio-group v-model="startMode" size="small" @change="onStartModeChange">
                  <el-radio-button value="parallel">并行</el-radio-button>
                  <el-radio-button value="serial">串行</el-radio-button>
                </el-radio-group>
              </template>
              <template v-else>
                <el-tag size="small" type="info">{{ execution.execution_mode === 'serial' ? '串行' : '并行' }}</el-tag>
              </template>
            </el-descriptions-item>
            <el-descriptions-item label="开始时间">{{ execution.started_at || '-' }}</el-descriptions-item>
            <el-descriptions-item label="结束时间">{{ execution.finished_at || '-' }}</el-descriptions-item>
            <el-descriptions-item v-if="execution.exit_code != null" label="退出码">{{ execution.exit_code }}</el-descriptions-item>
            <el-descriptions-item label="上传FIO">
              <el-tag v-if="execution.upload_fio" type="success" size="small">是</el-tag>
              <el-tag v-else type="info" size="small">否</el-tag>
              <span v-if="execution.upload_fio && execution.fio_version" style="font-size:12px;color:#909399;margin-left:8px">{{ execution.fio_version }}</span>
              <span style="font-size:12px;color:#909399;margin-left:8px">（可在节点编辑配置中按节点设置）</span>
            </el-descriptions-item>
            <el-descriptions-item label="节点状态">
              <span :class="{ 'all-completed': allCompleted }">{{ nodeSummary }}</span>
            </el-descriptions-item>
          </el-descriptions>

          <!-- 输入参数内嵌展示 -->
          <div v-if="hasInputValues" class="input-params-section">
            <div class="section-label">输入参数</div>
            <div v-for="(v, k) in execution.input_values" :key="k" class="param-row">
              <span class="param-key">{{ k }}</span>
              <span class="param-value">{{ v }}</span>
            </div>
          </div>

          <!-- FIO 工具提示 -->
          <div v-if="execution.upload_fio" class="fio-hint-section">
            <div class="section-label">FIO 工具引用</div>
            <div class="fio-hint-code">脚本中可通过 <code>/tmp/fio_platform/fio</code> 或 <code>$FIO_BIN</code> 环境变量引用 FIO 工具</div>
          </div>
        </el-card>

        <!-- 进度日志 -->
        <el-card class="progress-card">
          <template #header><span class="card-title">进度日志</span></template>
          <pre class="progress-log-content">{{ execution.progress_log || '暂无日志' }}</pre>
        </el-card>
      </div>

      <!-- 右侧：节点执行卡片列表 -->
      <div class="right-panel">
        <div v-if="hasPendingAddonNodes" style="margin-bottom:12px;text-align:right">
          <el-button type="warning" :loading="startingAddon" @click="handleStartAddonNodes">启动新增节点</el-button>
        </div>
        <div
          v-for="(node, index) in nodeExecs"
          :key="node.id"
          class="node-card-wrapper"
          :style="{ borderLeftColor: getBorderColor(node.status) }"
        >
          <el-card class="node-card" :body-style="{ padding: '16px' }">
            <!-- 卡片头部 -->
            <div class="node-card-header">
              <div class="node-info">
                <span v-if="execution.execution_mode === 'serial'" class="node-seq">#{{ index + 1 }}</span>
                <el-button-group v-if="execution.execution_mode === 'serial' && node.status === 'pending'" size="small" style="margin-left:4px">
                  <el-button size="small" :disabled="index === 0" @click="moveNodeUp(index)">↑ 上移</el-button>
                  <el-button size="small" :disabled="index === nodeExecs.length - 1" @click="moveNodeDown(index)">↓ 下移</el-button>
                </el-button-group>
                <span class="node-name">{{ node.node_name || node.node_host || ('Node #' + node.node_id) }}</span>
                <span v-if="node.pid" class="node-pid">PID={{ node.pid }}</span>
              </div>
              <div class="node-meta">
                <el-tag v-if="node.script_id && node.script_id !== execution.script_id" size="small" type="warning">脚本覆盖</el-tag>
                <el-tag v-if="node.upload_fio === 1" size="small" type="success">FIO:上传</el-tag>
                <el-tag v-else-if="node.upload_fio === 0" size="small" type="info">FIO:不上传</el-tag>
                <el-tag :type="statusType(node.status)" size="small">{{ statusLabel(node.status) }}</el-tag>
                <el-tag v-if="execution.status !== 'pending' && node.status === 'pending'" size="small" type="warning">新增·待确认</el-tag>
                <span v-if="node.exit_code != null" class="exit-code">exit: {{ node.exit_code }}</span>
                <span v-if="getNodeDuration(node)" class="duration">{{ getNodeDuration(node) }}</span>
                <el-button v-if="isPendingExec && node.status === 'pending'" size="small" text type="primary" @click="openNodeConfigDialog(node)">编辑配置</el-button>
              </div>
            </div>

            <!-- Pending 状态提示 -->
            <div v-if="isPending(node)" class="pending-hint">等待执行中...</div>

            <template v-else>
              <!-- 错误信息 -->
              <div v-if="showErrorMsg(node)" class="error-block">
                ⚠ {{ node.error_msg }}
              </div>

              <!-- 输出参数表格 -->
              <div v-if="showOutputParams(node)" class="output-params-section">
                <div class="section-label">输出参数</div>
                <el-table :data="getNodeOutputValues(node)" size="small" border>
                  <el-table-column prop="name" label="参数" width="140" />
                  <el-table-column prop="value" label="值">
                    <template #default="{ row }">
                      <span :class="{ 'value-na': row.value === null || row.value === 'N/A' }">
                        {{ row.value !== null ? row.value : 'N/A' }}
                      </span>
                    </template>
                  </el-table-column>
                </el-table>
              </div>

              <!-- 日志区域 -->
              <div class="log-section">
                <!-- 断连状态提示横幅 -->
                <div v-if="isLongRunning && isNodeRunning(node) && !isNodeConnected(node)" class="ssh-disconnected-banner">
                  ⚠ 连接中断，日志暂停更新，系统正在重试
                </div>

                <!-- 日志工具栏：Tab + 刷新按钮 -->
                <div class="log-toolbar">
                  <el-tabs :model-value="getNodeTab(node.node_id)" @tab-change="(tab) => setNodeTab(node.node_id, tab)">
                    <el-tab-pane label="stdout" name="stdout" />
                    <el-tab-pane label="stderr" name="stderr" />
                  </el-tabs>
                  <el-button
                    v-if="isLongRunning && isNodeRunning(node)"
                    size="small"
                    text
                    @click="refreshNodeLog(node.node_id)"
                  >
                    <el-icon><Refresh /></el-icon>
                  </el-button>
                </div>

                <!-- 终端风格日志 -->
                <div
                  class="terminal"
                  :ref="(el) => setTerminalRef(node.node_id, el)"
                  @scroll="handleTerminalScroll(node.node_id)"
                >
                  <pre class="terminal-content">{{ getLogContent(node) }}</pre>
                  <!-- "回到最新" 浮动按钮 -->
                  <div v-if="isLongRunning && isUserScrolling[node.node_id]" class="scroll-to-bottom-btn" @click="scrollToBottom(node.node_id)">
                    ↓ 最新
                  </div>
                </div>
                <div v-if="logTruncated[node.node_id + '_' + getNodeTab(node.node_id)]" class="truncation-hint">
                  日志已截断，显示前 1MB
                  <el-link type="primary" @click="downloadLog(node.node_id, getNodeTab(node.node_id))">下载完整日志</el-link>
                </div>
              </div>
            </template>
          </el-card>
        </div>

        <!-- 加号按钮 -->
        <div class="add-node-btn-wrapper">
          <el-button class="add-node-btn" circle @click="openAddNodeDialog">
            <el-icon :size="20"><Plus /></el-icon>
          </el-button>
        </div>

        <div v-if="!nodeExecs.length" class="empty-hint">暂无节点执行信息</div>
      </div>
    </div>

    <!-- 增加节点弹窗 -->
    <el-dialog v-model="addNodeDialogVisible" title="增加节点" width="480px" :close-on-click-modal="false">
      <div class="dialog-section">
        <div class="section-label">选择节点</div>
        <el-select v-model="addNodeForm.selectedNodeIds" multiple filterable placeholder="请选择节点" style="width:100%">
          <el-option
            v-for="node in availableNodes"
            :key="node.id"
            :label="node.name || node.host"
            :value="node.id"
            :disabled="isNodeDisabled(node)"
          >
            <span>{{ node.name || node.host }}</span>
            <span v-if="existingNodeIds.has(node.id)" class="option-tag disabled-tag">已添加</span>
            <span v-else-if="node.ssh_status !== 'available' && node.ssh_status !== 'online'" class="option-tag disabled-tag">不可用</span>
          </el-option>
        </el-select>
      </div>
      <div class="dialog-section">
        <div class="section-label">选择脚本</div>
        <el-select v-model="addNodeForm.scriptId" filterable placeholder="请选择脚本" style="width:100%">
          <el-option
            v-for="script in availableScripts"
            :key="script.id"
            :label="script.name"
            :value="script.id"
          />
        </el-select>
      </div>
      <template #footer>
        <el-button @click="addNodeDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="addNodeLoading" :disabled="!addNodeForm.selectedNodeIds.length || !addNodeForm.scriptId" @click="handleAddNodes">确认</el-button>
      </template>
    </el-dialog>

    <!-- 节点配置编辑弹窗 -->
    <el-dialog v-model="nodeConfigDialogVisible" title="编辑节点配置" width="520px" :close-on-click-modal="false">
      <el-form label-width="90px" size="default">
        <el-form-item label="目标节点">
          <el-select v-model="nodeConfigForm.targetNodeId" placeholder="选择节点" style="width:100%">
            <el-option v-for="n in allNodesList" :key="n.id" :label="n.name || n.host" :value="n.id"
              :disabled="n.id !== nodeConfigForm.currentNodeId && (existingNodeIds.has(n.id) || (n.ssh_status !== 'available' && n.ssh_status !== 'online'))" />
          </el-select>
          <div style="font-size:12px;color:#909399;margin-top:4px">更换节点仅对 pending 状态生效</div>
        </el-form-item>
        <el-form-item label="指定脚本">
          <el-select v-model="nodeConfigForm.scriptId" placeholder="选择脚本" clearable style="width:100%" @change="onNodeConfigScriptChange">
            <el-option v-for="s in allScripts" :key="s.id" :label="s.name" :value="s.id" />
          </el-select>
          <div style="font-size:12px;color:#909399;margin-top:4px">默认为执行级脚本，可切换为其他脚本或清空回退默认</div>
        </el-form-item>
        <el-form-item v-if="nodeConfigForm.params.length" label="脚本参数">
          <div v-for="p in nodeConfigForm.params" :key="p.key" style="margin-bottom:8px;width:100%">
            <el-input v-model="p.value" :placeholder="p.key" style="width:100%">
              <template #prepend>{{ p.key }}</template>
            </el-input>
          </div>
        </el-form-item>
        <el-form-item label="FIO上传">
          <el-select v-model="nodeConfigForm.uploadFio" placeholder="跟随执行级设置" clearable style="width:100%">
            <el-option :value="true" label="强制上传" />
            <el-option :value="false" label="强制不上传" />
          </el-select>
          <div style="font-size:12px;color:#909399;margin-top:4px">留空则跟随执行级设置</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="nodeConfigDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="handleSaveNodeConfig">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.exec-detail-page { padding: 0 4px; }
.page-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }
.header-left { display: flex; align-items: center; gap: 12px; }
.page-title { font-size: 18px; font-weight: 600; }
.main-content { display: flex; gap: 20px; }

.left-panel { flex: 0 0 380px; min-width: 320px; }
.overview-card { margin-bottom: 16px; }
.card-title { font-weight: 600; }

.input-params-section { margin-top: 16px; padding-top: 12px; border-top: 1px solid #ebeef5; }
.section-label { font-size: 13px; color: #909399; margin-bottom: 8px; font-weight: 500; }
.param-row { display: flex; justify-content: space-between; padding: 4px 0; border-bottom: 1px solid #f5f5f5; }
.param-key { color: #909399; font-size: 13px; }
.param-value { color: #303133; font-size: 13px; font-weight: 500; }

.all-completed { color: #67c23a; font-weight: 600; }

.progress-card { margin-bottom: 16px; }
.progress-log-content {
  background: #f5f7fa; padding: 8px; border-radius: 4px;
  max-height: 200px; overflow: auto; font-size: 12px;
  white-space: pre-wrap; font-family: Consolas, Monaco, monospace;
}

.right-panel { flex: 1; min-width: 0; }

.node-card-wrapper {
  border-left: 4px solid #c0c4cc;
  margin-bottom: 16px;
  border-radius: 4px;
  overflow: hidden;
}
.node-card-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.node-info { display: flex; align-items: center; }
.node-seq {
  display: inline-flex; align-items: center; justify-content: center;
  width: 24px; height: 24px; border-radius: 50%;
  background: #409eff; color: #fff; font-size: 12px;
  margin-right: 8px; font-weight: 600;
}
.drag-handle { cursor: pointer; color: #409eff; font-size: 14px; margin-left: 4px; user-select: none; }
.drag-handle:hover { color: #66b1ff; }
.node-name { font-weight: 600; font-size: 15px; }
.node-pid { color: #909399; font-size: 12px; margin-left: 8px; }
.node-meta { display: flex; align-items: center; gap: 8px; }
.exit-code { font-size: 13px; color: #606266; }
.duration { font-size: 13px; color: #909399; }

.pending-hint { color: #909399; font-size: 14px; padding: 20px 0; text-align: center; }

.error-block {
  background: #fef0f0; color: #f56c6c; padding: 8px 12px;
  border-radius: 4px; font-size: 13px; margin-bottom: 12px;
}

.output-params-section { margin-bottom: 16px; }

.log-section { margin-top: 12px; position: relative; }

.ssh-disconnected-banner {
  background: #fdf6ec; color: #e6a23c; padding: 6px 12px;
  border-radius: 4px; font-size: 13px; margin-bottom: 8px;
  display: flex; align-items: center; gap: 6px;
}

.log-toolbar { display: flex; align-items: center; justify-content: space-between; }
.log-toolbar .el-tabs { flex: 1; }

.terminal {
  background: #1e1e1e; border-radius: 4px; padding: 12px;
  max-height: 300px; overflow-y: auto; position: relative;
}
.terminal-content {
  color: #d4d4d4; font-size: 13px; font-family: Consolas, Monaco, monospace;
  white-space: pre-wrap; margin: 0;
}

.scroll-to-bottom-btn {
  position: sticky; bottom: 8px; left: 50%; transform: translateX(-50%);
  background: rgba(64, 158, 255, 0.9); color: #fff;
  padding: 4px 12px; border-radius: 12px; font-size: 12px;
  cursor: pointer; display: inline-block; text-align: center;
  z-index: 1;
}
.scroll-to-bottom-btn:hover { background: rgba(64, 158, 255, 1); }

.truncation-hint {
  margin-top: 8px; font-size: 12px; color: #909399;
  display: flex; align-items: center; gap: 8px;
}

.value-na { color: #c0c4cc; }

.empty-hint { color: #909399; text-align: center; padding: 40px; font-size: 14px; }

.add-node-btn-wrapper { display: flex; justify-content: center; padding: 16px 0; }
.add-node-btn {
  width: 48px; height: 48px;
  border: 2px dashed #c0c4cc; background: transparent; color: #c0c4cc;
  transition: all 0.3s;
}
.add-node-btn:hover { border-color: #409eff; color: #409eff; }

.dialog-section { margin-bottom: 20px; }

.fio-hint-section { margin-top: 12px; padding-top: 12px; border-top: 1px solid #ebeef5; }
.fio-hint-code { font-size: 13px; color: #606266; }
.fio-hint-code code { background: #f5f7fa; padding: 2px 6px; border-radius: 3px; color: #409eff; font-family: Consolas, Monaco, monospace; }
.source-trace-bar { background: #fdf6ec; border: 1px solid #faecd8; border-radius: 6px; padding: 8px 16px; margin-bottom: 16px; font-size: 13px; color: #606266; }
.source-link { color: #409eff; text-decoration: none; }
.source-link:hover { text-decoration: underline; }
.option-tag { font-size: 12px; padding: 2px 6px; border-radius: 4px; margin-left: 8px; }
.disabled-tag { background: #f5f5f5; color: #909399; }
</style>
