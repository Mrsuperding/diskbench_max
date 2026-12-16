<script setup>
import { ref, reactive, computed, onMounted, onUnmounted, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getPipeline, updatePipeline, runPipeline, cancelPipeline, pausePipeline, resumePipeline, getPipelineRuns, getPipelineRun, getAllTasks, getWorkspaces, getPipelineScripts, getPipelineScriptVersions, getPipelineScriptExecutions } from '@/api/pipeline'
import { getNodes } from '@/api/node'

const route = useRoute()
const pipelineId = computed(() => Number(route.params.id))
const pipeline = ref({})
const nodes = ref([])
const edges = ref([])
const runs = ref([])
const currentRun = ref(null)
const nodeRuns = ref([])
const loading = ref(false)
const runLoading = ref(false)
const saveLoading = ref(false)
const activeTab = ref('graph')
const editMode = ref(false)
const scheduleVisible = ref(false)
const scheduleTime = ref('')
let pollTimer = null

const TASK_TYPES = [
  { value: 'fio_test', label: 'FIO 测试', color: '#409eff' },
  { value: 'ssh_command', label: 'SSH 命令', color: '#67c23a' },
  { value: 'env_check', label: '环境检查', color: '#e6a23c' },
  { value: 'data_summary', label: '数据汇总', color: '#9b59b6' },
  { value: 'script_execution', label: '脚本执行', color: '#f59e0b' },
]
const FAILURE_STRATEGIES = [
  { value: 'abort', label: '终止流水线' },
  { value: 'skip', label: '跳过继续' },
  { value: 'retry', label: '重试' },
]

const NODE_W = 180
const NODE_H = 64
const CANVAS_PAD = 40
const PARALLEL_GAP = 40

const svgRef = ref(null)
const canvasSize = reactive({ w: 900, h: 600 })
const selectedNodeId = ref(null)
const dragging = ref(null)
const dragOffset = reactive({ x: 0, y: 0 })
const nodePositions = reactive({})
const nodeRunMap = ref({})

const configVisible = ref(false)
const configNode = ref(null)
const workspaces = ref([])
const configWorkspaceId = ref(0)
const allTasks = ref([])
const configTaskId = ref(null)
const tasksLoading = ref(false)
const wsLoading = ref(false)
const allScripts = ref([])
const configScriptId = ref(null)
const configScriptVersion = ref(null)
const configInputValues = ref({})
const configNodeIds = ref([])
const configUploadFio = ref(false)
const configExecutionMode = ref('parallel')
const scriptVersions = ref([])
const scriptParams = ref([])
const scriptsLoading = ref(false)
const availableNodes = ref([])
const scriptExecutions = ref([])
const configScriptExecutionId = ref(null)
const scriptExecutionsLoading = ref(false)
const selectedExecutionDetail = ref(null)
const detailLoading = ref(false)
const isOldFormat = ref(false)

function ts(type) { return TASK_TYPES.find(t => t.value === type) || TASK_TYPES[0] }
function getNodeConfigLabel(node) {
  const tc = node.task_config || {}
  if (node.task_type === 'script_execution') {
    if (tc.script_execution_id) return tc.script_execution_name || `执行记录 #${tc.script_execution_id}`
    if (tc.script_id) return tc.script_name || `脚本 #${tc.script_id}`
    return '⚠ 未选择脚本执行'
  }
  return tc.task_name || '⚠ 未选择任务'
}
function getNodeLink(node) {
  const tc = node.task_config || {}
  if (node.task_type === 'script_execution' && tc.script_execution_id) {
    return `/script-executions/${tc.script_execution_id}`
  }
  if (tc.task_id) {
    return `/tasks/${tc.task_id}`
  }
  return null
}
function getNodePos(id) { return nodePositions[id] || { x: 100, y: 100 } }

function getNodeStatus(nodeId) {
  if (!nodeRunMap.value) return null
  const nr = nodeRunMap.value[nodeId]
  return nr ? nr.status : null
}

function autoLayout() {
  const ns = nodes.value
  if (!ns.length) return
  const serialEdges = edges.value.filter(e => (e.edge_type || 'serial') === 'serial')
  const parallelEdges = edges.value.filter(e => e.edge_type === 'parallel')

  const parallelGroups = {}
  for (const e of parallelEdges) {
    const existing = parallelGroups[e.from_node_id] || parallelGroups[e.to_node_id]
    const g = existing || new Set()
    g.add(e.from_node_id); g.add(e.to_node_id)
    for (const n of g) parallelGroups[n] = g
  }
  const groupReps = new Set()
  for (const nid of Object.keys(parallelGroups)) {
    const g = parallelGroups[nid]
    const rep = Math.min(...[...g].map(Number))
    groupReps.add(rep)
    for (const n of g) { if (Number(n) !== rep) groupReps.add(-Number(n)) }
  }

  const hasIncoming = new Set()
  for (const e of serialEdges) hasIncoming.add(e.to_node_id)
  for (const e of parallelEdges) { hasIncoming.add(e.to_node_id) }

  const visited = new Set()
  const levels = {}
  const roots = ns.filter(n => !hasIncoming.has(n.id))
  const queue = roots.map(r => ({ id: r.id, level: 0 }))
  while (queue.length) {
    const { id, level } = queue.shift()
    if (visited.has(id)) continue
    visited.add(id)
    levels[id] = level
    for (const e of serialEdges) {
      if (e.from_node_id === id && !visited.has(e.to_node_id)) queue.push({ id: e.to_node_id, level: level + 1 })
    }
    for (const e of parallelEdges) {
      if (e.from_node_id === id && !visited.has(e.to_node_id)) queue.push({ id: e.to_node_id, level: level })
    }
  }
  ns.forEach(n => { if (!(n.id in levels)) levels[n.id] = 0 })

  const levelGroups = {}
  ns.forEach(n => {
    const lv = levels[n.id]
    if (!levelGroups[lv]) levelGroups[lv] = []
    levelGroups[lv].push(n.id)
  })

  for (const lv of Object.keys(levelGroups)) {
    const group = levelGroups[lv]
    const subGroups = []
    const assigned = new Set()
    for (const nid of group) {
      if (assigned.has(nid)) continue
      const pg = parallelGroups[nid]
      if (pg) {
        const members = [...pg].filter(id => group.includes(id))
        subGroups.push(members)
        members.forEach(id => assigned.add(id))
      } else {
        subGroups.push([nid])
        assigned.add(nid)
      }
    }
    const x = CANVAS_PAD + Number(lv) * (NODE_W + 80)
    let y = CANVAS_PAD
    for (const sg of subGroups) {
      sg.forEach((nid, i) => {
        nodePositions[nid] = { x, y: y + i * (NODE_H + 20) }
      })
      y += sg.length * (NODE_H + 20) + 30
    }
  }
  updateCanvasSize()
}

function updateCanvasSize() {
  let maxX = 600, maxY = 400
  for (const n of nodes.value) {
    const p = getNodePos(n.id)
    maxX = Math.max(maxX, p.x + NODE_W + 28 + CANVAS_PAD)
    maxY = Math.max(maxY, p.y + NODE_H + CANVAS_PAD + 30)
  }
  canvasSize.w = maxX; canvasSize.h = maxY
}

function edgePath(edge) {
  const f = getNodePos(edge.from_node_id)
  const t = getNodePos(edge.to_node_id)
  const isParallel = edge.edge_type === 'parallel'
  if (isParallel) {
    const x1 = f.x + NODE_W / 2; const y1 = f.y + NODE_H
    const x2 = t.x + NODE_W / 2; const y2 = t.y
    return `M${x1},${y1} L${x2},${y2}`
  }
  const x1 = f.x + NODE_W; const y1 = f.y + NODE_H / 2
  const x2 = t.x; const y2 = t.y + NODE_H / 2
  const cx = (x1 + x2) / 2
  return `M${x1},${y1} C${cx},${y1} ${cx},${y2} ${x2},${y2}`
}

async function loadPipeline() {
  try {
    const res = await getPipeline(pipelineId.value)
    if (res.success !== false) {
      pipeline.value = res.pipeline || {}
      const newNodes = (res.nodes || []).map(n => ({ ...n, task_config: typeof n.task_config === 'string' ? JSON.parse(n.task_config) : n.task_config }))
      const newEdges = (res.edges || []).map(e => ({ ...e, edge_type: e.edge_type || 'serial' }))
      const oldIds = new Set(nodes.value.map(n => n.id))
      const newIds = new Set(newNodes.map(n => n.id))
      const needLayout = oldIds.size !== newIds.size || [...newIds].some(id => !oldIds.has(id))
      nodes.value = newNodes
      edges.value = newEdges
      if (needLayout) nextTick(() => { autoLayout(); updateCanvasSize() })
    }
  } catch {}
}

async function loadRuns() {
  try {
    const res = await getPipelineRuns(pipelineId.value, 10)
    if (res.success !== false) {
      runs.value = res.runs || []
      if (runs.value.length) {
        const latest = runs.value.find(r => r.status === 'running') || runs.value[0]
        if (!currentRun.value || currentRun.value.id !== latest.id) {
          currentRun.value = latest
          await loadRunDetail(latest.id)
        }
      }
    }
  } catch {}
}

async function loadRunDetail(runId) {
  try {
    const res = await getPipelineRun(runId)
    if (res.success !== false) {
      currentRun.value = res.run
      nodeRuns.value = res.node_runs || []
      const m = {}
      for (const nr of nodeRuns.value) m[nr.node_id] = nr
      nodeRunMap.value = m
    }
  } catch {}
}

async function handleRun(scheduledAt = null) {
  const unlinked = nodes.value.filter(n => {
    const tc = n.task_config || {}
    if (n.task_type === 'script_execution') return !tc.script_execution_id && !tc.script_id
    if (n.task_type === 'data_summary') return false
    return !tc.task_id
  })
  if (unlinked.length) {
    const msg = unlinked.map(n => n.task_type === 'script_execution' ? `${n.name}(未选择脚本执行记录)` : `${n.name}(未关联任务)`).join(', ')
    ElMessage.warning(`${unlinked.length} 个节点未完成配置: ${msg}`)
    return
  }
  runLoading.value = true
  try {
    const payload = {}
    if (scheduledAt) payload.scheduled_at = scheduledAt
    const res = await runPipeline(pipelineId.value, payload)
    if (res.success !== false) {
      ElMessage.success(scheduledAt ? `已定时到 ${scheduledAt} 执行` : '已触发运行')
      await loadRuns()
      if (runs.value.length) loadRunDetail(runs.value[0].id)
    } else {
      ElMessage.error(res.message || '运行失败')
    }
  } finally { runLoading.value = false }
}

function openSchedule() {
  const now = new Date()
  now.setMinutes(now.getMinutes() + 10)
  now.setSeconds(0)
  const pad = (n) => String(n).padStart(2, '0')
  scheduleTime.value = `${now.getFullYear()}-${pad(now.getMonth()+1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`
  scheduleVisible.value = true
}

async function handleScheduleRun() {
  if (!scheduleTime.value) return ElMessage.warning('请选择执行时间')
  scheduleVisible.value = false
  const resumableStatuses = ['paused', 'cancelled', 'failed', 'partial', 'force_stopped']
  if (currentRun.value && resumableStatuses.includes(currentRun.value.status)) {
    await handleResume(scheduleTime.value)
  } else {
    await handleRun(scheduleTime.value)
  }
}

async function handleCancel() { const res = await cancelPipeline(pipelineId.value); if (res.success !== false) { ElMessage.success('已终止'); await loadRuns(); if (currentRun.value) await loadRunDetail(currentRun.value.id) } }
async function handlePause() { const res = await pausePipeline(pipelineId.value); if (res.success !== false) { ElMessage.success('已暂停'); await loadRuns(); if (currentRun.value) await loadRunDetail(currentRun.value.id) } }
async function handleResume(scheduledAt) {
  const data = {}
  if (scheduledAt) data.scheduled_at = scheduledAt
  const res = await resumePipeline(pipelineId.value, data)
  if (res.success !== false) {
    ElMessage.success(scheduledAt ? `已定时到 ${scheduledAt} 恢复执行` : '已恢复运行')
    await loadRuns()
    if (currentRun.value) await loadRunDetail(currentRun.value.id)
  } else {
    ElMessage.error(res.message || '恢复失败')
  }
}

async function handleSave(quiet = false) {
  if (saveLoading.value) return
  saveLoading.value = true
  try {
    const data = {
      name: pipeline.value.name, description: pipeline.value.description,
      nodes: nodes.value.map(n => ({ temp_id: n.id, name: n.name, task_type: n.task_type, task_config: JSON.stringify(n.task_config || {}), timeout_seconds: n.timeout_seconds || 3600, retry_count: n.retry_count || 0, failure_strategy: n.failure_strategy || 'abort' })),
      edges: edges.value.map(e => ({ from: e.from_node_id, to: e.to_node_id, edge_type: e.edge_type || 'serial' })),
    }
    const res = await updatePipeline(pipelineId.value, data)
    if (res && res.success !== false) {
      if (!quiet) {
        ElMessage.success('保存成功')
        editMode.value = false
        try { await loadPipeline() } catch (e) { console.error('[handleSave] loadPipeline failed:', e) }
      }
    } else {
      ElMessage.error('保存失败：' + (res?.message || '未知错误'))
    }
  } catch (e) {
    console.error('[handleSave] error:', e)
    ElMessage.error('保存失败：' + (e.message || '网络错误'))
  } finally {
    saveLoading.value = false
  }
}

function addNode() {
  const id = 'new_' + Date.now()
  nodes.value.push({ id, name: '新节点', task_type: 'fio_test', task_config: {}, timeout_seconds: 3600, retry_count: 0, failure_strategy: 'abort' })
  autoLayout()
}

function addParallelNode(parentId) {
  const id = 'new_' + Date.now()
  const parent = nodes.value.find(n => n.id === parentId)
  nodes.value.push({ id, name: '新节点', task_type: parent?.task_type || 'fio_test', task_config: {}, timeout_seconds: 3600, retry_count: 0, failure_strategy: 'abort' })
  edges.value.push({ from_node_id: parentId, to_node_id: id, edge_type: 'parallel', parallel_mode: 'all' })
  nextTick(() => autoLayout())
}

function addSerialNode(parentId) {
  const id = 'new_' + Date.now()
  const parent = nodes.value.find(n => n.id === parentId)
  nodes.value.push({ id, name: '新节点', task_type: parent?.task_type || 'fio_test', task_config: {}, timeout_seconds: 3600, retry_count: 0, failure_strategy: 'abort' })
  edges.value.push({ from_node_id: parentId, to_node_id: id, edge_type: 'serial' })
  nextTick(() => autoLayout())
}

function addSerialEdge(fromId, toId) {
  const exists = edges.value.some(e => e.from_node_id === fromId && e.to_node_id === toId)
  if (!exists && fromId !== toId) edges.value.push({ from_node_id: fromId, to_node_id: toId, edge_type: 'serial' })
}

function removeNode(id) { nodes.value = nodes.value.filter(n => n.id !== id); edges.value = edges.value.filter(e => e.from_node_id !== id && e.to_node_id !== id); delete nodePositions[id]; if (selectedNodeId.value === id) selectedNodeId.value = null; updateCanvasSize() }
function removeEdge(idx) { edges.value.splice(idx, 1) }

function openNodeConfig(id) {
  const n = nodes.value.find(n => n.id === id)
  if (!n) return
  configNode.value = { ...n, task_config: { ...(n.task_config || {}) } }
  configWorkspaceId.value = n.task_config?.workspace_id || 0
  configTaskId.value = n.task_config?.task_id || null
  const tc = n.task_config || {}
  if (n.task_type === 'script_execution') {
    isOldFormat.value = !tc.script_execution_id && !!tc.script_id
    configScriptExecutionId.value = tc.script_execution_id || null
    configScriptId.value = null
    configScriptVersion.value = null
    configInputValues.value = {}
    configNodeIds.value = []
    configUploadFio.value = false
    configExecutionMode.value = 'parallel'
    selectedExecutionDetail.value = null
  } else {
    configScriptId.value = null
    configScriptVersion.value = null
    configInputValues.value = {}
    configNodeIds.value = []
    configUploadFio.value = false
    configExecutionMode.value = 'parallel'
    isOldFormat.value = false
    configScriptExecutionId.value = null
    selectedExecutionDetail.value = null
  }
  configVisible.value = true
  loadWorkspaces(); loadWorkspaceTasks(configWorkspaceId.value)
  if (n.task_type === 'script_execution') {
    loadScriptExecutions()
    if (tc.script_execution_id) onConfigScriptExecutionChange(tc.script_execution_id)
  }
}

async function loadWorkspaces() { wsLoading.value = true; try { const res = await getWorkspaces(); workspaces.value = Array.isArray(res.workspaces || res.data || res) ? (res.workspaces || res.data || res) : [] } catch { workspaces.value = [] } finally { wsLoading.value = false } }
async function loadWorkspaceTasks(wsId, keyword) { tasksLoading.value = true; try { const params = { per_page: 200 }; if (wsId && wsId !== 0) params.workspace_id = wsId; if (keyword) params.keyword = keyword; const res = await getAllTasks(params); allTasks.value = Array.isArray(res.tasks || res.data || []) ? (res.tasks || res.data || []) : [] } catch { allTasks.value = [] } finally { tasksLoading.value = false } }
function onConfigWorkspaceChange(wsId) { configTaskId.value = null; allTasks.value = []; loadWorkspaceTasks(wsId); if (configNode.value?.task_type === 'script_execution') { configScriptId.value = null; loadWorkspaceScripts(wsId) } }
function onConfigTaskChange(taskId) { if (!taskId) return; const task = allTasks.value.find(t => t.id === taskId); if (!task) return; configNode.value.name = configNode.value.name === '新节点' ? task.name : configNode.value.name; const tc = configNode.value.task_config || {}; tc.task_id = taskId; tc.task_name = task.name; tc.workspace_id = configWorkspaceId.value; if (task.scenario_id) tc.scenario_id = task.scenario_id; configNode.value.task_config = tc }

async function loadWorkspaceScripts(wsId, keyword) {
  scriptsLoading.value = true
  try {
    const params = { per_page: 200 }
    if (wsId && wsId !== 0) params.workspace_id = wsId
    if (keyword) params.keyword = keyword
    const res = await getPipelineScripts(params)
    allScripts.value = res.scripts || res.data || []
  } catch { allScripts.value = [] }
  finally { scriptsLoading.value = false }
}

async function onConfigScriptChange(scriptId) {
  if (!scriptId) { scriptVersions.value = []; scriptParams.value = []; return }
  try {
    const res = await getPipelineScriptVersions(scriptId)
    const vers = res.versions || []
    scriptVersions.value = vers
    if (vers.length) {
      const latest = vers[0]
      configScriptVersion.value = latest.version
      const inputParams = latest.input_params ? (typeof latest.input_params === 'string' ? JSON.parse(latest.input_params) : latest.input_params) : []
      const existingIv = configInputValues.value || {}
      scriptParams.value = inputParams.map(p => ({ key: p.name, value: existingIv[p.name] !== undefined ? existingIv[p.name] : (p.default || '') }))
    }
  } catch { scriptVersions.value = []; scriptParams.value = [] }
}

async function loadAvailableNodes() {
  try {
    const res = await getNodes()
    availableNodes.value = res.nodes || res.data || []
  } catch { availableNodes.value = [] }
}

async function loadScriptExecutions(keyword, status) {
  scriptExecutionsLoading.value = true
  try {
    const params = { per_page: 200 }
    if (keyword) params.keyword = keyword
    if (status) params.status = status
    const res = await getPipelineScriptExecutions(params)
    scriptExecutions.value = res.executions || []
  } catch { scriptExecutions.value = [] }
  finally { scriptExecutionsLoading.value = false }
}

async function onConfigScriptExecutionChange(executionId) {
  if (!executionId) {
    selectedExecutionDetail.value = null
    return
  }
  detailLoading.value = true
  try {
    const { getExecution } = await import('@/api/custom_script')
    const res = await getExecution(executionId)
    const d = res.data || res
    selectedExecutionDetail.value = d
  } catch {
    ElMessage.warning('该脚本执行记录不存在，请重新选择')
    configScriptExecutionId.value = null
    selectedExecutionDetail.value = null
  } finally { detailLoading.value = false }
}

function onConfigTypeChange(type) {
  if (type === 'script_execution') {
    loadScriptExecutions()
    configScriptExecutionId.value = null
    selectedExecutionDetail.value = null
    isOldFormat.value = false
  }
}

async function saveNodeConfig() {
  if (!configNode.value) return
  const tc = configNode.value.task_config || {}
  if (configNode.value.task_type === 'script_execution') {
    if (!configScriptExecutionId.value) { ElMessage.warning('请选择脚本执行记录'); return }
    tc.script_execution_id = configScriptExecutionId.value
    const seItem = scriptExecutions.value.find(s => s.id === configScriptExecutionId.value)
    tc.script_execution_name = seItem?.name || ''
    delete tc.script_id; delete tc.script_version; delete tc.input_values; delete tc.node_ids; delete tc.execution_mode; delete tc.upload_fio; delete tc.script_name
    configNode.value.task_config = tc
  } else {
    tc.workspace_id = configWorkspaceId.value
    delete tc.script_id; delete tc.script_version; delete tc.input_values; delete tc.node_ids; delete tc.execution_mode; delete tc.upload_fio; delete tc.script_name; delete tc.script_execution_id; delete tc.script_execution_name
    configNode.value.task_config = tc
  }
  const idx = nodes.value.findIndex(n => n.id === configNode.value.id)
  if (idx >= 0) nodes.value[idx] = { ...configNode.value }
  configVisible.value = false
  await handleSave(true)
}

function onNodeMouseDown(e, id) {
  if (!editMode.value) return
  e.preventDefault(); e.stopPropagation()
  const pos = getNodePos(id)
  const svgEl = svgRef.value; const pt = svgEl.createSVGPoint(); pt.x = e.clientX; pt.y = e.clientY
  const svgPt = pt.matrixTransform(svgEl.getScreenCTM().inverse())
  dragOffset.x = svgPt.x - pos.x; dragOffset.y = svgPt.y - pos.y
  dragging.value = id; selectedNodeId.value = id
}

function onSvgMouseMove(e) {
  if (!dragging.value) return
  const svgEl = svgRef.value; const pt = svgEl.createSVGPoint(); pt.x = e.clientX; pt.y = e.clientY
  const svgPt = pt.matrixTransform(svgEl.getScreenCTM().inverse())
  nodePositions[dragging.value] = { x: Math.max(0, svgPt.x - dragOffset.x), y: Math.max(0, svgPt.y - dragOffset.y) }
  updateCanvasSize()
}

function onSvgMouseUp() { dragging.value = null }

function statusColor(s) { return { pending: '#c0c4cc', running: '#409eff', success: '#67c23a', failed: '#f56c6c', skipped: '#e6a23c' }[s] || '#c0c4cc' }
  function statusText(s) { return { pending: '等待', running: '运行中', success: '成功', failed: '失败', skipped: '跳过', paused: '已暂停', cancelled: '已取消', scheduled: '定时中' }[s] || s || '等待' }
function ganttBarColor(row) { return row.task_type === 'script_execution' ? '#f59e0b' : statusColor(row.status) }

const ganttRows = computed(() => {
  if (!currentRun.value || !nodeRuns.value.length) return []
  const start = currentRun.value.started_at ? new Date(currentRun.value.started_at).getTime() : Date.now()
  const end = currentRun.value.finished_at ? new Date(currentRun.value.finished_at).getTime() : Date.now()
  const totalMs = Math.max(end - start, 1)
  return nodeRuns.value.map(nr => {
    const ns = nr.started_at ? new Date(nr.started_at).getTime() : null
    const ne = nr.finished_at ? new Date(nr.finished_at).getTime() : (nr.status === 'running' ? Date.now() : null)
    return { ...nr, left: ns ? ((ns - start) / totalMs * 100) : 0, width: ns && ne ? Math.max(((ne - ns) / totalMs * 100), 1) : 0 }
  })
})

function startPolling() {
  if (pollTimer) return
  pollTimer = setInterval(() => {
    if (currentRun.value && currentRun.value.status === 'running') {
      loadRunDetail(currentRun.value.id)
      if (!editMode.value) loadPipeline()
    }
  }, 5000)
}

onMounted(async () => {
  loading.value = true
  try {
    const res = await getPipeline(pipelineId.value)
    if (res.success !== false) {
      pipeline.value = res.pipeline || {}
      nodes.value = (res.nodes || []).map(n => ({ ...n, task_config: typeof n.task_config === 'string' ? JSON.parse(n.task_config) : n.task_config }))
      edges.value = (res.edges || []).map(e => ({ ...e, edge_type: e.edge_type || 'serial', parallel_mode: e.parallel_mode || 'all' }))
      nextTick(() => { autoLayout(); updateCanvasSize() })
    }
  } finally { loading.value = false }
  await loadRuns()
  if (runs.value.length) { const latest = runs.value.find(r => r.status === 'running') || runs.value[0]; currentRun.value = latest; await loadRunDetail(latest.id); if (latest.status === 'running') activeTab.value = 'gantt' }
  startPolling()
})
onUnmounted(() => { if (pollTimer) clearInterval(pollTimer) })
</script>

<template>
  <div v-loading="loading">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">
      <div>
        <h2 style="margin:0;font-size:18px">{{ pipeline.name || '流水线' }}</h2>
        <span style="color:#909399;font-size:13px">{{ pipeline.description }}</span>
      </div>
      <div style="display:flex;gap:8px">
        <el-button v-if="!editMode" type="primary" size="small" @click="editMode = true">编辑</el-button>
        <template v-else>
          <el-button size="small" @click="editMode = false; loadPipeline()">取消</el-button>
          <el-button type="success" size="small" @click="handleSave" :loading="saveLoading">保存</el-button>
        </template>
        <el-button v-if="!currentRun || currentRun?.status === 'success' || currentRun?.status === 'scheduled'" type="success" size="small" @click="handleRun()" :loading="runLoading" :disabled="editMode">运行</el-button>
        <el-button v-if="!currentRun || ['success','failed','cancelled','partial','force_stopped','paused','scheduled'].includes(currentRun?.status)" size="small" @click="openSchedule" :disabled="editMode">定时执行</el-button>
        <el-button v-if="currentRun?.status === 'running' || currentRun?.status === 'pausing' || currentRun?.status === 'scheduled'" type="danger" size="small" @click="handleCancel">终止</el-button>
        <el-button v-if="currentRun?.status === 'running' || currentRun?.status === 'pausing'" type="warning" size="small" @click="handlePause">暂停</el-button>
        <el-button v-if="['paused','cancelled','failed','partial','force_stopped'].includes(currentRun?.status)" type="success" size="small" @click="handleResume">继续运行</el-button>
      </div>
    </div>

    <el-card>
      <el-tabs v-model="activeTab">
        <el-tab-pane label="DAG 编排" name="graph">
          <div v-if="editMode" style="margin-bottom:12px;display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <el-button size="small" type="primary" @click="addNode">+ 添加节点</el-button>
            <span style="color:#909399;font-size:12px">
              箭头线=串行(先后执行) · 无箭头线=并行(同时执行) · 节点右侧 + 添加串行节点 · 节点下方 + 添加并行节点 · 双击编辑 · 拖拽移动
            </span>
          </div>

          <div style="border:1px solid #e4e7ed;border-radius:8px;overflow:auto;background:#fafbfc">
            <svg ref="svgRef" :width="canvasSize.w" :height="canvasSize.h"
                 @mousemove="onSvgMouseMove" @mouseup="onSvgMouseUp" @mouseleave="onSvgMouseUp"
                 style="display:block;cursor:default">
              <defs>
                <marker id="arrowhead" markerWidth="10" markerHeight="7" refX="10" refY="3.5" orient="auto">
                  <polygon points="0 0, 10 3.5, 0 7" fill="#606266" />
                </marker>
                <filter id="shadow" x="-4%" y="-4%" width="108%" height="116%">
                  <feDropShadow dx="0" dy="2" stdDeviation="3" flood-opacity="0.08" />
                </filter>
              </defs>

              <g v-for="(edge, idx) in edges" :key="'e-' + edge.from_node_id + '-' + edge.to_node_id">
                <path :d="edgePath(edge)" fill="none"
                      :stroke="edge.edge_type === 'parallel' ? '#67c23a' : '#606266'"
                      :stroke-width="edge.edge_type === 'parallel' ? 2 : 2"
                      :stroke-dasharray="edge.edge_type === 'parallel' ? '6,4' : 'none'"
                      :marker-end="edge.edge_type === 'serial' ? 'url(#arrowhead)' : 'none'" />
                <path v-if="editMode" :d="edgePath(edge)" fill="none" stroke="transparent"
                      stroke-width="14" style="cursor:pointer"
                      @click.stop="removeEdge(idx)" />
              </g>

              <g v-for="node in nodes" :key="node.id"
                 :transform="`translate(${getNodePos(node.id).x}, ${getNodePos(node.id).y})`"
                 @mousedown="onNodeMouseDown($event, node.id)"
                 @dblclick.stop="openNodeConfig(node.id)"
                 :style="{cursor: editMode ? 'grab' : 'default'}">

                <rect :width="NODE_W" :height="NODE_H" rx="10" ry="10"
                      :fill="selectedNodeId === node.id ? '#ecf5ff' : '#fff'"
                      :stroke="selectedNodeId === node.id ? '#409eff' : ts(node.task_type).color"
                      stroke-width="2" filter="url(#shadow)" />
                <rect :width="5" :height="NODE_H - 20" x="4" :y="10" rx="2.5"
                      :fill="ts(node.task_type).color" />

                <text :x="18" :y="24" font-size="13" font-weight="600" fill="#303133" style="pointer-events:none">{{ node.name }}</text>
                <a v-if="!editMode && getNodeLink(node)" :href="getNodeLink(node)" target="_blank"
                   style="cursor:pointer;text-decoration:none">
                  <text :x="18" :y="44" font-size="11" fill="#409eff"
                        style="pointer-events:auto;cursor:pointer">{{ getNodeConfigLabel(node) }}</text>
                </a>
                <text v-else :x="18" :y="44" font-size="11"
                      :fill="node.task_config?.task_id || node.task_config?.script_execution_id ? '#909399' : '#f56c6c'"
                      style="pointer-events:none">{{ getNodeConfigLabel(node) }}</text>

                <g v-if="getNodeStatus(node.id) === 'running'" style="pointer-events:none">
                  <circle :cx="NODE_W - 22" :cy="16" r="8" fill="none" stroke="#409eff" stroke-width="2" stroke-dasharray="12,8" stroke-linecap="round">
                    <animateTransform attributeName="transform" type="rotate" from="0 158 16" to="360 158 16" dur="1s" repeatCount="indefinite" />
                  </circle>
                </g>
                <g v-else-if="getNodeStatus(node.id) === 'success'" style="pointer-events:none">
                  <circle :cx="NODE_W - 22" :cy="16" r="8" fill="#67c23a" opacity="0.15" />
                  <text :x="NODE_W - 22" :y="20" font-size="12" fill="#67c23a" text-anchor="middle">✓</text>
                </g>
                <g v-else-if="getNodeStatus(node.id) === 'failed'" style="pointer-events:none">
                  <circle :cx="NODE_W - 22" :cy="16" r="8" fill="#f56c6c" opacity="0.15" />
                  <text :x="NODE_W - 22" :y="20" font-size="12" fill="#f56c6c" text-anchor="middle">✕</text>
                </g>

                <g v-if="editMode" @mousedown.stop @click.stop="removeNode(node.id)" style="cursor:pointer">
                  <circle :cx="NODE_W - 6" :cy="8" r="9" fill="#f56c6c" opacity="0.9" />
                  <text :x="NODE_W - 6" :y="12" font-size="13" fill="#fff" font-weight="bold" text-anchor="middle" style="pointer-events:none">✕</text>
                </g>

                <g v-if="editMode" @mousedown.stop @click.stop="addSerialNode(node.id)" style="cursor:pointer">
                  <circle :cx="NODE_W + 16" :cy="NODE_H / 2" r="12" fill="#409eff" opacity="0.9" />
                  <text :x="NODE_W + 16" :y="NODE_H / 2 + 4.5" font-size="16" fill="#fff" font-weight="bold" text-anchor="middle" style="pointer-events:none">+</text>
                </g>

                <g v-if="editMode" @mousedown.stop @click.stop="addParallelNode(node.id)" style="cursor:pointer">
                  <circle :cx="NODE_W / 2" :cy="NODE_H + 16" r="12" fill="#67c23a" opacity="0.9" />
                  <text :x="NODE_W / 2" :y="NODE_H + 20.5" font-size="16" fill="#fff" font-weight="bold" text-anchor="middle" style="pointer-events:none">+</text>
                </g>
              </g>
            </svg>
          </div>

          <div v-if="edges.length" style="margin-top:10px;padding:10px 12px;background:#f5f7fa;border-radius:6px;font-size:13px;color:#606266">
            <span v-for="(edge, i) in edges" :key="'d-'+i">
              <template v-if="edge.edge_type === 'serial'">
                <b>{{ nodes.find(n => n.id === edge.from_node_id)?.name || '?' }}</b>
                <span style="color:#606266"> → </span>
                <b>{{ nodes.find(n => n.id === edge.to_node_id)?.name || '?' }}</b>
                <span style="color:#909399;font-size:12px">(串行)</span>
              </template>
              <template v-else>
                <b>{{ nodes.find(n => n.id === edge.from_node_id)?.name || '?' }}</b>
                <span style="color:#67c23a"> ║ </span>
                <b>{{ nodes.find(n => n.id === edge.to_node_id)?.name || '?' }}</b>
                <template v-if="editMode">
                  <el-select v-model="edge.parallel_mode" size="small" style="width:110px;margin-left:4px">
                    <el-option value="all" label="全部完成" />
                    <el-option value="race" label="任一完成" />
                  </el-select>
                </template>
                <template v-else>
                  <span style="color:#909399;font-size:12px">(并行{{ edge.parallel_mode === 'race' ? '·任一完成' : '' }})</span>
                </template>
              </template>
              <span v-if="i < edges.length - 1" style="margin:0 8px">·</span>
            </span>
          </div>

          <el-dialog v-model="configVisible" title="节点配置" width="560px" destroy-on-close>
            <el-form v-if="configNode" label-width="80px" size="default">
              <el-form-item label="节点名称"><el-input v-model="configNode.name" /></el-form-item>
              <el-form-item label="任务类型">
                <el-select v-model="configNode.task_type" style="width:100%" @change="onConfigTypeChange">
                  <el-option v-for="t in TASK_TYPES" :key="t.value" :value="t.value" :label="t.label" />
                </el-select>
              </el-form-item>

              <!-- 脚本执行：选择已有脚本执行记录 -->
              <template v-if="configNode.task_type === 'script_execution'">
                <el-alert v-if="isOldFormat" type="warning" :closable="false" style="margin-bottom:12px">
                  该节点使用旧配置格式，请重新选择脚本执行记录
                </el-alert>
                <el-divider content-position="left" style="margin:12px 0">选择脚本执行记录</el-divider>
                <el-form-item label="执行记录">
                  <el-select v-model="configScriptExecutionId" placeholder="搜索或选择脚本执行记录" :loading="scriptExecutionsLoading" clearable filterable style="width:100%" @change="onConfigScriptExecutionChange">
                    <el-option v-for="se in scriptExecutions" :key="se.id" :value="se.id" :label="se.name">
                      <span style="display:flex;justify-content:space-between;align-items:center">
                        <span>{{ se.name }}</span>
                        <el-tag size="small" :type="se.status==='completed'?'success':se.status==='failed'?'danger':'info'" style="margin-left:8px">
                          {{ se.status }}
                        </el-tag>
                      </span>
                    </el-option>
                  </el-select>
                </el-form-item>
                <template v-if="selectedExecutionDetail">
                  <el-divider content-position="left" style="margin:12px 0">配置详情（只读）</el-divider>
                  <div style="padding:8px 12px;background:#f5f7fa;border-radius:6px;font-size:13px;color:#606266">
                    <div style="margin-bottom:6px"><b>脚本名称：</b>{{ selectedExecutionDetail.script_name || '-' }}</div>
                    <div style="margin-bottom:6px"><b>版本：</b>{{ selectedExecutionDetail.script_version || '-' }}</div>
                    <div style="margin-bottom:6px"><b>目标节点：</b>{{ (selectedExecutionDetail.nodes || []).map(n => n.node_name || 'Node#'+n.node_id).join('、') || '-' }}</div>
                    <div style="margin-bottom:6px"><b>执行模式：</b>{{ selectedExecutionDetail.execution_mode === 'serial' ? '串行' : '并行' }}</div>
                    <div style="margin-bottom:6px"><b>上传FIO：</b>{{ selectedExecutionDetail.upload_fio ? '是' : '否' }}</div>
                    <div style="margin-bottom:6px"><b>输入参数：</b>
                      <template v-if="selectedExecutionDetail.input_values && Object.keys(selectedExecutionDetail.input_values).length">
                        <span v-for="(v, k) in selectedExecutionDetail.input_values" :key="k" style="margin-right:8px">{{ k }}={{ v }}</span>
                      </template>
                      <template v-else>无输入参数</template>
                    </div>
                    <div>
                      <router-link :to="'/script-executions/' + configScriptExecutionId" target="_blank" style="color:#409eff;font-size:12px">查看执行详情 →</router-link>
                    </div>
                  </div>
                </template>
              </template>

              <!-- 非脚本执行：关联任务 -->
              <template v-else>
                <el-divider content-position="left" style="margin:12px 0">关联任务</el-divider>
                <el-form-item label="选择空间">
                  <el-select v-model="configWorkspaceId" placeholder="全部空间" :loading="wsLoading" clearable style="width:100%" @change="onConfigWorkspaceChange">
                    <el-option :value="0" label="全部空间"><span style="color:#409eff;font-weight:600">📋 全部空间</span></el-option>
                    <el-option v-for="ws in workspaces" :key="ws.id" :value="ws.id" :label="ws.name">
                      <span style="display:flex;justify-content:space-between"><span>{{ ws.name }}</span><span style="color:#909399;font-size:12px">{{ ws.task_count || 0 }}个</span></span>
                    </el-option>
                  </el-select>
                </el-form-item>
                <el-form-item label="选择任务">
                  <el-select v-model="configTaskId" placeholder="搜索或选择任务" :loading="tasksLoading" clearable filterable remote :remote-method="(kw) => loadWorkspaceTasks(configWorkspaceId, kw)" style="width:100%" @change="onConfigTaskChange">
                    <el-option v-for="t in allTasks" :key="t.id" :value="t.id" :label="t.name">
                      <span style="display:flex;justify-content:space-between;align-items:center">
                        <span>{{ t.name }}</span>
                        <el-tag size="small" :type="t.status==='completed'?'success':t.status==='failed'?'danger':'info'" style="margin-left:8px">{{ t.status }}</el-tag>
                      </span>
                    </el-option>
                  </el-select>
                </el-form-item>
                <div v-if="configNode.task_config?.task_name" style="margin:-8px 0 12px 80px;padding:8px 12px;background:#f0f9eb;border-radius:4px;font-size:13px;color:#67c23a">
                  已关联: {{ configNode.task_config.task_name }}
                </div>
              </template>

              <el-divider style="margin:12px 0" />
              <el-form-item label="失败策略"><el-select v-model="configNode.failure_strategy" style="width:100%"><el-option v-for="s in FAILURE_STRATEGIES" :key="s.value" :value="s.value" :label="s.label" /></el-select></el-form-item>
              <el-form-item label="超时(秒)"><el-input-number v-model="configNode.timeout_seconds" :min="60" :step="300" style="width:100%" /></el-form-item>
              <el-form-item label="重试次数"><el-input-number v-model="configNode.retry_count" :min="0" :max="5" style="width:100%" /></el-form-item>
            </el-form>
            <template #footer>
              <el-button @click="configVisible = false">取消</el-button>
              <el-button type="primary" @click="saveNodeConfig">确定</el-button>
            </template>
          </el-dialog>
        </el-tab-pane>

        <el-tab-pane label="运行甘特图" name="gantt">
          <div v-if="!currentRun" style="text-align:center;padding:40px;color:#909399">暂无运行记录，请点击"运行"触发</div>
          <template v-else>
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">
              <div>
                <el-tag :type="currentRun.status === 'success' ? 'success' : currentRun.status === 'failed' ? 'danger' : currentRun.status === 'running' ? '' : currentRun.status === 'paused' ? 'warning' : 'info'" size="small">{{ currentRun.status }}</el-tag>
                <span style="margin-left:8px;color:#909399;font-size:13px">{{ currentRun.started_at || '-' }} → {{ currentRun.finished_at || '进行中' }}</span>
              </div>
              <el-select v-model="currentRun.id" size="small" style="width:200px" @change="loadRunDetail">
                <el-option v-for="r in runs" :key="r.id" :value="r.id" :label="`Run #${r.id} - ${r.status}`" />
              </el-select>
            </div>
            <div style="position:relative;background:#fafafa;border-radius:6px;padding:8px 0">
              <div v-for="row in ganttRows" :key="row.id" style="display:flex;align-items:center;padding:4px 12px;gap:8px">
                <div style="width:140px;flex-shrink:0;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{{ row.node_name || `Node #${row.node_id}` }}</div>
                <div style="flex:1;position:relative;height:28px;background:#f0f0f0;border-radius:4px">
                  <div :style="{ position: 'absolute', left: row.left + '%', width: Math.max(row.width, 1) + '%', top: '2px', height: '24px', borderRadius: '4px', background: ganttBarColor(row), transition: 'all 0.3s' }" />
                </div>
                <el-tag :type="row.status === 'success' ? 'success' : row.status === 'failed' ? 'danger' : row.status === 'running' ? '' : 'info'" size="small" style="width:60px;text-align:center">{{ statusText(row.status) }}</el-tag>
                <router-link v-if="row.script_execution_id" :to="'/script-executions/' + row.script_execution_id" style="font-size:12px;color:#409eff">查看执行</router-link>
              </div>
            </div>
          </template>
        </el-tab-pane>

        <el-tab-pane label="历史记录" name="history">
          <el-table :data="runs" stripe size="small">
            <el-table-column prop="id" label="Run ID" width="80" />
            <el-table-column prop="trigger_type" label="触发方式" width="100" />
            <el-table-column prop="status" label="状态" width="100"><template #default="{ row }"><el-tag :type="row.status === 'success' ? 'success' : row.status === 'failed' ? 'danger' : 'info'" size="small">{{ row.status }}</el-tag></template></el-table-column>
            <el-table-column prop="started_at" label="开始时间" width="160" />
            <el-table-column prop="finished_at" label="结束时间" width="160" />
            <el-table-column label="操作" width="80"><template #default="{ row }"><el-button size="small" text @click="loadRunDetail(row.id); activeTab = 'gantt'">查看</el-button></template></el-table-column>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <el-dialog v-model="scheduleVisible" title="定时执行" width="420px">
      <el-form label-width="100px">
        <el-form-item label="执行时间">
          <el-date-picker v-model="scheduleTime" type="datetime" placeholder="选择执行时间" format="YYYY-MM-DD HH:mm:ss" value-format="YYYY-MM-DD HH:mm:ss" style="width:100%" :clearable="false" />
          <div style="font-size:12px;color:#909399;margin-top:4px">流水线将在指定时间自动开始执行</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="scheduleVisible = false">取消</el-button>
        <el-button type="primary" @click="handleScheduleRun">确定</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
svg text { user-select: none; }
svg a:hover text { text-decoration: underline; }
</style>
