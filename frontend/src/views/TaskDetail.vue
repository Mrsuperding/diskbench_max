<script setup>
import { ref, onMounted, onUnmounted, computed, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import * as echarts from 'echarts/core'
import { LineChart, BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent, DataZoomComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, LegendComponent, DataZoomComponent, CanvasRenderer])
import api from '@/api'
import * as XLSX from 'xlsx'
import { cancelTask, deleteTask, retryFailed, exportTask, cloneTask, startTask, pauseTask, resumeTask, forceStopTask, getTaskNodes, addTaskNode, updateTaskNode, deleteTaskNode } from '@/api/task'
import { getWorkspaces } from '@/api/workspace'

const route = useRoute()
const router = useRouter()
const taskId = computed(() => {
  const id = parseInt(route.params.id)
  if (isNaN(id)) { router.replace('/tasks') }
  return id
})

const task = ref({ id: 0, name: '', status: '' })
const scheduledAtLocal = ref(null)
const subTasks = ref([])
const taskScenariosList = ref([])
const workspaces = ref([])
const loading = ref(true)
const activeTab = ref('detail')
let pollTimer = null

const latChartRef = ref(null)
const iopsBwChartRef = ref(null)
let latChart = null
let iopsBwChart = null
let zoomDebounceTimer = null
let pendingAbortController = null

const latencyData = ref([])
const latencyLoading = ref(false)
const chartIoModelKey = ref(null)
const totalSeconds = ref(0)
const zoomStartSecond = ref(null)
const zoomEndSecond = ref(null)
const lastRequestStart = ref(null)
const lastRequestEnd = ref(null)
const matrixData = ref(null)
const logsData = ref(null)
const logsLoading = ref(false)
const logsAutoRefresh = ref(false)
let logsTimer = null

const editingName = ref(false)
const nameInput = ref('')
const editDialogVisible = ref(false)
const editRow = ref(null)
const scenarioEditVisible = ref(false)
const scenarioEditForm = ref({
  scenario_name: '', scenario_id: 0,
  tool: 'fio', bs: '', rw: '', iodepth: '', numjobs: 1,
  readpct: 70, size: '', offset: '', rampTime: 0, runtime: 60,
  direct: true, time_based: true, extra_opts: '',
})
const scenarioEditPreview = ref([])
const perfAggregatedOn = ref(true) // sortable v2: compare=percent, detail=value
const expandedScenarios = ref([])
const jitterNodeFilter = ref([])
const jitterDeviceFilter = ref([])
const jitterScenarioFilter = ref('')
const addScenarioVisible = ref(false)
const addScenarioKeyword = ref('')
const addScenarioResults = ref([])
const addScenarioLoading = ref(false)

const compareVisible = ref(false)
const baselineTaskId = ref(null)
const baselineTasks = ref([])
const compareData = ref(null)
const compareLoading = ref(false)

// 基线性能对比
const blCompareVisible = ref(false)
const blCompareLoading = ref(false)
const blCompareData = ref(null)
const blVersions = ref([])
const blSelectedCategory = ref('')
const blSelectedVersionId = ref(null)
const blSelectedEnvId = ref(null)
const blSelectedPerfLevel = ref('')
const blEnvOptions = ref([])
const blPerfLevelOptions = ref([])

// 设为基线对话框
const baselineDialogVisible = ref(false)
const baselineCategories = ref([])
const baselineVersions = ref([])
const baselineEnvironments = ref([])
const blDlgCategory = ref('')
const blDlgVersion = ref('')
const blDlgEnvName = ref('')
const blDlgDescription = ref('')
const blDlgEntries = ref([])
const blDlgLoading = ref(false)
const blDlgSaving = ref(false)

// 环境配置
const envForm = ref({ version: '', cluster_info: '', pool_config: '', notes: '' })
const envLoading = ref(false)

async function loadBaselineTasks() {
  try {
    const res = await api.get('/api/tasks?per_page=100')
    if (res.success) baselineTasks.value = (res.tasks || []).filter(t => ['completed', 'partial_failed'].includes(t.status) && t.id !== taskId.value)
  } catch { /* silent */ }
}

async function loadCompareData() {
  if (!baselineTaskId.value) return
  compareLoading.value = true
  try {
    const res = await api.get(`/api/tasks/${taskId.value}/compare/${baselineTaskId.value}`)
    if (res.success) compareData.value = res
    else ElMessage.error(res.message || '对比失败')
  } catch (e) { ElMessage.error(e.message) } finally { compareLoading.value = false }
}

async function loadBaselineCompareVersions() {
  try {
    const res = await api.get('/api/baseline-compare/versions')
    if (res.success) blVersions.value = res.categories || []
  } catch { /* silent */ }
}

function onBlCategoryChange() {
  blSelectedVersionId.value = null
  blSelectedEnvId.value = null
  blSelectedPerfLevel.value = ''
  blEnvOptions.value = []
  blPerfLevelOptions.value = []
}

async function onBlVersionChange() {
  blSelectedEnvId.value = null
  blSelectedPerfLevel.value = ''
  blPerfLevelOptions.value = []
  if (!blSelectedVersionId.value) { blEnvOptions.value = []; return }
  const category = blVersions.value.find(c => c.versions.some(v => v.id === blSelectedVersionId.value))
  const version = category?.versions?.find(v => v.id === blSelectedVersionId.value)
  if (!version) return
  const envs = version.environments || []
  blEnvOptions.value = envs
  if (envs.length > 0) {
    blSelectedEnvId.value = envs[0].id
    blPerfLevelOptions.value = envs[0].perf_levels?.filter(p => p) || version.perf_levels?.filter(p => p) || []
  } else {
    blPerfLevelOptions.value = version.perf_levels?.filter(p => p) || []
  }
}

function onBlEnvChange() {
  blSelectedPerfLevel.value = ''
  const env = blEnvOptions.value.find(e => e.id === blSelectedEnvId.value)
  if (env) {
    blPerfLevelOptions.value = env.perf_levels?.filter(p => p) || []
  } else {
    const category = blVersions.value.find(c => c.versions.some(v => v.id === blSelectedVersionId.value))
    const version = category?.versions?.find(v => v.id === blSelectedVersionId.value)
    blPerfLevelOptions.value = version?.perf_levels?.filter(p => p) || []
  }
}

async function loadBaselineCompareResult() {
  if (!blSelectedEnvId.value || !blSelectedPerfLevel.value) {
    ElMessage.warning('请选择版本和对比维度')
    return
  }
  blCompareLoading.value = true
  try {
    const res = await api.get('/api/baseline-compare', {
      params: { task_id: taskId.value, baseline_env_id: blSelectedEnvId.value, perf_level: blSelectedPerfLevel.value }
    })
    if (res.success) blCompareData.value = res
    else ElMessage.error(res.error || '对比失败')
  } catch (e) { ElMessage.error(e.message) } finally { blCompareLoading.value = false }
}

function blDiffColor(diff, metric) {
  if (diff == null) return '#999'
  const isLatency = ['lat_avg', 'lat_99', 'lat_999', 'lat_9999', 'lat_max'].includes(metric)
  const absDiff = Math.abs(diff)
  if (absDiff > 10) return '#f56c6c'
  if (absDiff > 5) return '#e6a23c'
  return '#67c23a'
}

function blTrendIcon(trend) {
  if (trend === 'up') return '↑'
  if (trend === 'down') return '↓'
  return '→'
}

function exportPerfExcel() {
  const data = perfAggregatedOn.value ? perfAggregated.value : perfDisplay.value
  if (!data || !data.length) { ElMessage.warning('暂无数据可导出'); return }

  const rows = data.map(row => {
    if (perfAggregatedOn.value) {
      return {
        'IO模型': row.model || '',
        '设备': row.devices || '',
        '子任务数': row.count || '',
        '开始时间': row.started_at || '',
        '结束时间': row.finished_at || '',
        'IOPS': row.iops != null ? row.iops : '',
        'BW(MiB/s)': row.bw != null ? row.bw : '',
        'Lat_Avg(us)': row.lat_avg != null ? row.lat_avg : '',
        'P99(us)': row.lat_99 != null ? row.lat_99 : '',
        'P99.9(us)': row.lat_999 != null ? row.lat_999 : '',
        'P99.99(us)': row.lat_9999 != null ? row.lat_9999 : '',
        'Max(us)': row.lat_max != null ? row.lat_max : '',
      }
    } else {
      return {
        'ID': row.id || '',
        '场景': row.scenario_name || '',
        '设备': row.device || '',
        'IO模型': ioModelName(row),
        '开始时间': row.started_at || '',
        '结束时间': row.finished_at || '',
        'IOPS': row.iops != null ? row.iops : '',
        'BW(MiB/s)': row.bw != null ? row.bw : '',
        'Lat_Avg(us)': row.lat_avg != null ? row.lat_avg : '',
        'P99(us)': row.lat_99 != null ? row.lat_99 : '',
        'P99.9(us)': row.lat_999 != null ? row.lat_999 : '',
        'P99.99(us)': row.lat_9999 != null ? row.lat_9999 : '',
        'Max(us)': row.lat_max != null ? row.lat_max : '',
      }
    }
  })

  const ws = XLSX.utils.json_to_sheet(rows)
  const wb = XLSX.utils.book_new()
  XLSX.utils.book_append_sheet(wb, ws, '性能数据')
  const fileName = `task_${taskId.value}_perf_${new Date().toISOString().slice(0,10)}.xlsx`
  XLSX.writeFile(wb, fileName)
  ElMessage.success('导出成功')
}

function exportCompareExcel() {
  if (!compareData.value || !compareData.value.compare_results?.length) {
    ElMessage.warning('暂无对比数据可导出'); return
  }
  const cd = compareData.value
  const rows = cd.compare_results.map(row => {
    const r = { 'IO模型': row.scenario || '', '子任务数': row.node_name || '' }
    for (const [label, key] of [['IOPS', 'iops'], ['BW', 'bw'], ['Lat_Avg', 'lat_avg'], ['P99', 'lat_99']]) {
      const m = row.metrics?.[key]
      r[`${label}_当前`] = m?.current ?? ''
      r[`${label}_基线`] = m?.baseline ?? ''
      r[`${label}_变化%`] = m?.change_pct ?? ''
      r[`${label}_判定`] = m?.status ?? ''
    }
    return r
  })
  const ws = XLSX.utils.json_to_sheet(rows)
  const wb = XLSX.utils.book_new()
  XLSX.utils.book_append_sheet(wb, ws, '任务间对比')
  const blName = cd.baseline_task?.name || cd.baseline_task?.id || 'baseline'
  XLSX.writeFile(wb, `task_${taskId.value}_vs_${blName}_${new Date().toISOString().slice(0,10)}.xlsx`)
  ElMessage.success('导出成功')
}

function exportBlCompareExcel() {
  if (!blCompareData.value || !blCompareData.value.data?.length) {
    ElMessage.warning('暂无基线对比数据可导出'); return
  }
  const bd = blCompareData.value
  const rows = bd.data.map(row => ({
    '测试用例': row.test_case || '',
    '匹配方式': row.match_method || '',
    'IOPS_当前': row.current?.iops ?? '',
    'IOPS_基线': row.baseline?.iops ?? '',
    'IOPS_变化%': row.diff?.iops != null ? row.diff.iops.toFixed(1) : '',
    'BW_当前': row.current?.bw ?? '',
    'BW_基线': row.baseline?.bw ?? '',
    'BW_变化%': row.diff?.bw != null ? row.diff.bw.toFixed(1) : '',
    'Lat_Avg_当前': row.current?.lat_avg ?? '',
    'Lat_Avg_基线': row.baseline?.lat_avg ?? '',
    'Lat_Avg_变化%': row.diff?.lat_avg != null ? row.diff.lat_avg.toFixed(1) : '',
    'P99_当前': row.current?.lat_99 ?? '',
    'P99_基线': row.baseline?.lat_99 ?? '',
    'P99_变化%': row.diff?.lat_99 != null ? row.diff.lat_99.toFixed(1) : '',
    '趋势': row.trend === 'up' ? '↑' : row.trend === 'down' ? '↓' : row.trend === 'stable' ? '→' : '',
    '判定': row.status === 'passed' ? '通过' : '未通过',
  }))
  const ws = XLSX.utils.json_to_sheet(rows)
  const wb = XLSX.utils.book_new()
  XLSX.utils.book_append_sheet(wb, ws, '基线性能对比')
  const blVer = bd.baseline_info?.version || 'baseline'
  XLSX.writeFile(wb, `task_${taskId.value}_blcompare_${blVer}_${new Date().toISOString().slice(0,10)}.xlsx`)
  ElMessage.success('导出成功')
}

// 设为基线 — 打开对话框
async function openBaselineDialog() {
  baselineDialogVisible.value = true
  blDlgCategory.value = ''
  blDlgVersion.value = ''
  blDlgEnvName.value = ''
  blDlgDescription.value = ''
  blDlgEntries.value = []
  baselineVersions.value = []
  baselineEnvironments.value = []
  // 加载分类列表
  try {
    const res = await api.get('/api/baseline-data/categories')
    if (res.success) baselineCategories.value = res.categories || []
  } catch (e) {
    ElMessage.error('加载分类列表失败: ' + e.message)
  }
  // 预加载性能数据条目
  loadBaselineEntries()
}

async function onBlDlgCategoryChange() {
  blDlgVersion.value = ''
  blDlgEnvName.value = ''
  baselineEnvironments.value = []
  if (!blDlgCategory.value) { baselineVersions.value = []; return }
  try {
    const cat = baselineCategories.value.find(c => c.name === blDlgCategory.value)
    if (cat) {
      const res = await api.get('/api/baseline-data/versions', { params: { category_id: cat.id } })
      if (res.success) baselineVersions.value = res.versions || []
    }
  } catch (e) {
    ElMessage.error('加载版本列表失败: ' + e.message)
  }
}

async function onBlDlgVersionChange() {
  blDlgEnvName.value = ''
  if (!blDlgVersion.value) { baselineEnvironments.value = []; return }
  try {
    const ver = baselineVersions.value.find(v => v.version === blDlgVersion.value)
    if (ver) {
      const res = await api.get('/api/baseline-data/environments', { params: { version_id: ver.id } })
      if (res.success) baselineEnvironments.value = res.environments || []
    }
  } catch (e) {
    ElMessage.error('加载环境列表失败: ' + e.message)
  }
}

async function loadBaselineEntries() {
  blDlgLoading.value = true
  try {
    const res = await api.get('/api/baseline-data/extract-entries', { params: { task_id: taskId.value, granularity: 'subtask_detail' } })
    if (res.success) {
      blDlgEntries.value = res.entries || []
      if (!blDlgEntries.value.length) {
        ElMessage.warning('当前任务没有已完成的性能数据，无法录入基线')
      }
    } else {
      blDlgEntries.value = []
      ElMessage.error(res.error || '提取性能数据失败')
    }
  } catch (e) {
    blDlgEntries.value = []
    ElMessage.error('提取性能数据失败: ' + e.message)
  } finally { blDlgLoading.value = false }
}

async function confirmSetBaseline() {
  if (!blDlgCategory.value) { ElMessage.warning('请选择分类'); return }
  if (!blDlgVersion.value) { ElMessage.warning('请选择版本'); return }
  if (!blDlgEnvName.value) { ElMessage.warning('请选择环境'); return }
  blDlgSaving.value = true
  try {
    const res = await api.post(`/api/tasks/${taskId.value}/set_baseline`, {
      category: blDlgCategory.value,
      version: blDlgVersion.value,
      env_name: blDlgEnvName.value,
      description: blDlgDescription.value,
    })
    if (res.success) {
      ElMessage.success(res.message || '基线录入成功')
      baselineDialogVisible.value = false
    } else {
      ElMessage.error(res.message || '设置失败')
    }
  } catch (e) { ElMessage.error(e.message) }
  finally { blDlgSaving.value = false }
}

// 一键创建失败场景重测任务
const failedCompareCreating = ref(false)
async function createTaskFromFailedCompare() {
  if (!baselineTaskId.value) {
    ElMessage.warning('请先选择基线任务'); return
  }

  // 调用子任务级别对比 API，获取每个子任务的 lat_avg 变化
  let subtaskCompare
  try {
    const res = await api.get(`/api/tasks/${taskId.value}/compare_subtasks/${baselineTaskId.value}`)
    if (!res.success) { ElMessage.error(res.message || '对比失败'); return }
    subtaskCompare = res
  } catch (e) { ElMessage.error('获取子任务对比数据失败: ' + e.message); return }

  // 筛选 lat_avg 增加 >10% 的子任务（status 为 FAIL）
  const failedSubs = subtaskCompare.compare_results.filter(r => r.status === 'FAIL')

  if (!failedSubs.length) {
    ElMessage.success('所有子任务平均时延均未下降超过阈值，无需重测'); return
  }

  // 按 (node_id, device, rw, rwmixread) 分组，bs 和 iodepth 都合并为逗号分隔
  // 同一个 rw 模式在同一节点+设备上只需一个场景，bs×iodepth 展开为多个子任务
  const groupMap = new Map()
  for (const s of failedSubs) {
    const key = `${s.node_id}|${s.device}|${s.fio_rw}|${s.rwmixread || ''}`
    if (!groupMap.has(key)) {
      groupMap.set(key, { ...s, fio_bs_list: [], fio_iodepth_list: [] })
    }
    const g = groupMap.get(key)
    if (!g.fio_bs_list.includes(s.fio_bs)) g.fio_bs_list.push(s.fio_bs)
    if (!g.fio_iodepth_list.includes(s.fio_iodepth)) g.fio_iodepth_list.push(s.fio_iodepth)
  }

  const uniqueGroups = Array.from(groupMap.values())

  // 构建 advanced 模式的 sub_tasks 数组，不传 scenario_id（独立子任务，不关联原始场景）
  const subTasksPayload = uniqueGroups.map(g => ({
    node_id: g.node_id,
    device: g.device,
    fio_bs: g.fio_bs_list.join(','),
    fio_rw: g.fio_rw,
    fio_iodepth: g.fio_iodepth_list.join(','),
    rwmixread: g.rwmixread,
    runtime: task.value?.runtime || 60,
  }))

  const nodeSet = new Set(uniqueGroups.map(s => s.node_id))
  const deviceSet = new Set(uniqueGroups.map(s => `${s.node_id}:${s.device}`))

  try {
    await ElMessageBox.confirm(
      `平均时延增加 >10% 的子任务：${failedSubs.length} 个\n` +
      `合并为场景数：${uniqueGroups.length} 个（按读写模式+队列深度合并bs）\n` +
      `涉及节点：${nodeSet.size} 个，设备：${deviceSet.size} 个\n` +
      `是否创建重测任务？`,
      '创建重测任务',
      { confirmButtonText: '创建', cancelButtonText: '取消', type: 'warning' }
    )
  } catch { return }

  failedCompareCreating.value = true
  try {
    const taskName = `重测-任务#${taskId.value}时延劣化-${new Date().toLocaleDateString('zh-CN')}`
    const res = await api.post('/api/tasks/create', {
      mode: 'advanced',
      task_name: taskName,
      sub_tasks: subTasksPayload,
      workspace_id: task.value?.workspace_id || null,
      auto_start: true,
    })

    if (res.success && res.task_id) {
      ElMessage.success(`重测任务已创建: #${res.task_id}`)
      window.open(`/#/tasks/${res.task_id}`, '_blank')
    } else {
      ElMessage.error(res.message || '创建失败')
    }
  } catch (e) {
    ElMessage.error('创建任务失败: ' + e.message)
  } finally {
    failedCompareCreating.value = false
  }
}

// 加载环境配置
async function loadEnvironment() {
  envLoading.value = true
  try {
    const res = await api.get(`/api/tasks/${taskId.value}/environment`)
    if (res.success && res.environment) {
      envForm.value = { version: res.environment.version || '', cluster_info: res.environment.cluster_info || '', pool_config: res.environment.pool_config || '', notes: res.environment.notes || '' }
    }
  } catch { /* silent */ } finally { envLoading.value = false }
}

// 保存环境配置
async function saveEnvironment() {
  envLoading.value = true
  try {
    const res = await api.post(`/api/tasks/${taskId.value}/environment`, envForm.value)
    if (res.success) ElMessage.success('保存成功')
    else ElMessage.error(res.message || '保存失败')
  } catch (e) { ElMessage.error(e.message) } finally { envLoading.value = false }
}

const taskNodes = ref([])
const availableNodes = ref([])
const addNodeVisible = ref(false)
const addNodeForm = ref({ node_id: null, devices: '' })
const editNodeDevices = ref({})

const rwLabels = {
  read: '顺序读', write: '顺序写', randread: '随机读', randwrite: '随机写',
  rw: '混合读写', randrw: '随机混合', readwrite: '顺序混合',
}

function statusType(s) {
  const m = { completed: 'success', running: '', pending: 'info', failed: 'danger', partial_failed: 'warning', cancelled: 'info', timeout: 'danger', paused: 'warning', cancelling: 'warning', pausing: 'warning', force_stopping: 'danger', force_stopped: 'danger', scheduled: 'warning', stopped: 'warning' }
  return m[s] || 'info'
}

function statusLabel(s) {
  const m = { completed: '已完成', running: '执行中', pending: '待执行', failed: '失败', partial_failed: '部分失败', cancelled: '已取消', timeout: '超时', paused: '已暂停', cancelling: '取消中', pausing: '暂停中', force_stopping: '强制停止中', force_stopped: '已强制停止', scheduled: '定时等待', stopped: '已停止', checking: '检查中', collect_failed: '采集失败' }
  return m[s] || s
}

/* ---------- 加载 ---------- */
async function loadDetail() {
  loading.value = true
  try {
    const data = await api.get(`/api/tasks/${taskId.value}/status`)
    if (data.success !== false) {
      task.value = { id: taskId.value, ...data }
      scheduledAtLocal.value = data.scheduled_at || null
      subTasks.value = (data.subtasks || []).map(st => ({ ...st, _editing: false, _orig: null }))
      // 性能抖动筛选器默认全选所有节点和分区
      const allNodes = new Set()
      for (const st of subTasks.value) {
        const name = st.node_name || st.host || ''
        if (name) allNodes.add(name)
      }
      jitterNodeFilter.value = Array.from(allNodes)
      // jitterDevices 是 computed，依赖 jitterNodeFilter，需等下一轮计算后取值
      await nextTick()
      jitterDeviceFilter.value = jitterDevices.value.map(d => d.value)
    }
  } catch (e) { ElMessage.error('加载失败: ' + e.message) }
  finally { loading.value = false }
}

async function loadWorkspaces() {
  try {
    const res = await getWorkspaces()
    workspaces.value = res.workspaces || []
  } catch { /* silent */ }
}

async function loadTaskNodes() {
  try {
    const res = await getTaskNodes(taskId.value)
    if (res.success !== false) {
      taskNodes.value = res.nodes || []
      availableNodes.value = res.available_nodes || []
    }
  } catch { /* silent */ }
}

async function loadTaskScenarios() {
  try {
    const res = await api.get(`/api/tasks/${taskId.value}/scenarios`)
    if (res.success) taskScenariosList.value = res.scenarios || []
  } catch { /* silent */ }
}

async function handleAddNode() {
  if (!addNodeForm.value.node_id) { ElMessage.warning('请选择节点'); return }
  if (!addNodeForm.value.devices.trim()) { ElMessage.warning('请填写设备路径'); return }
  // 设备路径格式校验：必须以 /dev/ 开头
  const devicePattern = /^\/dev\/\w+$/
  const devList = addNodeForm.value.devices.split(',').map(d => d.trim()).filter(Boolean)
  const invalidDevs = devList.filter(d => !devicePattern.test(d))
  if (invalidDevs.length) {
    ElMessage.warning(`设备路径格式错误: ${invalidDevs.join(', ')}，应以 /dev/ 开头（如 /dev/sdb、/dev/vda）`)
    return
  }
  try {
    const res = await addTaskNode(taskId.value, addNodeForm.value)
    if (res.success) { ElMessage.success('节点已添加'); addNodeVisible.value = false; addNodeForm.value = { node_id: null, devices: '' }; await loadTaskNodes() }
    else { ElMessage.error(res.message || '添加失败') }
  } catch (e) { ElMessage.error(e.message) }
}

async function handleDeleteNode(tnId) {
  try {
    const res = await deleteTaskNode(taskId.value, tnId)
    if (res.success) { ElMessage.success('节点已删除'); await loadTaskNodes() }
    else { ElMessage.error(res.message || '删除失败') }
  } catch (e) { ElMessage.error(e.message) }
}

function startEditNodeDevices(rowId, devices) {
  editNodeDevices.value = { ...editNodeDevices.value, [rowId]: devices }
}

function finishEditNodeDevices(rowId) {
  const copy = { ...editNodeDevices.value }
  delete copy[rowId]
  editNodeDevices.value = copy
}

async function handleUpdateNodeDevices(tnId, devices) {
  if (!devices.trim()) { ElMessage.warning('设备路径不能为空'); return }
  try {
    const res = await updateTaskNode(taskId.value, tnId, { devices })
    if (res.success) { ElMessage.success('设备已更新'); finishEditNodeDevices(tnId); await loadTaskNodes() }
    else { ElMessage.error(res.message || '更新失败'); finishEditNodeDevices(tnId) }
  } catch (e) { ElMessage.error(e.message); finishEditNodeDevices(tnId) }
}

async function loadLatencyData() {
  latencyLoading.value = true
  try {
    const params = new URLSearchParams()
    const runningStatuses = ['completed', 'running', 'checking', 'stopped']
    if (chartIoModelKey.value) {
      const model = jitterIoModelOptions.value.find(opt => opt.key === chartIoModelKey.value)
      if (model) {
        const ids = model.subtaskIds
        const validIds = ids.filter(id => {
          const st = subTasks.value.find(s => s.id === id)
          return st && runningStatuses.includes(st.status)
        })
        if (validIds.length) params.set('sub_task_ids', validIds.join(','))
      }
    } else {
      // 直接用筛选器过滤后的子任务ID，不再按状态二次过滤
      const filtered = jitterSubtaskOptions.value
      if (filtered.length && filtered.length < subTasks.value.length) {
        params.set('sub_task_ids', filtered.map(st => st.id).join(','))
      }
    }
    const qs = params.toString()
    const res = await api.get(`/api/tasks/${taskId.value}/latency_data${qs ? '?' + qs : ''}`)
    if (res.success !== false) {
      latencyData.value = (res.data || []).slice().sort((a, b) => a.second - b.second)
      totalSeconds.value = res.total_seconds || 0
      lastRequestStart.value = null
      lastRequestEnd.value = null
      zoomStartSecond.value = null
      zoomEndSecond.value = null
    }
  } catch { /* silent */ } finally { latencyLoading.value = false }
}

async function loadMatrixData() {
  if (matrixData.value) return
  try {
    const res = await api.get(`/api/tasks/${taskId.value}/matrix_data`)
    if (res.success) matrixData.value = res
  } catch { /* not matrix task */ }
}

async function loadLogs() {
  logsLoading.value = true
  try {
    const res = await api.get(`/api/tasks/${taskId.value}/logs`)
    if (res.success !== false) logsData.value = res
  } catch (e) { /* silent */ } finally { logsLoading.value = false }
}

function startLogsAutoRefresh() {
  stopLogsAutoRefresh()
  logsTimer = setInterval(loadLogs, 5000)
}

function stopLogsAutoRefresh() {
  if (logsTimer) { clearInterval(logsTimer); logsTimer = null }
}

/* ---------- 任务名称编辑 ---------- */
function startEditName() { nameInput.value = task.value.name; editingName.value = true }
async function saveName() {
  if (!nameInput.value.trim()) { ElMessage.warning('名称不能为空'); return }
  try {
    await api.patch(`/api/tasks/${taskId.value}`, { name: nameInput.value.trim() })
    task.value.name = nameInput.value.trim()
    editingName.value = false
    ElMessage.success('名称已更新')
  } catch (e) { ElMessage.error(e.message) }
}
function cancelEditName() { editingName.value = false }

/* ---------- 任务空间 / 定时启动 ---------- */
async function updateWorkspace(wsId) {
  try {
    await api.patch(`/api/tasks/${taskId.value}`, { workspace_id: wsId })
    task.value.workspace_id = wsId
    ElMessage.success('空间已更新')
  } catch (e) { ElMessage.error(e.message) }
}

async function updateScheduledAt(datetime) {
  const oldVal = task.value.scheduled_at || null
  try {
    const val = datetime || null
    await api.patch(`/api/tasks/${taskId.value}`, { scheduled_at: val })
    task.value.scheduled_at = val
    ElMessage.success(val ? '定时启动已设置' : '定时启动已取消')
  } catch (e) {
    scheduledAtLocal.value = oldVal
    ElMessage.error(e.message)
  }
}

const workspaceName = computed(() => {
  if (!task.value.workspace_id) return '未分类'
  const ws = workspaces.value.find(w => w.id === task.value.workspace_id)
  return ws ? ws.name : `空间#${task.value.workspace_id}`
})

/* ---------- IO 用例编辑弹窗 ---------- */
function openEditDialog(st) {
  editRow.value = { ...st }
  editDialogVisible.value = true
}
async function saveEditDialog() {
  if (!editRow.value) return
  // 设备路径格式校验
  if (editRow.value.device) {
    const devicePattern = /^\/dev\/\w+$/
    if (!devicePattern.test(editRow.value.device)) {
      ElMessage.warning(`设备路径格式错误: ${editRow.value.device}，应以 /dev/ 开头（如 /dev/sdb、/dev/vda）`)
      return
    }
  }
  try {
    await api.patch(`/api/tasks/${taskId.value}/subtasks/${editRow.value.id}`, {
      fio_bs: editRow.value.fio_bs, fio_rw: editRow.value.fio_rw,
      fio_iodepth: editRow.value.fio_iodepth, runtime: editRow.value.runtime,
      device: editRow.value.device,
    })
    const idx = subTasks.value.findIndex(st => st.id === editRow.value.id)
    if (idx >= 0) Object.assign(subTasks.value[idx], {
      fio_bs: editRow.value.fio_bs, fio_rw: editRow.value.fio_rw,
      fio_iodepth: editRow.value.fio_iodepth, runtime: editRow.value.runtime,
      device: editRow.value.device,
    })
    editDialogVisible.value = false
    ElMessage.success('已保存')
  } catch (e) { ElMessage.error(e.message) }
}

/* ---------- 场景编辑 ---------- */
function openScenarioEdit(sc) {
  const bsSet = new Set()
  const rwSet = new Set()
  const depthSet = new Set()
  let runtime = 60, numjobs = 1, readpct = 70, rampTime = 0
  let size = '', offset = '', extraOpts = ''
  let scenarioId = sc.scenario_id || 0, direct = true, timeBased = true
  const deviceSet = new Set()

  // 优先从执行行提取参数（任务已运行过）
  for (const st of sc.subtasks) {
    const bs = st.fio_bs || st.bs
    const rw = st.fio_rw || st.rw
    const depth = st.fio_iodepth || st.iodepth
    if (bs) bsSet.add(bs)
    if (rw) rwSet.add(rw)
    if (depth) depthSet.add(String(depth))
    if (st.runtime) runtime = st.runtime
    if (st.numjobs) numjobs = st.numjobs
    if (st.rwmixread != null) readpct = st.rwmixread
    if (st.start_delay) rampTime = st.start_delay
    if (st.scenario_id) scenarioId = st.scenario_id
    if (st.size) size = st.size
    if (st.offset) offset = st.offset
    if (st.direct != null) direct = !!st.direct
    if (st.time_based != null) timeBased = !!st.time_based
    if (st.extra_opts) extraOpts = st.extra_opts
    if (st.device) {
      for (const d of st.device.split(',')) {
        const trimmed = d.trim()
        if (trimmed) deviceSet.add(trimmed)
      }
    }
  }

  // 执行行为空时（任务未运行），从 taskScenariosList 获取场景定义参数
  if (sc.subtasks.length === 0) {
    const ts = taskScenariosList.value.find(t => t.scenario_id === sc.scenario_id)
    if (ts) {
      if (ts.bs) ts.bs.split(',').forEach(v => bsSet.add(v.trim()))
      if (ts.rw) ts.rw.split(',').forEach(v => rwSet.add(v.trim()))
      if (ts.iodepth) ts.iodepth.split(',').forEach(v => depthSet.add(String(v.trim())))
      if (ts.numjobs) numjobs = ts.numjobs
      if (ts.runtime) runtime = ts.runtime
      if (ts.rwmixread != null) readpct = ts.rwmixread
      if (ts.extra_opts) extraOpts = ts.extra_opts
    }
  }
  scenarioEditForm.value = {
    scenario_name: sc.name,
    scenario_id: scenarioId,
    tool: 'fio', bs: Array.from(bsSet).join(','), rw: Array.from(rwSet).join(','),
    iodepth: Array.from(depthSet).join(','), numjobs, readpct,
    size, offset, rampTime, runtime,
    direct, time_based: timeBased, extra_opts: extraOpts,
    devices: Array.from(deviceSet).join(','),
  }
  updateScenarioPreview()
  scenarioEditVisible.value = true
}

function updateScenarioPreview() {
  const f = scenarioEditForm.value
  const bsList = f.bs ? f.bs.split(',').map(s => s.trim()).filter(Boolean) : ['?']
  const rwList = f.rw ? f.rw.split(',').map(s => s.trim()).filter(Boolean) : ['?']
  const depthList = f.iodepth ? f.iodepth.split(',').map(s => s.trim()).filter(Boolean) : ['1']
  const combos = []
  for (const bs of bsList) {
    for (const depth of depthList) {
      for (const rw of rwList) {
        const rwLabel = rwLabels[rw] || rw
        const mix = (rw === 'randrw' || rw === 'rw') ? `_${f.readpct}R` : ''
        combos.push({
          bs, rw, iodepth: depth,
          label: `${bs}_${rwLabel}${mix}_${depth}D_${f.numjobs}J`,
        })
      }
    }
  }
  scenarioEditPreview.value = combos
}

async function saveScenarioEdit() {
  const f = scenarioEditForm.value
  try {
    const res = await api.put(`/api/tasks/${taskId.value}/scenarios/${f.scenario_id}`, {
      bs: f.bs || '',
      rw: f.rw || '',
      iodepth: f.iodepth || '',
      numjobs: f.numjobs || 1,
      rwmixread: f.readpct || 70,
      runtime: f.runtime || 60,
      size: f.size || '',
      offset: f.offset || '',
      ramp_time: f.rampTime || 0,
      direct: f.direct ? 1 : 0,
      time_based: f.time_based ? 1 : 0,
      extra_opts: f.extra_opts || '',
    })
    if (res.success) {
      scenarioEditVisible.value = false
      ElMessage.success(res.message || '场景参数已更新')
      await loadDetail()
      await loadTaskScenarios()
    } else {
      ElMessage.error(res.message || '更新失败')
    }
  } catch (e) { ElMessage.error(e.message) }
}

/* ---------- 关联场景 ---------- */
const taskScenarios = computed(() => {
  // 从 task_scenarios 关联表获取场景定义，附加 subTasks 中的子任务
  if (taskScenariosList.value.length > 0) {
    return taskScenariosList.value.map(ts => {
      const name = ts.scenario_name || `场景#${ts.scenario_id}`
      const subtasks = subTasks.value.filter(st => st.scenario_id === ts.scenario_id)
      return { name, count: subtasks.length, subtasks, scenario_id: ts.scenario_id }
    })
  }
  // task_scenarios 为空时（如重测任务 scenario_id=0），按 IO 模型分组
  if (subTasks.value.length === 0) return []
  const groups = {}
  for (const st of subTasks.value) {
    const rwLabel = (() => {
      const rw = (st.fio_rw || st.rw || '').toLowerCase()
      const labels = { read: '100R0W_0%Rand', write: '0R100W_0%Rand', randread: '100R0W_100%Rand', randwrite: '0R100W_100%Rand', randrw: '70R30W_100%Rand', rw: '70R30W_0%Rand' }
      if (rw === 'randrw') {
        const mix = st.rwmixread || 70
        return `${mix}R${100 - mix}W_100%Rand`
      }
      return labels[rw] || rw
    })()
    const model = `${st.fio_bs || st.bs || '?'}_${rwLabel}_${st.fio_iodepth || st.iodepth || 1}D`
    if (!groups[model]) groups[model] = []
    groups[model].push(st)
  }
  return Object.entries(groups).map(([name, subtasks]) => ({ name, count: subtasks.length, subtasks, scenario_id: 0 }))
})

/* ---------- IO 模型命名 ---------- */
const RW_LABELS = {
  read: '100R0W_0%Rand', write: '0R100W_0%Rand',
  randread: '100R0W_100%Rand', randwrite: '0R100W_100%Rand',
  randrw: '70R30W_100%Rand', rw: '70R30W_0%Rand',
}

function ioModelName(st, includePrefix = true) {
  const bs = st.fio_bs || st.bs || '?'
  const rw = st.fio_rw || st.rw || '?'
  const depth = st.fio_iodepth || st.iodepth || 1
  // RW label conversion (same as backend RW_LABELS)
  let rwLabel = RW_LABELS[rw] || rw
  if (rw === 'randrw') {
    const mix = st.rwmixread || 70
    rwLabel = `${mix}R${100 - mix}W_100%Rand`
  }
  const core = `${bs}_${rwLabel}_${depth}D`
  if (!includePrefix) return core
  // Count VMs and VOLs from all subtasks with same IO model
  const vmCount = _countVMs(st)
  const volCount = _countVOLs(st)
  return `${vmCount}VM_${volCount}VOL_${core}`
}

function ioModelKey(st) {
  const bs = st.fio_bs || st.bs || '?'
  const rw = st.fio_rw || st.rw || '?'
  const depth = st.fio_iodepth || st.iodepth || 1
  return `${bs}|${rw}|${depth}`
}

function ioModelNameFromKey(key) {
  const [bs, rw, depth] = key.split('|')
  let rwLabel = RW_LABELS[rw] || rw
  if (rw === 'randrw') rwLabel = '70R30W_100%Rand'
  return `${bs}_${rwLabel}_${depth}D`
}

function parseBsNumeric(bs) {
  const m = bs.match(/^(\d+)([kmg]?)$/i)
  if (!m) return 0
  const num = parseInt(m[1])
  const unit = m[2].toLowerCase()
  if (unit === 'k') return num
  if (unit === 'm') return num * 1024
  if (unit === 'g') return num * 1024 * 1024
  return num
}

function sortIoModelOptions(options) {
  return [...options].sort((a, b) => {
    const [aBs, aRw, aDepth] = a.key.split('|')
    const [bBs, bRw, bDepth] = b.key.split('|')
    const bsDiff = parseBsNumeric(aBs) - parseBsNumeric(bBs)
    if (bsDiff !== 0) return bsDiff
    const rwDiff = aRw.localeCompare(bRw)
    if (rwDiff !== 0) return rwDiff
    return parseInt(aDepth) - parseInt(bDepth)
  })
}

// Count unique nodes (VMs) for subtasks with same IO model
function _countVMs(st) {
  const bs = st.fio_bs || st.bs
  const rw = st.fio_rw || st.rw
  const depth = st.fio_iodepth || st.iodepth
  const nodes = new Set()
  for (const s of subTasks.value) {
    const sBs = s.fio_bs || s.bs, sRw = s.fio_rw || s.rw, sD = s.fio_iodepth || s.iodepth
    if (sBs === bs && sRw === rw && sD === depth) {
      nodes.add(s.node_id)
    }
  }
  return nodes.size || 1
}

// Count unique devices (VOLs) for subtasks with same IO model
// A VOL = one unique device on one node (different nodes with same device path are different VOLs)
function _countVOLs(st) {
  const bs = st.fio_bs || st.bs
  const rw = st.fio_rw || st.rw
  const depth = st.fio_iodepth || st.iodepth
  const devices = new Set()
  for (const s of subTasks.value) {
    const sBs = s.fio_bs || s.bs, sRw = s.fio_rw || s.rw, sD = s.fio_iodepth || s.iodepth
    if (sBs === bs && sRw === rw && sD === depth) {
      const dev = (s.device || '').replace(/^\/dev\//, '')
      if (dev) devices.add(`${s.node_id}:${dev}`)
    }
  }
  return devices.size || 1
}

/* ---------- 性能详情聚合 ---------- */
const perfAggregated = computed(() => {
  const groups = new Map()
  for (const st of subTasks.value) {
    if (!['completed', 'stopped', 'abandoned'].includes(st.status)) continue
    // Group key: (bs, rw, iodepth) — same IO model across all nodes and devices
    const bs = st.fio_bs || st.bs || '?'
    const rw = st.fio_rw || st.rw || '?'
    const depth = st.fio_iodepth || st.iodepth || 1
    const key = `${bs}|${rw}|${depth}`
    if (!groups.has(key)) groups.set(key, { subtasks: [], iops_list: [], bw_list: [], lat_avg_list: [], lat_99_list: [], lat_999_list: [], lat_9999_list: [], lat_max_list: [], started_at_list: [], finished_at_list: [], devices: new Set() })
    const g = groups.get(key)
    g.subtasks.push(st)
    // 收集设备列表
    const devShort = (st.device || '').replace(/^\/dev\//, '')
    if (devShort) g.devices.add(devShort)
    if (st.iops != null) g.iops_list.push(st.iops)
    // BW: prefer bw_read+bw_write (total bandwidth), fallback to bw
    const bwTotal = (st.bw_read != null || st.bw_write != null)
      ? (st.bw_read || 0) + (st.bw_write || 0)
      : st.bw
    if (bwTotal != null) g.bw_list.push(bwTotal)
    if (st.lat_avg != null) g.lat_avg_list.push(st.lat_avg)
    if (st.lat_99 != null) g.lat_99_list.push(st.lat_99)
    if (st.lat_999 != null) g.lat_999_list.push(st.lat_999)
    if (st.lat_9999 != null) g.lat_9999_list.push(st.lat_9999)
    if (st.lat_max != null) g.lat_max_list.push(st.lat_max)
    if (st.started_at) g.started_at_list.push(st.started_at)
    if (st.finished_at) g.finished_at_list.push(st.finished_at)
  }
  return Array.from(groups.values()).map(g => {
    // IOPS-weighted average for latency, sum for IOPS/BW
    const sum = arr => arr.length ? arr.reduce((a, b) => a + b, 0) : null
    const maxVal = arr => arr.length ? Math.max(...arr) : null
    const minStr = arr => arr.length ? arr.sort()[0] : ''
    const maxStr = arr => arr.length ? arr.sort()[arr.length - 1] : ''
    // IOPS-weighted lat_avg
    let latAvgWeighted = null
    if (g.lat_avg_list.length && g.iops_list.length) {
      const totalIops = g.iops_list.reduce((a, b) => a + b, 0)
      if (totalIops > 0) {
        latAvgWeighted = g.lat_avg_list.reduce((acc, lat, i) => acc + lat * g.iops_list[i], 0) / totalIops
      }
    }
    const model = g.subtasks.length ? ioModelName(g.subtasks[0]) : '?'
    const deviceList = Array.from(g.devices).sort().join(', ')
    return {
      model, count: g.subtasks.length, devices: deviceList,
      iops: sum(g.iops_list), bw: sum(g.bw_list),
      lat_avg: latAvgWeighted ?? maxVal(g.lat_avg_list),
      lat_99: maxVal(g.lat_99_list), lat_999: maxVal(g.lat_999_list),
      lat_9999: maxVal(g.lat_9999_list), lat_max: maxVal(g.lat_max_list),
      started_at: minStr(g.started_at_list), finished_at: maxStr(g.finished_at_list),
    }
  })
})

const perfDisplay = computed(() => perfAggregatedOn.value ? perfAggregated.value : subTasks.value.filter(st => ['completed', 'stopped'].includes(st.status)))

/* ---------- 性能抖动筛选 ---------- */
const jitterNodes = computed(() => {
  const nodes = new Set()
  for (const st of subTasks.value) {
    const name = st.node_name || st.host || ''
    if (name) nodes.add(name)
  }
  return Array.from(nodes)
})
const jitterDevices = computed(() => {
  // 按选中节点过滤分区；同名分区加节点 IP 区分
  const nodeSet = new Set(jitterNodeFilter.value)
  const relevant = nodeSet.size ? subTasks.value.filter(st => nodeSet.has(st.node_name || st.node_host || st.host || '')) : subTasks.value
  // 统计每个设备名出现在哪些节点
  const devNodes = new Map()  // device -> Set<nodeIp>
  for (const st of relevant) {
    if (!st.device) continue
    const nodeIp = st.node_name || st.node_host || st.host || ''
    if (!devNodes.has(st.device)) devNodes.set(st.device, new Set())
    devNodes.get(st.device).add(nodeIp)
  }
  const result = []
  for (const [dev, nodes] of devNodes) {
    if (nodes.size > 1) {
      // 同名分区出现在多个节点 → 拆分为 "设备 (节点IP)" 条目
      for (const ip of nodes) {
        result.push({ value: `${dev}@${ip}`, label: `${dev} (${ip})`, device: dev, nodeIp: ip })
      }
    } else {
      result.push({ value: dev, label: dev, device: dev, nodeIp: '' })
    }
  }
  return result
})
const jitterScenarioOptions = computed(() => {
  const seen = new Set()
  for (const st of subTasks.value) {
    const name = st.scenario_name || `场景#${st.scenario_id}`
    seen.add(name)
  }
  return Array.from(seen)
})
const jitterSubtaskOptions = computed(() => {
  let filtered = subTasks.value
  if (jitterNodeFilter.value.length) filtered = filtered.filter(st => jitterNodeFilter.value.includes(st.node_name || st.node_host || st.host || ''))
  if (jitterDeviceFilter.value.length) {
    // jitterDeviceFilter 值可能是 "dev" 或 "dev@ip"
    filtered = filtered.filter(st => {
      if (!st.device) return false
      const nodeIp = st.node_name || st.node_host || st.host || ''
      const fullKey = `${st.device}@${nodeIp}`
      return jitterDeviceFilter.value.some(f => f === st.device || f === fullKey)
    })
  }
  if (jitterScenarioFilter.value) filtered = filtered.filter(st => (st.scenario_name || `场景#${st.scenario_id}`) === jitterScenarioFilter.value)
  return filtered
})
const jitterIoModelOptions = computed(() => {
  const modelMap = new Map()
  for (const st of jitterSubtaskOptions.value) {
    const key = ioModelKey(st)
    if (!modelMap.has(key)) {
      modelMap.set(key, { key, label: ioModelNameFromKey(key), subtaskIds: [], count: 0, nodes: [] })
    }
    const entry = modelMap.get(key)
    entry.subtaskIds.push(st.id)
    entry.count++
    const nodeName = st.node_name || st.node_host || st.host || ''
    if (nodeName && !entry.nodes.includes(nodeName)) entry.nodes.push(nodeName)
  }
  return sortIoModelOptions(Array.from(modelMap.values()))
})

/* ---------- 抖动检测 ---------- */
function detectJitter(values) {
  if (!values || values.length < 3) return []
  const mean = values.reduce((a, b) => a + b, 0) / values.length
  const std = Math.sqrt(values.reduce((a, b) => a + (b - mean) ** 2, 0) / values.length)
  if (std === 0) return []
  const threshold = mean + 3 * std
  return values.map((v, i) => v != null && v > threshold ? i : -1).filter(i => i >= 0)
}

function calcTimeFormat(data) {
  if (!data.length) return 'seconds'
  const hasTimestamp = data.some(d => d.timestamp)
  if (!hasTimestamp) return 'seconds'
  const span = data.length > 1 ? (data[data.length - 1].second - data[0].second) : 0
  return span <= 3600 ? 'HH:mm:ss' : 'HH:mm'
}

function formatXAxisLabel(value, timeFormat) {
  if (timeFormat === 'seconds' || !value) return value
  if (typeof value === 'string' && value.endsWith('s') && !value.includes(':')) return value
  if (timeFormat === 'HH:mm') {
    const m = value.match(/(\d{1,2}:\d{2})/)
    return m ? m[1] : value
  }
  const m = value.match(/(\d{1,2}:\d{2}:\d{2})/)
  return m ? m[1] : value
}

function calcAxisLabelInterval(dataLength) {
  if (dataLength <= 60) return 0
  return Math.max(1, Math.floor(dataLength / 15))
}

function buildCommonXAxisConfig(timeLabels, timeFormat, dataLength) {
  return {
    type: 'category',
    data: timeLabels,
    name: '时间',
    axisLabel: {
      rotate: dataLength > 120 ? 30 : 0,
      fontSize: 10,
      interval: calcAxisLabelInterval(dataLength),
      formatter: (val) => formatXAxisLabel(val, timeFormat),
    },
  }
}

function buildDataZoomConfig(dataLength) {
  if (dataLength < 3) return []
  return [
    { type: 'slider', start: 0, end: 100, bottom: 10, height: 25, borderColor: '#ddd', fillerColor: 'rgba(64,158,255,0.15)', handleStyle: { color: '#409EFF' }, textStyle: { fontSize: 10 } },
    { type: 'inside', start: 0, end: 100, throttle: 100 },
  ]
}

async function loadLatencyDataInRange(startSec, endSec) {
  latencyLoading.value = true
  try {
    const params = new URLSearchParams()
    const runningStatuses = ['completed', 'running', 'checking', 'stopped']
    if (chartIoModelKey.value) {
      const model = jitterIoModelOptions.value.find(opt => opt.key === chartIoModelKey.value)
      if (model) {
        const ids = model.subtaskIds
        const validIds = ids.filter(id => {
          const st = subTasks.value.find(s => s.id === id)
          return st && runningStatuses.includes(st.status)
        })
        if (validIds.length) params.set('sub_task_ids', validIds.join(','))
      }
    } else {
      const filtered = jitterSubtaskOptions.value.filter(st => runningStatuses.includes(st.status))
      if (filtered.length && filtered.length < subTasks.value.filter(st => runningStatuses.includes(st.status)).length) {
        params.set('sub_task_ids', filtered.map(st => st.id).join(','))
      }
    }
    if (startSec != null) params.set('start_second', String(startSec))
    if (endSec != null) params.set('end_second', String(endSec))
    const rangeSec = (endSec ?? totalSeconds.value) - (startSec ?? 0)
    if (rangeSec > 0 && rangeSec <= 1800) params.set('resolution', '1')
    const qs = params.toString()
    if (pendingAbortController) pendingAbortController.abort()
    pendingAbortController = new AbortController()
    const res = await api.get(`/api/tasks/${taskId.value}/latency_data${qs ? '?' + qs : ''}`, {
      signal: pendingAbortController.signal
    })
    if (res.success !== false) {
      latencyData.value = (res.data || []).slice().sort((a, b) => a.second - b.second)
      totalSeconds.value = res.total_seconds || 0
      lastRequestStart.value = startSec
      lastRequestEnd.value = endSec
      zoomStartSecond.value = startSec
      zoomEndSecond.value = endSec
    }
  } catch (e) {
    if (e.name === 'AbortError' || e.code === 'ERR_CANCELED') return
    ElMessage.error('加载数据失败，请重试')
  } finally {
    latencyLoading.value = false
    renderLatChart()
    renderIopsBwChart()
  }
}

let isDataZoomSyncing = false

function handleDataZoomChange(sourceChart, event) {
  const data = latencyData.value
  if (!data.length || isDataZoomSyncing) return
  const minSecond = data[0].second
  const maxSecond = data[data.length - 1].second
  const range = maxSecond - minSecond
  if (range <= 0) return
  const startSec = Math.round(minSecond + range * event.start / 100)
  const endSec = Math.round(minSecond + range * event.end / 100)
  const targetChart = sourceChart === 'lat' ? iopsBwChart : latChart
  if (targetChart) {
    isDataZoomSyncing = true
    targetChart.dispatchAction({ type: 'dataZoom', start: event.start, end: event.end })
    nextTick(() => { isDataZoomSyncing = false })
  }
  const prevStart = lastRequestStart.value
  const prevEnd = lastRequestEnd.value
  const prevRange = prevStart != null && prevEnd != null ? prevEnd - prevStart : range
  if (prevRange > 0) {
    const currentRange = endSec - startSec
    const changeRatio = Math.abs(currentRange - prevRange) / prevRange
    if (changeRatio > 0.1) {
      if (zoomDebounceTimer) clearTimeout(zoomDebounceTimer)
      zoomDebounceTimer = setTimeout(() => {
        zoomDebounceTimer = null
        loadLatencyDataInRange(startSec, endSec)
      }, 350)
    }
  }
}

function applyPresetRange(durationSec) {
  const data = latencyData.value
  if (!data.length) return
  const maxSecond = data[data.length - 1].second
  const startSec = Math.max(0, maxSecond - durationSec)
  loadLatencyDataInRange(startSec, maxSecond)
}

function resetTimeRange() {
  zoomStartSecond.value = null
  zoomEndSecond.value = null
  loadLatencyData()
}

function formatRangeDisplay(startSec, endSec) {
  const data = latencyData.value
  if (!data.length) return `${startSec}s — ${endSec}s`
  const startRow = data.reduce((best, d) => Math.abs(d.second - startSec) < Math.abs(best.second - startSec) ? d : best, data[0])
  const endRow = data.reduce((best, d) => Math.abs(d.second - endSec) < Math.abs(best.second - endSec) ? d : best, data[0])
  const fmt = (ts) => {
    if (!ts) return null
    const m = ts.match(/(\d{1,2}:\d{2}(?::\d{2})?)/)
    return m ? m[1] : ts
  }
  return `${fmt(startRow.timestamp) || startSec + 's'} — ${fmt(endRow.timestamp) || endSec + 's'}`
}

async function queryJitterData() {
  await loadLatencyData()
  renderLatChart()
  renderIopsBwChart()
}

function renderLatChart() {
  if (!latChartRef.value) return
  if (!latChart) latChart = echarts.init(latChartRef.value, null, { renderer: 'canvas' })
  const data = latencyData.value
  if (!data.length) { latChart.setOption({ title: { text: '暂无数据', left: 'center', top: 10, textStyle: { fontSize: 14 } }, xAxis: { type: 'category', data: [] }, yAxis: { type: 'value' }, series: [] }); return }
  const timeLabels = data.map(d => d.timestamp || `${d.second}s`)
  const timeFormat = calcTimeFormat(data)
  const dataZoom = buildDataZoomConfig(data.length)
  const isLarge = data.length >= 500
  const colors = ['#5470c6', '#91cc75', '#fac858', '#ee6666', '#73c0de']
  const metrics = [
    { key: 'lat_avg', name: 'Lat Avg' }, { key: 'lat_p99', name: 'P99' },
    { key: 'lat_p999', name: 'P99.9' }, { key: 'lat_p9999', name: 'P99.99' },
    { key: 'lat_max', name: 'Max' },
  ]
  const series = []
  metrics.forEach((m, i) => {
    const values = data.map(d => d[m.key] != null ? Number(d[m.key].toFixed(1)) : null)
    if (values.some(v => v != null)) {
      const spikes = isLarge ? [] : detectJitter(values).slice(0, 20)
      series.push({
        name: m.name, type: 'line', data: values, smooth: false, symbol: 'none',
        lineStyle: { width: 1.5 }, itemStyle: { color: colors[i] },
        large: isLarge, largeThreshold: 500, sampling: 'lttb',
        markPoint: spikes.length ? { animation: false, data: spikes.map(idx => ({ coord: [timeLabels[idx], values[idx]], symbol: 'circle', symbolSize: 6, itemStyle: { color: '#ee6666' }, label: { show: false } })), label: { show: false } } : undefined,
      })
    }
  })
  latChart.setOption({
    title: { text: '时延趋势', left: 10, top: 5, textStyle: { fontSize: 14, fontWeight: 600 } },
    tooltip: { trigger: isLarge ? 'item' : 'axis', valueFormatter: v => v != null ? `${v} us` : '-' },
    legend: { data: series.map(s => s.name), top: 5, right: 10 },
    grid: { left: 60, right: 20, top: 40, bottom: dataZoom.length ? 70 : 30 },
    xAxis: { type: 'category', data: timeLabels, name: '时间', axisLabel: { rotate: data.length > 120 ? 30 : 0, fontSize: 10, interval: calcAxisLabelInterval(data.length), formatter: (val) => formatXAxisLabel(val, timeFormat) } },
    yAxis: { type: 'value', name: 'us' },
    animation: !isLarge,
    dataZoom,
    series,
  }, true)
  latChart.off('datazoom')
  latChart.on('datazoom', (params) => { handleDataZoomChange('lat', { start: params.start, end: params.end }) })
}

function renderIopsBwChart() {
  if (!iopsBwChartRef.value) return
  if (!iopsBwChart) iopsBwChart = echarts.init(iopsBwChartRef.value, null, { renderer: 'canvas' })
  const data = latencyData.value
  if (!data.length) { iopsBwChart.setOption({ title: { text: '暂无数据', left: 'center', top: 10, textStyle: { fontSize: 14 } }, xAxis: { type: 'category', data: [] }, yAxis: { type: 'value' }, series: [] }); return }
  const timeLabels = data.map(d => d.timestamp || `${d.second}s`)
  const timeFormat = calcTimeFormat(data)
  const dataZoom = buildDataZoomConfig(data.length)
  const isLarge = data.length >= 500
  const iopsValues = data.map(d => d.iops != null ? Math.round(d.iops) : null)
  const bwValues = data.map(d => d.bw != null ? Number(d.bw.toFixed(2)) : null)
  const iopsSpikes = isLarge ? [] : detectJitter(iopsValues).slice(0, 20)
  const bwSpikes = isLarge ? [] : detectJitter(bwValues).slice(0, 20)
  iopsBwChart.setOption({
    title: { text: 'IOPS / BW 趋势', left: 10, top: 5, textStyle: { fontSize: 14, fontWeight: 600 } },
    tooltip: { trigger: isLarge ? 'item' : 'axis' },
    legend: { data: ['IOPS', 'BW (MiB/s)'], top: 5, right: 10 },
    grid: { left: 60, right: 60, top: 40, bottom: dataZoom.length ? 70 : 30 },
    xAxis: { type: 'category', data: timeLabels, name: '时间', axisLabel: { rotate: data.length > 120 ? 30 : 0, fontSize: 10, interval: calcAxisLabelInterval(data.length), formatter: (val) => formatXAxisLabel(val, timeFormat) } },
    yAxis: [{ type: 'value', name: 'IOPS', position: 'left' }, { type: 'value', name: 'MiB/s', position: 'right' }],
    animation: !isLarge,
    dataZoom,
    series: [
      { name: 'IOPS', type: 'line', data: iopsValues, smooth: false, symbol: 'none', lineStyle: { width: 1.5 }, itemStyle: { color: '#5470c6' }, yAxisIndex: 0, large: isLarge, largeThreshold: 500, sampling: 'lttb', markPoint: iopsSpikes.length ? { animation: false, data: iopsSpikes.map(i => ({ coord: [timeLabels[i], iopsValues[i]], symbol: 'circle', symbolSize: 6, itemStyle: { color: '#ee6666' }, label: { show: false } })), label: { show: false } } : undefined },
      { name: 'BW (MiB/s)', type: 'line', data: bwValues, smooth: false, symbol: 'none', lineStyle: { width: 1.5 }, itemStyle: { color: '#91cc75' }, yAxisIndex: 1, large: isLarge, largeThreshold: 500, sampling: 'lttb', markPoint: bwSpikes.length ? { animation: false, data: bwSpikes.map(i => ({ coord: [timeLabels[i], bwValues[i]], symbol: 'circle', symbolSize: 6, itemStyle: { color: '#ee6666' }, label: { show: false } })), label: { show: false } } : undefined },
    ],
  }, true)
  iopsBwChart.off('datazoom')
  iopsBwChart.on('datazoom', (params) => { handleDataZoomChange('iopsBw', { start: params.start, end: params.end }) })
}

// Filters change → automatically reload data and render both charts
watch([jitterNodeFilter, jitterDeviceFilter, jitterScenarioFilter], () => {
  chartIoModelKey.value = null
  if (activeTab.value === 'jitter') {
    queryJitterData()
  }
})
watch(chartIoModelKey, () => {
  // IO model selection also requires clicking "查询" to take effect
})

watch(activeTab, async (tab) => {
  if (tab === 'jitter') {
    if (!latencyData.value.length) { await loadLatencyData() }
    await nextTick()
    renderLatChart(); renderIopsBwChart()
    // ECharts needs a second resize after DOM paint when tab becomes visible
    setTimeout(() => { latChart?.resize(); iopsBwChart?.resize() }, 100)
  }
  if (tab === 'perf') { await loadMatrixData(); if (!baselineTasks.value.length) loadBaselineTasks(); if (!blVersions.value.length) loadBaselineCompareVersions() }
  if (tab === 'logs') { await loadLogs(); if (logsAutoRefresh.value && ['running','pending'].includes(task.value.status)) startLogsAutoRefresh() }
  if (tab !== 'logs') stopLogsAutoRefresh()
  if (tab === 'env') loadEnvironment()
})

/* ---------- 操作 ---------- */
async function handleCancel() { await ElMessageBox.confirm('确定取消？', '确认', { type: 'warning' }); try { await cancelTask(taskId.value); ElMessage.success('已取消'); await loadDetail() } catch (e) { ElMessage.error(e.message) } }
async function handleForceStop() { await ElMessageBox.confirm('强制停止将终止 FIO 进程并删除所有远端文件（包括已产生的数据），确认继续？', '强制停止', { type: 'warning', confirmButtonText: '确认强制停止', confirmButtonClass: 'el-button--danger' }); try { await forceStopTask(taskId.value); ElMessage.success('正在强制停止...'); await loadDetail() } catch (e) { ElMessage.error(e.message) } }
async function handleStart() { try { await startTask(taskId.value); ElMessage.success('任务已启动'); await loadDetail() } catch (e) { ElMessage.error(e.message) } }
async function handlePause() { try { await pauseTask(taskId.value); ElMessage.success('任务已暂停'); await loadDetail() } catch (e) { ElMessage.error(e.message) } }
async function handleResume() { try { await resumeTask(taskId.value); ElMessage.success('任务已恢复'); await loadDetail() } catch (e) { ElMessage.error(e.message) } }
async function handleDelete() { try { const res = await deleteTask(taskId.value); if (res.success === false) { ElMessage.error(res.message || '删除失败'); return }; ElMessage.success('已删除'); router.push('/tasks') } catch (e) { ElMessage.error(e.message) } }
async function handleRetryFailed() { try { await retryFailed(taskId.value); ElMessage.success('重试任务已创建'); await loadDetail() } catch (e) { ElMessage.error(e.message) } }
async function handleClone() {
  try {
    const res = await cloneTask(taskId.value, { auto_start: false })
    if (res.success) { ElMessage.success('克隆成功'); router.push(`/tasks/${res.task_id}`) }
    else { ElMessage.error(res.message || '克隆失败') }
  } catch (e) { ElMessage.error(e.message) }
}
async function handleExport(format) {
  try { const blob = await exportTask(taskId.value, format); const url = window.URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = `task_${taskId.value}_results.${format}`; a.click(); window.URL.revokeObjectURL(url) }
  catch (e) { ElMessage.error('导出失败: ' + e.message) }
}

async function searchAddScenarios() {
  addScenarioLoading.value = true
  try {
    const res = await api.get('/api/scenarios', { params: { keyword: addScenarioKeyword.value } })
    addScenarioResults.value = (res.scenarios || []).filter(s =>
      !taskScenariosList.value.some(ts => ts.scenario_id === s.id)
    )
  } catch { addScenarioResults.value = [] }
  finally { addScenarioLoading.value = false }
}
let addScenarioDebounce = null
function onAddScenarioInput() {
  clearTimeout(addScenarioDebounce)
  addScenarioDebounce = setTimeout(searchAddScenarios, 300)
}
async function addScenarioToTask(scenarioId) {
  if (!taskNodes.value.length) { ElMessage.warning('请先在"测试节点"Tab中添加节点'); return }
  // 从场景列表查找参数
  const sc = addScenarioResults.value.find(s => s.id === scenarioId)
  try {
    for (const tn of taskNodes.value) {
      for (const dev of tn.devices.split(',')) {
        const d = dev.trim()
        if (!d) continue
        await api.post(`/api/tasks/${taskId.value}/subtasks`, {
          task_id: taskId.value, scenario_id: scenarioId, node_id: tn.node_id, device: d,
          exec_order: 0, runtime: sc?.runtime || 60,
          fio_bs: sc?.bs || '', fio_rw: sc?.rw || '', fio_iodepth: sc?.iodepth || '',
          skip_duplicate_check: true,
        })
      }
    }
    ElMessage.success('场景已添加')
    addScenarioVisible.value = false
    await loadDetail()
    await loadTaskScenarios()
  } catch (e) { ElMessage.error(e.message) }
}
async function removeScenarioFromTask(scenarioName) {
  // 从 taskScenariosList 中找到 scenario_id
  const ts = taskScenariosList.value.find(t => (t.scenario_name || `场景#${t.scenario_id}`) === scenarioName)
  if (!ts) return
  try {
    const res = await api.delete(`/api/tasks/${taskId.value}/scenarios/${ts.scenario_id}`)
    if (res && res.success) {
      ElMessage.success(res.message || '已删除')
      await loadDetail()
      await loadTaskScenarios()
    } else {
      ElMessage.error((res && res.message) || '删除失败')
    }
  } catch (e) {
    ElMessage.error(e.message || '删除失败')
  }
}
async function moveScenario(scenarioName, direction) {
  const scenarios = taskScenarios.value
  const idx = scenarios.findIndex(sc => sc.name === scenarioName)
  if (idx < 0) return
  const targetIdx = direction === 'up' ? idx - 1 : idx + 1
  if (targetIdx < 0 || targetIdx >= scenarios.length) return

  // running/checking 状态下禁止调整顺序
  if (['running', 'checking'].includes(task.value?.status)) {
    ElMessage.warning('任务运行中，不可调整场景顺序')
    return
  }

  const stIdsA = scenarios[idx].subtasks.map(st => st.id)
  const stIdsB = scenarios[targetIdx].subtasks.map(st => st.id)

  // 有子任务时：交换子任务的 exec_order
  if (stIdsA.length > 0 || stIdsB.length > 0) {
    const updates = [
      ...stIdsA.map(id => ({ sub_task_id: id, exec_order: targetIdx * 10 })),
      ...stIdsB.map(id => ({ sub_task_id: id, exec_order: idx * 10 })),
    ]
    try {
      await api.post(`/api/tasks/${taskId.value}/subtasks/reorder`, { updates })
    } catch (e) {
      ElMessage.error('排序失败: ' + (e.message || ''))
      return
    }
  }

  // 同时更新 task_scenarios 表的 exec_order（无论有无子任务都更新）
  const sidA = scenarios[idx].scenario_id
  const sidB = scenarios[targetIdx].scenario_id
  if (sidA && sidB) {
    try {
      await api.post(`/api/tasks/${taskId.value}/scenarios/reorder`, {
        updates: [
          { scenario_id: sidA, exec_order: targetIdx * 10 },
          { scenario_id: sidB, exec_order: idx * 10 },
        ]
      })
    } catch (e) {
      // 场景排序更新失败不阻断（子任务可能已更新成功）
      console.warn('scenario reorder failed:', e)
    }
  }

  await loadDetail()
}

function startPolling() {
  // 过渡态：前端持续轮询，不停止
  const TRANSITIONAL = ['pausing', 'cancelling', 'stopping', 'force_stopping']
  // 终态：停止轮询
  const TERMINAL = ['completed', 'failed', 'cancelled', 'timeout', 'partial_failed', 'paused', 'force_stopped', 'collect_failed']
  const poll = async () => {
    if (TERMINAL.includes(task.value.status)) {
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
      return
    }
    try {
      const data = await api.get(`/api/tasks/${taskId.value}/status?lite=1`)
      if (data.success !== false) {
        // Lite mode: only update status/progress/logs, keep existing subtasks
        task.value = { ...task.value, ...data }
        // If status changed to terminal, do a full reload
        if (data.status !== task.value.status && TERMINAL.includes(data.status)) {
          await loadDetail()
        }
        // 运行中时，每轮状态轮询顺带刷新抖动图表数据
        if (activeTab.value === 'jitter' && latencyData.value.length) {
          await loadLatencyData()
          renderLatChart()
          renderIopsBwChart()
        }
      }
    } catch { /* ignore */ }
  }
  pollTimer = setInterval(poll, 10000)
}

let resizeTimer = null
function handleResize() {
  if (resizeTimer) clearTimeout(resizeTimer)
  resizeTimer = setTimeout(() => { latChart?.resize(); iopsBwChart?.resize() }, 150)
}

onMounted(async () => { await Promise.all([loadDetail(), loadWorkspaces(), loadTaskNodes(), loadTaskScenarios()]); startPolling(); window.addEventListener('resize', handleResize) })
onUnmounted(() => { if (pollTimer) clearInterval(pollTimer); stopLogsAutoRefresh(); latChart?.dispose(); iopsBwChart?.dispose(); window.removeEventListener('resize', handleResize) })
watch(() => route.params.id, async (newId) => { if (newId && !isNaN(parseInt(newId))) { await Promise.all([loadDetail(), loadTaskNodes(), loadTaskScenarios()]) } })
</script>

<template>
  <div v-loading="loading" class="task-detail-page">
    <!-- 顶部任务信息 -->
    <div class="task-header">
      <div class="task-header-left">
        <div class="task-title-row">
          <template v-if="editingName">
            <el-input v-model="nameInput" size="small" style="width:300px" @keyup.enter="saveName" @keyup.escape="cancelEditName" />
            <el-button type="primary" size="small" text @click="saveName">保存</el-button>
            <el-button size="small" text @click="cancelEditName">取消</el-button>
          </template>
          <template v-else>
            <h2 style="margin:0;font-size:18px">{{ task.name || `任务 #${taskId}` }}</h2>
            <el-button size="small" text @click="startEditName" style="margin-left:4px"><el-icon><Edit /></el-icon></el-button>
          </template>
        </div>
        <div class="task-meta">
          <el-tag :type="statusType(task.status)" size="small">{{ statusLabel(task.status) }}</el-tag>
          <span v-if="task.workspace_id" class="meta-item"><el-icon><Folder /></el-icon> {{ workspaceName }}</span>
          <span class="meta-item"><el-icon><Calendar /></el-icon> {{ task.created_at || '-' }}</span>
          <span v-if="task.started_at" class="meta-item"><el-icon><VideoPlay /></el-icon> {{ task.started_at }}</span>
          <span v-if="task.finished_at" class="meta-item"><el-icon><CircleCheck /></el-icon> {{ task.finished_at }}</span>
        </div>
      </div>
      <div class="task-header-right">
        <el-button v-if="['pending','failed','cancelled','completed','timeout','partial_failed'].includes(task.status)" type="success" size="small" @click="handleStart">立即运行</el-button>
        <el-button v-if="['running','checking'].includes(task.status)" type="warning" size="small" @click="handlePause">暂停</el-button>
        <el-button v-if="['paused', 'stopped'].includes(task.status)" type="success" size="small" @click="handleResume">继续运行</el-button>
        <el-button size="small" @click="handleClone"><el-icon><CopyDocument /></el-icon> 克隆</el-button>
        <el-dropdown size="small">
          <el-button size="small">更多<el-icon><ArrowDown /></el-icon></el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item @click="handleExport('xlsx')">导出 Excel</el-dropdown-item>
              <el-dropdown-item @click="handleExport('csv')">导出 CSV</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-button v-if="['running','pending','paused','scheduled'].includes(task.status) && !['cancelling','pausing','force_stopping'].includes(task.status)" type="warning" size="small" @click="handleCancel">取消</el-button>
        <el-button v-if="['running','checking','pending','stopping','cancelling','pausing','scheduled'].includes(task.status) && task.status !== 'force_stopping'" type="danger" size="small" @click="handleForceStop">强制停止</el-button>
        <el-button v-if="'failed,partial_failed'.includes(task.status)" type="primary" size="small" @click="handleRetryFailed">重试失败</el-button>
        <el-popconfirm v-if="!['running','pending','scheduled'].includes(task.status)" title="确定删除?" @confirm="handleDelete">
          <template #reference><el-button type="danger" size="small">删除</el-button></template>
        </el-popconfirm>
      </div>
    </div>

    <!-- Tab 区域 -->
    <el-card class="tab-card">
      <el-tabs v-model="activeTab">
        <!-- ===== 任务详情 ===== -->
        <el-tab-pane label="任务详情" name="detail">
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item label="任务名称">
              <template v-if="editingName">
                <el-input v-model="nameInput" size="small" style="width:260px" @keyup.enter="saveName" @keyup.escape="cancelEditName" />
                <el-button type="primary" size="small" text @click="saveName" style="margin-left:4px">保存</el-button>
                <el-button size="small" text @click="cancelEditName">取消</el-button>
              </template>
              <template v-else>
                <span>{{ task.name }}</span>
                <el-button size="small" text @click="startEditName" style="margin-left:4px"><el-icon><Edit /></el-icon></el-button>
              </template>
            </el-descriptions-item>
            <el-descriptions-item label="任务ID">{{ taskId }}</el-descriptions-item>
            <el-descriptions-item label="状态"><el-tag :type="statusType(task.status)" size="small">{{ statusLabel(task.status) }}</el-tag></el-descriptions-item>
            <el-descriptions-item label="错误信息" v-if="task.error_msg">{{ task.error_msg }}</el-descriptions-item>
          </el-descriptions>
          <div style="display:flex;gap:24px;align-items:center;margin-top:12px;padding:8px 12px;background:#fafafa;border-radius:6px">
            <div style="display:flex;align-items:center;gap:6px">
              <span style="color:#606266;font-size:13px;white-space:nowrap">任务空间</span>
              <el-select :model-value="task.workspace_id" @change="updateWorkspace" size="small" style="width:160px" placeholder="选择空间">
                <el-option :value="null" label="未分类" />
                <el-option v-for="ws in workspaces" :key="ws.id" :value="ws.id" :label="ws.name" />
              </el-select>
            </div>
            <div style="display:flex;align-items:center;gap:6px">
              <span style="color:#606266;font-size:13px;white-space:nowrap">定时启动</span>
              <el-date-picker
                v-model="scheduledAtLocal"
                type="datetime"
                placeholder="不设定"
                size="small"
                format="YYYY-MM-DD HH:mm:ss"
                value-format="YYYY-MM-DD HH:mm:ss"
                style="width:200px"
                @change="updateScheduledAt"
                :clearable="true"
              />
            </div>
          </div>
        </el-tab-pane>

        <!-- ===== 测试节点 ===== -->
        <el-tab-pane label="测试节点" name="nodes">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">
            <span>共 {{ taskNodes.length }} 个节点</span>
            <el-button type="primary" size="small" @click="addNodeVisible = true">添加节点</el-button>
          </div>
          <el-table :data="taskNodes" size="small" border style="width:100%" v-if="taskNodes.length">
            <el-table-column prop="node_name" label="节点名称" min-width="120" />
            <el-table-column prop="host" label="IP地址" width="140" />
            <el-table-column label="设备路径" min-width="200">
              <template #default="{ row }">
                <div style="display:flex;align-items:center;gap:4px">
                  <el-input v-if="editNodeDevices[row.id] !== undefined" v-model="editNodeDevices[row.id]" size="small" @keyup.enter="handleUpdateNodeDevices(row.id, editNodeDevices[row.id])" @keyup.escape="finishEditNodeDevices(row.id)" style="flex:1" />
                  <el-button v-if="editNodeDevices[row.id] !== undefined" size="small" type="primary" @click="handleUpdateNodeDevices(row.id, editNodeDevices[row.id])">保存</el-button>
                  <el-button v-if="editNodeDevices[row.id] !== undefined" size="small" @click="finishEditNodeDevices(row.id)">取消</el-button>
                  <template v-else>
                    <span>{{ row.devices }}</span>
                    <el-button size="small" text @click="startEditNodeDevices(row.id, row.devices)"><el-icon><Edit /></el-icon></el-button>
                  </template>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="80" fixed="right">
              <template #default="{ row }">
                <el-popconfirm title="确定删除此节点?" @confirm="handleDeleteNode(row.id)">
                  <template #reference><el-button size="small" text type="danger">删除</el-button></template>
                </el-popconfirm>
              </template>
            </el-table-column>
          </el-table>
          <el-empty v-else description="暂无节点，点击右上角添加" :image-size="60" />
        </el-tab-pane>

        <!-- ===== IO 用例 ===== -->
        <el-tab-pane label="IO用例" name="io">
          <div style="margin-bottom:12px">
            <el-button type="primary" size="small" @click="addScenarioVisible = true">添加场景</el-button>
          </div>
          <template v-if="taskScenarios.length">
            <el-collapse v-model="expandedScenarios">
              <el-collapse-item v-for="(sc, scIdx) in taskScenarios" :key="sc.name" :name="sc.name">
                <template #title>
                  <div style="display:flex;align-items:center;gap:8px;width:100%" @click.stop>
                    <el-button-group size="small">
                      <el-button :disabled="scIdx === 0" @click="moveScenario(sc.name, 'up')"><el-icon><ArrowUp /></el-icon></el-button>
                      <el-button :disabled="scIdx === taskScenarios.length - 1" @click="moveScenario(sc.name, 'down')"><el-icon><ArrowDown /></el-icon></el-button>
                    </el-button-group>
                    <span style="font-weight:600;font-size:14px">{{ sc.name }}</span>
                    <el-tag size="small" type="info">{{ sc.subtasks.length }} 个子任务</el-tag>
                    <div style="flex:1" />
                    <el-button type="primary" size="small" text @click="openScenarioEdit(sc)" :disabled="sc.subtasks.length > 0 && sc.subtasks.every(st => st.status === 'running')">
                      <el-icon><Edit /></el-icon> 编辑
                    </el-button>
                    <el-popconfirm :title="`确定删除场景「${sc.name}」?`" @confirm="removeScenarioFromTask(sc.name)">
                      <template #reference><el-button type="danger" size="small" text><el-icon><Delete /></el-icon></el-button></template>
                    </el-popconfirm>
                  </div>
                </template>
                <el-table :data="sc.subtasks" size="small" border style="width:100%">
                  <el-table-column prop="id" label="ID" width="60" />
                  <el-table-column label="IO模型" min-width="160">
                    <template #default="{ row }">{{ ioModelName(row, false) }}</template>
                  </el-table-column>
                  <el-table-column prop="node_name" label="节点" width="100" />
                  <el-table-column label="状态" width="90" align="center">
                    <template #default="{ row }"><el-tag :type="statusType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag></template>
                  </el-table-column>
                </el-table>
              </el-collapse-item>
            </el-collapse>
          </template>
          <el-empty v-else description="暂无IO用例" :image-size="60" />
        </el-tab-pane>

        <!-- ===== 性能抖动 ===== -->
        <el-tab-pane label="性能抖动" name="jitter">
          <div class="jitter-filters">
            <label class="jitter-filter-label">节点 :</label>
            <el-select v-model="jitterNodeFilter" placeholder="全部节点" clearable multiple collapse-tags filterable size="small" style="width:180px">
              <el-option v-for="n in jitterNodes" :key="n" :value="n" :label="n" />
            </el-select>
            <label class="jitter-filter-label">分区 :</label>
            <el-select v-model="jitterDeviceFilter" placeholder="全部分区" clearable multiple collapse-tags filterable size="small" style="width:200px">
              <el-option v-for="d in jitterDevices" :key="d.value" :value="d.value" :label="d.label" />
            </el-select>
            <label class="jitter-filter-label">场景 :</label>
            <el-select v-model="jitterScenarioFilter" placeholder="全部场景" clearable filterable size="small" style="width:150px">
              <el-option v-for="s in jitterScenarioOptions" :key="s" :value="s" :label="s" />
            </el-select>
            <label class="jitter-filter-label">IO模型 :</label>
            <el-select v-model="chartIoModelKey" placeholder="全部IO模型" clearable filterable size="small" style="width:280px">
              <el-option :value="null" label="全部IO模型" />
              <el-option v-for="opt in jitterIoModelOptions" :key="opt.key" :value="opt.key" :label="opt.label" />
            </el-select>
            <el-button type="primary" size="small" @click="queryJitterData" :loading="latencyLoading">查询</el-button>
          </div>
          <div v-if="totalSeconds > 1800 && latencyData.length >= 30" class="preset-range-bar">
            <span class="preset-label">时间窗格 :</span>
            <el-button size="small" @click="applyPresetRange(600)">最近10分钟</el-button>
            <el-button size="small" @click="applyPresetRange(1800)">最近30分钟</el-button>
            <el-button size="small" @click="applyPresetRange(3600)">最近1小时</el-button>
            <el-button size="small" type="info" plain @click="resetTimeRange">重置</el-button>
            <span v-if="zoomStartSecond != null && zoomEndSecond != null" class="range-display">{{ formatRangeDisplay(zoomStartSecond, zoomEndSecond) }}</span>
          </div>

          <el-card class="mb-16 chart-card" shadow="never" style="border-radius:8px">
            <template #header><span style="font-weight:600">时延趋势 <el-tag v-if="latencyData.length" type="info" size="small">{{ latencyData.length }} 点</el-tag></span></template>
            <div ref="latChartRef" v-loading="latencyLoading" style="height:400px;width:100%"></div>
          </el-card>
          <el-card shadow="never" class="chart-card" style="border-radius:8px">
            <template #header><span style="font-weight:600">IOPS / BW 趋势</span></template>
            <div ref="iopsBwChartRef" style="height:350px;width:100%"></div>
          </el-card>
        </el-tab-pane>

        <!-- ===== 性能详情 ===== -->
        <el-tab-pane label="性能详情" name="perf">
          <!-- 性能对比 -->
          <el-card shadow="never" style="margin-bottom:16px;border-radius:8px">
            <template #header>
              <div style="display:flex;justify-content:space-between;align-items:center">
                <span style="font-weight:600">性能对比</span>
                <div style="display:flex;gap:8px">
                  <el-button size="small" type="success" @click="exportCompareExcel" :disabled="!compareData">导出对比</el-button>
                  <el-button size="small" type="warning" @click="createTaskFromFailedCompare" :disabled="!baselineTaskId">一键创建复测任务</el-button>
                  <el-button size="small" text @click="compareVisible = !compareVisible">
                    {{ compareVisible ? '收起' : '展开' }}
                  </el-button>
                </div>
              </div>
            </template>
            <div v-show="compareVisible">
              <div style="display:flex;align-items:center;gap:8px;margin-bottom:12px;flex-wrap:wrap">
                <label class="jitter-filter-label">基线任务 :</label>
                <el-select v-model="baselineTaskId" placeholder="选择基线任务" clearable filterable size="small" style="width:280px">
                  <el-option v-for="t in baselineTasks" :key="t.id" :value="t.id" :label="`#${t.id} ${t.name}`" />
                </el-select>
                <el-button type="primary" size="small" @click="loadCompareData" :loading="compareLoading" :disabled="!baselineTaskId">对比</el-button>
              </div>
              <!-- Compare results -->
              <template v-if="compareData">
                <el-alert :type="compareData.overall === 'PASS' ? 'success' : compareData.overall === 'WARN' ? 'warning' : 'error'" :closable="false" style="margin-bottom:12px">
                  <template #title>
                    对比结果: {{ compareData.overall }}
                    <span style="margin-left:12px;color:#888">PASS: {{ compareData.pass_count }} / WARN: {{ compareData.warn_count }} / FAIL: {{ compareData.fail_count }}</span>
                  </template>
                </el-alert>
                <el-table :data="compareData.compare_results" size="small" border style="width:100%" :default-sort="{ prop: 'scenario', order: 'ascending' }">
                  <el-table-column prop="scenario" label="IO模型" min-width="180" show-overflow-tooltip sortable />
                  <el-table-column prop="node_name" label="子任务数" width="90" align="center" sortable />
                  <el-table-column label="IOPS" width="140" sortable :sort-by="(r) => r.metrics.iops?.change_pct ?? -999">
                    <template #default="{ row }">
                      <template v-if="row.metrics.iops">
                        <span :style="{color: row.metrics.iops.status === 'FAIL' ? '#f56c6c' : row.metrics.iops.status === 'WARN' ? '#e6a23c' : '#67c23a'}">
                          {{ row.metrics.iops.current?.toLocaleString() }}
                        </span>
                        <span style="color:#999;margin:0 4px">vs</span>
                        <span style="color:#999">{{ row.metrics.iops.baseline?.toLocaleString() }}</span>
                        <el-tag :type="row.metrics.iops.status === 'FAIL' ? 'danger' : row.metrics.iops.status === 'WARN' ? 'warning' : 'success'" size="small" style="margin-left:4px">
                          {{ row.metrics.iops.change_pct > 0 ? '+' : '' }}{{ row.metrics.iops.change_pct }}%
                        </el-tag>
                      </template>
                      <span v-else style="color:#999">-</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="BW" width="140" sortable :sort-by="(r) => r.metrics.bw?.change_pct ?? -999">
                    <template #default="{ row }">
                      <template v-if="row.metrics.bw">
                        <span :style="{color: row.metrics.bw.status === 'FAIL' ? '#f56c6c' : row.metrics.bw.status === 'WARN' ? '#e6a23c' : '#67c23a'}">
                          {{ row.metrics.bw.current?.toLocaleString() }}
                        </span>
                        <span style="color:#999;margin:0 4px">vs</span>
                        <span style="color:#999">{{ row.metrics.bw.baseline?.toLocaleString() }}</span>
                        <el-tag :type="row.metrics.bw.status === 'FAIL' ? 'danger' : row.metrics.bw.status === 'WARN' ? 'warning' : 'success'" size="small" style="margin-left:4px">
                          {{ row.metrics.bw.change_pct > 0 ? '+' : '' }}{{ row.metrics.bw.change_pct }}%
                        </el-tag>
                      </template>
                      <span v-else style="color:#999">-</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="Lat_Avg" width="140" sortable :sort-by="(r) => r.metrics.lat_avg?.change_pct ?? -999">
                    <template #default="{ row }">
                      <template v-if="row.metrics.lat_avg">
                        <span :style="{color: row.metrics.lat_avg.status === 'FAIL' ? '#f56c6c' : row.metrics.lat_avg.status === 'WARN' ? '#e6a23c' : '#67c23a'}">
                          {{ row.metrics.lat_avg.current?.toLocaleString() }}
                        </span>
                        <span style="color:#999;margin:0 4px">vs</span>
                        <span style="color:#999">{{ row.metrics.lat_avg.baseline?.toLocaleString() }}</span>
                        <el-tag :type="row.metrics.lat_avg.status === 'FAIL' ? 'danger' : row.metrics.lat_avg.status === 'WARN' ? 'warning' : 'success'" size="small" style="margin-left:4px">
                          {{ row.metrics.lat_avg.change_pct > 0 ? '+' : '' }}{{ row.metrics.lat_avg.change_pct }}%
                        </el-tag>
                      </template>
                      <span v-else style="color:#999">-</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="P99" width="140" sortable :sort-by="(r) => r.metrics.lat_99?.change_pct ?? -999">
                    <template #default="{ row }">
                      <template v-if="row.metrics.lat_99">
                        <span :style="{color: row.metrics.lat_99.status === 'FAIL' ? '#f56c6c' : row.metrics.lat_99.status === 'WARN' ? '#e6a23c' : '#67c23a'}">
                          {{ row.metrics.lat_99.current?.toLocaleString() }}
                        </span>
                        <span style="color:#999;margin:0 4px">vs</span>
                        <span style="color:#999">{{ row.metrics.lat_99.baseline?.toLocaleString() }}</span>
                        <el-tag :type="row.metrics.lat_99.status === 'FAIL' ? 'danger' : row.metrics.lat_99.status === 'WARN' ? 'warning' : 'success'" size="small" style="margin-left:4px">
                          {{ row.metrics.lat_99.change_pct > 0 ? '+' : '' }}{{ row.metrics.lat_99.change_pct }}%
                        </el-tag>
                      </template>
                      <span v-else style="color:#999">-</span>
                    </template>
                  </el-table-column>
                </el-table>
              </template>
            </div>
          </el-card>

          <!-- 基线性能对比 -->
          <el-card shadow="never" style="margin-bottom:16px;border-radius:8px">
            <template #header>
              <div style="display:flex;justify-content:space-between;align-items:center">
                <span style="font-weight:600">基线性能对比</span>
                <div style="display:flex;gap:8px">
                  <el-button size="small" type="success" @click="exportBlCompareExcel" :disabled="!blCompareData">导出对比</el-button>
                  <el-button size="small" text @click="blCompareVisible = !blCompareVisible">
                    {{ blCompareVisible ? '收起' : '展开' }}
                  </el-button>
                </div>
              </div>
            </template>
            <div v-show="blCompareVisible">
              <div style="display:flex;align-items:center;gap:8px;margin-bottom:12px;flex-wrap:wrap">
                <label class="jitter-filter-label">分类 :</label>
                <el-select v-model="blSelectedCategory" placeholder="选择分类" clearable size="small" style="width:140px" @change="onBlCategoryChange">
                  <el-option v-for="c in blVersions" :key="c.name" :value="c.name" :label="c.display_name || c.name" />
                </el-select>
                <label class="jitter-filter-label">版本 :</label>
                <el-select v-model="blSelectedVersionId" placeholder="选择版本" clearable size="small" style="width:180px" @change="onBlVersionChange" :disabled="!blSelectedCategory">
                  <el-option v-for="v in (blVersions.find(c => c.name === blSelectedCategory)?.versions || [])" :key="v.id" :value="v.id" :label="v.version" />
                </el-select>
                <label class="jitter-filter-label">环境 :</label>
                <el-select v-model="blSelectedEnvId" placeholder="选择环境" clearable size="small" style="width:160px" :disabled="!blSelectedVersionId" @change="onBlEnvChange">
                  <el-option v-for="e in blEnvOptions" :key="e.id" :value="e.id" :label="e.name || e.env_name || ('环境#' + e.id)" />
                </el-select>
                <label class="jitter-filter-label">维度 :</label>
                <el-select v-model="blSelectedPerfLevel" placeholder="选择维度" clearable size="small" style="width:120px" :disabled="!blSelectedEnvId">
                  <el-option v-for="p in blPerfLevelOptions" :key="p" :value="p" :label="p" />
                </el-select>
                <el-button type="primary" size="small" @click="loadBaselineCompareResult" :loading="blCompareLoading" :disabled="!blSelectedPerfLevel">对比</el-button>
              </div>
              <!-- 基线对比结果 -->
              <template v-if="blCompareData">
                <div style="display:flex;gap:16px;margin-bottom:12px;align-items:center">
                  <el-tag :type="blCompareData.summary.pass_rate >= 80 ? 'success' : blCompareData.summary.pass_rate >= 50 ? 'warning' : 'danger'" size="large">
                    通过率 {{ blCompareData.summary.pass_rate }}%
                  </el-tag>
                  <span style="color:#888;font-size:13px">
                    总计 {{ blCompareData.summary.total }} 项 / 通过 {{ blCompareData.summary.passed }} 项 / 未通过 {{ blCompareData.summary.failed }} 项
                  </span>
                  <span v-if="blCompareData.baseline_info" style="color:#999;font-size:12px;margin-left:auto">
                    基线: {{ blCompareData.baseline_info.version }} / {{ blCompareData.baseline_info.env_name }} / {{ blCompareData.baseline_info.perf_level }}
                  </span>
                </div>
                <el-table :data="blCompareData.data" size="small" border style="width:100%" :default-sort="{ prop: 'test_case', order: 'ascending' }" :row-class-name="({row}) => row.status === 'failed' ? 'bl-row-failed' : ''">
                  <el-table-column prop="test_case" label="测试用例" min-width="160" show-overflow-tooltip sortable />
                  <el-table-column label="匹配方式" width="80" align="center" sortable :sort-by="(r) => r.match_method || ''">
                    <template #default="{ row }">
                      <el-tag size="small" :type="row.match_method === 'exact' ? 'success' : row.match_method === 'fuzzy' ? 'warning' : 'info'">{{ row.match_method }}</el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column label="IOPS" width="160" sortable :sort-by="(r) => r.diff.iops ?? -999">
                    <template #default="{ row }">
                      <template v-if="row.diff.iops != null">
                        <span :style="{color: blDiffColor(row.diff.iops, 'iops')}">{{ row.current?.iops?.toLocaleString() || '-' }}</span>
                        <span style="color:#bbb;margin:0 3px">vs</span>
                        <span style="color:#999">{{ row.baseline?.iops?.toLocaleString() || '-' }}</span>
                        <span :style="{color: blDiffColor(row.diff.iops, 'iops'), marginLeft:'4px', fontSize:'12px'}">{{ row.diff.iops > 0 ? '+' : '' }}{{ row.diff.iops.toFixed(1) }}%</span>
                      </template>
                      <span v-else style="color:#ccc">-</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="BW(MiB/s)" width="160" sortable :sort-by="(r) => r.diff.bw ?? -999">
                    <template #default="{ row }">
                      <template v-if="row.diff.bw != null">
                        <span :style="{color: blDiffColor(row.diff.bw, 'bw')}">{{ row.current?.bw?.toLocaleString() || '-' }}</span>
                        <span style="color:#bbb;margin:0 3px">vs</span>
                        <span style="color:#999">{{ row.baseline?.bw?.toLocaleString() || '-' }}</span>
                        <span :style="{color: blDiffColor(row.diff.bw, 'bw'), marginLeft:'4px', fontSize:'12px'}">{{ row.diff.bw > 0 ? '+' : '' }}{{ row.diff.bw.toFixed(1) }}%</span>
                      </template>
                      <span v-else style="color:#ccc">-</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="Lat_Avg" width="160" sortable :sort-by="(r) => r.diff.lat_avg ?? -999">
                    <template #default="{ row }">
                      <template v-if="row.diff.lat_avg != null">
                        <span :style="{color: blDiffColor(row.diff.lat_avg, 'lat_avg')}">{{ row.current?.lat_avg?.toLocaleString() || '-' }}</span>
                        <span style="color:#bbb;margin:0 3px">vs</span>
                        <span style="color:#999">{{ row.baseline?.lat_avg?.toLocaleString() || '-' }}</span>
                        <span :style="{color: blDiffColor(row.diff.lat_avg, 'lat_avg'), marginLeft:'4px', fontSize:'12px'}">{{ row.diff.lat_avg > 0 ? '+' : '' }}{{ row.diff.lat_avg.toFixed(1) }}%</span>
                      </template>
                      <span v-else style="color:#ccc">-</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="P99" width="160" sortable :sort-by="(r) => r.diff.lat_99 ?? -999">
                    <template #default="{ row }">
                      <template v-if="row.diff.lat_99 != null">
                        <span :style="{color: blDiffColor(row.diff.lat_99, 'lat_99')}">{{ row.current?.lat_99?.toLocaleString() || '-' }}</span>
                        <span style="color:#bbb;margin:0 3px">vs</span>
                        <span style="color:#999">{{ row.baseline?.lat_99?.toLocaleString() || '-' }}</span>
                        <span :style="{color: blDiffColor(row.diff.lat_99, 'lat_99'), marginLeft:'4px', fontSize:'12px'}">{{ row.diff.lat_99 > 0 ? '+' : '' }}{{ row.diff.lat_99.toFixed(1) }}%</span>
                      </template>
                      <span v-else style="color:#ccc">-</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="趋势" width="70" align="center" sortable :sort-by="(r) => r.trend || ''">
                    <template #default="{ row }">
                      <span :style="{color: row.trend === 'up' ? '#67c23a' : row.trend === 'down' ? '#f56c6c' : '#999', fontWeight: 600}">{{ blTrendIcon(row.trend) }}</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="判定" width="80" align="center" sortable :sort-by="(r) => r.status || ''">
                    <template #default="{ row }">
                      <el-tag :type="row.status === 'passed' ? 'success' : 'danger'" size="small">{{ row.status === 'passed' ? '通过' : '未通过' }}</el-tag>
                    </template>
                  </el-table-column>
                </el-table>
              </template>
            </div>
          </el-card>

          <div class="perf-toggle">
            <el-switch v-model="perfAggregatedOn" active-text="聚合视图" inactive-text="明细视图" />
            <el-button type="success" size="small" @click="exportPerfExcel" style="margin-left:12px">导出Excel</el-button>
            <el-button type="warning" size="small" @click="openBaselineDialog" :disabled="!['completed', 'partial_failed', 'failed'].includes(task.status)">设为基线</el-button>
          </div>
          <!-- 聚合视图 -->
          <el-table v-if="perfAggregatedOn && perfAggregated.length" :data="perfAggregated" size="small" style="width:100%" border :default-sort="{ prop: 'model', order: 'ascending' }">
            <el-table-column prop="model" label="IO模型" min-width="180" sortable />
            <el-table-column prop="devices" label="设备" min-width="120" align="center" show-overflow-tooltip sortable />
            <el-table-column prop="count" label="子任务数" width="80" align="center" sortable />
            <el-table-column label="开始时间" width="160" sortable :sort-by="(r) => r.started_at || ''"><template #default="{ row }">{{ row.started_at || '-' }}</template></el-table-column>
            <el-table-column label="结束时间" width="160" sortable :sort-by="(r) => r.finished_at || ''"><template #default="{ row }">{{ row.finished_at || '-' }}</template></el-table-column>
            <el-table-column label="IOPS" width="100" align="right" sortable :sort-by="(r) => r.iops ?? -1"><template #default="{ row }">{{ row.iops != null ? row.iops.toLocaleString() : '-' }}</template></el-table-column>
            <el-table-column label="BW(MiB/s)" width="110" align="right" sortable :sort-by="(r) => r.bw ?? -1"><template #default="{ row }">{{ row.bw != null ? row.bw.toFixed(2) : '-' }}</template></el-table-column>
            <el-table-column label="Lat_Avg(us)" width="110" align="right" sortable :sort-by="(r) => r.lat_avg ?? -1"><template #default="{ row }">{{ row.lat_avg != null ? row.lat_avg.toFixed(1) : '-' }}</template></el-table-column>
            <el-table-column label="P99(us)" width="100" align="right" sortable :sort-by="(r) => r.lat_99 ?? -1"><template #default="{ row }">{{ row.lat_99 != null ? row.lat_99.toFixed(1) : '-' }}</template></el-table-column>
            <el-table-column label="P99.9(us)" width="100" align="right" sortable :sort-by="(r) => r.lat_999 ?? -1"><template #default="{ row }">{{ row.lat_999 != null ? row.lat_999.toFixed(1) : '-' }}</template></el-table-column>
            <el-table-column label="P99.99(us)" width="105" align="right" sortable :sort-by="(r) => r.lat_9999 ?? -1"><template #default="{ row }">{{ row.lat_9999 != null ? row.lat_9999.toFixed(1) : '-' }}</template></el-table-column>
            <el-table-column label="Max(us)" width="100" align="right" sortable :sort-by="(r) => r.lat_max ?? -1"><template #default="{ row }">{{ row.lat_max != null ? row.lat_max.toFixed(1) : '-' }}</template></el-table-column>
          </el-table>
            <!-- 明细视图 -->
            <el-table v-else-if="!perfAggregatedOn && perfDisplay.length" :data="perfDisplay" size="small" style="width:100%" border :default-sort="{ prop: 'id', order: 'ascending' }">
              <el-table-column prop="id" label="ID" width="50" sortable />
              <el-table-column prop="scenario_name" label="场景" min-width="100" show-overflow-tooltip sortable />
              <el-table-column prop="device" label="设备" width="100" sortable />
              <el-table-column label="IO模型" min-width="160" sortable :sort-by="(r) => ioModelName(r)"><template #default="{ row }">{{ ioModelName(row) }}</template></el-table-column>
              <el-table-column label="开始时间" width="160" sortable :sort-by="(r) => r.started_at || ''"><template #default="{ row }">{{ row.started_at || '-' }}</template></el-table-column>
              <el-table-column label="结束时间" width="160" sortable :sort-by="(r) => r.finished_at || ''"><template #default="{ row }">{{ row.finished_at || '-' }}</template></el-table-column>
              <el-table-column label="IOPS" width="100" align="right" sortable :sort-by="(r) => r.iops ?? -1"><template #default="{ row }">{{ row.iops != null ? row.iops.toLocaleString() : '-' }}</template></el-table-column>
              <el-table-column label="BW(MiB/s)" width="100" align="right" sortable :sort-by="(r) => r.bw ?? -1"><template #default="{ row }">{{ row.bw != null ? row.bw : '-' }}</template></el-table-column>
              <el-table-column label="Lat_Avg(us)" width="100" align="right" sortable :sort-by="(r) => r.lat_avg ?? -1"><template #default="{ row }">{{ row.lat_avg != null ? row.lat_avg : '-' }}</template></el-table-column>
              <el-table-column label="P99(us)" width="90" align="right" sortable :sort-by="(r) => r.lat_99 ?? -1"><template #default="{ row }">{{ row.lat_99 != null ? row.lat_99 : '-' }}</template></el-table-column>
              <el-table-column label="P99.9(us)" width="95" align="right" sortable :sort-by="(r) => r.lat_999 ?? -1"><template #default="{ row }">{{ row.lat_999 != null ? row.lat_999 : '-' }}</template></el-table-column>
              <el-table-column label="P99.99(us)" width="100" align="right" sortable :sort-by="(r) => r.lat_9999 ?? -1"><template #default="{ row }">{{ row.lat_9999 != null ? row.lat_9999 : '-' }}</template></el-table-column>
              <el-table-column label="Max(us)" width="90" align="right" sortable :sort-by="(r) => r.lat_max ?? -1"><template #default="{ row }">{{ row.lat_max != null ? row.lat_max : '-' }}</template></el-table-column>
            </el-table>
            <el-empty v-else description="暂无完成的子任务数据" />
        </el-tab-pane>

        <!-- ===== 环境配置 ===== -->
        <el-tab-pane label="环境配置" name="env">
          <el-form :model="envForm" label-width="100px" v-loading="envLoading" style="max-width:700px">
            <el-form-item label="版本">
              <el-input v-model="envForm.version" placeholder="如: V100R001C00" />
            </el-form-item>
            <el-form-item label="集群信息">
              <el-input v-model="envForm.cluster_info" type="textarea" :rows="3" placeholder="集群名称、节点配置等" />
            </el-form-item>
            <el-form-item label="存储池配置">
              <el-input v-model="envForm.pool_config" type="textarea" :rows="3" placeholder="存储池类型、冗余策略等" />
            </el-form-item>
            <el-form-item label="备注">
              <el-input v-model="envForm.notes" type="textarea" :rows="2" placeholder="其他环境信息" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" @click="saveEnvironment">保存</el-button>
              <el-button @click="loadEnvironment">获取</el-button>
            </el-form-item>
          </el-form>
        </el-tab-pane>

        <!-- ===== 平台日志 ===== -->
        <el-tab-pane label="平台日志" name="logs">
          <div class="logs-toolbar">
            <el-switch v-model="logsAutoRefresh" active-text="自动刷新" inactive-text="手动刷新" @change="(v) => v && activeTab === 'logs' ? startLogsAutoRefresh() : stopLogsAutoRefresh()" />
            <el-button size="small" @click="loadLogs" :loading="logsLoading" style="margin-left:12px">刷新</el-button>
            <span v-if="logsData" style="margin-left:12px;color:#888;font-size:12px">{{ logsData.progress_log?.length || 0 }} 条平台日志</span>
          </div>

          <template v-if="logsData">
            <!-- 任务级错误 -->
            <el-alert v-if="logsData.task_error_msg" type="error" :closable="false" style="margin-bottom:12px">
              <template #title>任务错误: {{ logsData.task_error_msg }}</template>
            </el-alert>

            <!-- 平台执行日志 -->
            <el-card shadow="never" class="log-card">
              <template #header>
                <span style="font-weight:600">平台执行日志</span>
                <el-tag v-if="logsData.task_status" :type="statusType(logsData.task_status)" size="small" style="margin-left:8px">{{ statusLabel(logsData.task_status) }}</el-tag>
                <span v-if="logsData.task_started_at" style="margin-left:12px;color:#888;font-size:12px">开始: {{ logsData.task_started_at }}</span>
                <span v-if="logsData.task_finished_at" style="margin-left:12px;color:#888;font-size:12px">结束: {{ logsData.task_finished_at }}</span>
              </template>
              <div class="log-viewer">
                <div v-if="logsData.progress_log?.length" class="log-lines">
                  <div v-for="(line, i) in logsData.progress_log" :key="i" class="log-line" :class="{ 'log-error': line.includes('[ERROR]') || line.includes('[FAIL]'), 'log-warn': line.includes('[WARN]') }">{{ line }}</div>
                </div>
                <el-empty v-else description="暂无平台日志" :image-size="60" />
              </div>
            </el-card>
          </template>
          <el-empty v-else description="暂无日志数据" :image-size="80" />
        </el-tab-pane>

      </el-tabs>
    </el-card>

    <!-- 场景编辑弹窗 -->
    <el-dialog v-model="scenarioEditVisible" :title="`编辑场景 - ${scenarioEditForm.scenario_name}`" width="860px" :close-on-click-modal="false">
      <div class="scenario-edit-layout">
        <div class="scenario-edit-left">
          <el-form label-width="100px" size="default">
            <el-form-item label="场景">{{ scenarioEditForm.scenario_name }}</el-form-item>
            <el-form-item label="测试工具">
              <el-radio-group v-model="scenarioEditForm.tool">
                <el-radio value="fio">FIO</el-radio>
                <el-radio value="vdbench">VDBench</el-radio>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="Block Size">
              <el-input v-model="scenarioEditForm.bs" placeholder="如 4k,8k (逗号分隔)" @input="updateScenarioPreview" />
            </el-form-item>
            <el-form-item label="读写模式">
              <el-input v-model="scenarioEditForm.rw" placeholder="如 randread,read (逗号分隔)" @input="updateScenarioPreview" />
              <div style="font-size:12px;color:#888;margin-top:4px">可选: randread, randwrite, read, write, randrw</div>
            </el-form-item>
            <el-form-item label="IO Depth">
              <el-input v-model="scenarioEditForm.iodepth" placeholder="如 1,4,32 (逗号分隔)" @input="updateScenarioPreview" />
            </el-form-item>
            <el-form-item label="Numjobs"><el-input-number v-model="scenarioEditForm.numjobs" :min="1" :max="128" @change="updateScenarioPreview" /></el-form-item>
            <el-form-item label="Read%(rwmixread)"><el-input-number v-model="scenarioEditForm.readpct" :min="0" :max="100" @change="updateScenarioPreview" /></el-form-item>
            <el-form-item label="数据大小"><el-input v-model="scenarioEditForm.size" placeholder="如 10G (留空=全盘)" /></el-form-item>
            <el-form-item label="偏移量"><el-input v-model="scenarioEditForm.offset" placeholder="如 0 (留空=不偏移)" /></el-form-item>
            <el-form-item label="预热时间(s)"><el-input-number v-model="scenarioEditForm.rampTime" :min="0" /></el-form-item>
            <el-form-item label="运行时长(s)"><el-input-number v-model="scenarioEditForm.runtime" :min="1" /></el-form-item>
            <el-form-item label="选项">
              <el-checkbox v-model="scenarioEditForm.direct">direct=1</el-checkbox>
              <el-checkbox v-model="scenarioEditForm.time_based" style="margin-left:16px">time_based=1</el-checkbox>
            </el-form-item>
            <el-form-item label="扩展参数"><el-input v-model="scenarioEditForm.extra_opts" type="textarea" :rows="2" placeholder="额外FIO参数，如 --norandommap=1" /></el-form-item>
          </el-form>
        </div>
        <div class="scenario-edit-right">
          <h4 style="margin:0 0 8px;font-size:14px;color:#606266">IO 模型预览</h4>
          <el-tag size="small" type="info" style="margin-bottom:8px">共 {{ scenarioEditPreview.length }} 个组合</el-tag>
          <el-table :data="scenarioEditPreview" size="small" border style="width:100%" max-height="400">
            <el-table-column prop="bs" label="BS" width="70" />
            <el-table-column prop="rw" label="RW" width="120"><template #default="{ row }">{{ rwLabels[row.rw] || row.rw }}</template></el-table-column>
            <el-table-column prop="iodepth" label="Depth" width="60" />
            <el-table-column prop="label" label="模型" min-width="160" show-overflow-tooltip />
          </el-table>
        </div>
      </div>
      <template #footer>
        <el-button @click="scenarioEditVisible = false">取消</el-button>
        <el-button type="primary" @click="saveScenarioEdit">保存</el-button>
      </template>
    </el-dialog>

    <!-- 添加场景弹窗 -->
    <el-dialog v-model="addScenarioVisible" title="添加场景" width="600px" @open="searchAddScenarios">
      <el-input v-model="addScenarioKeyword" placeholder="输入关键字搜索场景" @input="onAddScenarioInput" clearable style="margin-bottom:12px" />
      <el-table :data="addScenarioResults" size="small" v-loading="addScenarioLoading" style="width:100%" border max-height="350">
        <el-table-column prop="name" label="场景名称" min-width="140" />
        <el-table-column label="BS/RW/Depth" min-width="160"><template #default="{ row }">{{ row.bs }} / {{ row.rw }} / {{ row.iodepth }}</template></el-table-column>
        <el-table-column label="操作" width="80"><template #default="{ row }"><el-button v-if="taskScenariosList.some(ts => ts.scenario_id === row.id)" type="info" size="small" text disabled>已添加</el-button><el-button v-else type="primary" size="small" text @click="addScenarioToTask(row.id)">添加</el-button></template></el-table-column>
      </el-table>
    </el-dialog>

    <!-- 添加节点弹窗 -->
    <el-dialog v-model="addNodeVisible" title="添加节点" width="450px">
      <el-form label-width="80px" size="default">
        <el-form-item label="选择节点">
          <el-select v-model="addNodeForm.node_id" placeholder="请选择节点" style="width:100%" filterable>
            <el-option v-for="n in availableNodes" :key="n.id" :label="`${n.name} (${n.host})`" :value="n.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="设备路径">
          <el-input v-model="addNodeForm.devices" placeholder="如: /dev/sdb,/dev/sdc" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="addNodeVisible = false">取消</el-button>
        <el-button type="primary" @click="handleAddNode">确定</el-button>
      </template>
    </el-dialog>

    <!-- 设为基线对话框 -->
    <el-dialog v-model="baselineDialogVisible" title="设为基线" width="700px" :close-on-click-modal="false">
      <el-form label-width="80px" style="margin-bottom: 16px">
        <el-form-item label="分类">
          <el-select v-model="blDlgCategory" placeholder="选择分类" filterable allow-create @change="onBlDlgCategoryChange" style="width:100%">
            <el-option v-for="c in baselineCategories" :key="c.id" :value="c.name" :label="c.display_name || c.name" />
          </el-select>
        </el-form-item>
        <el-form-item label="版本">
          <el-select v-model="blDlgVersion" placeholder="选择版本" filterable allow-create @change="onBlDlgVersionChange" style="width:100%">
            <el-option v-for="v in baselineVersions" :key="v.id" :value="v.version" :label="v.version" />
          </el-select>
        </el-form-item>
        <el-form-item label="环境">
          <el-select v-model="blDlgEnvName" placeholder="选择环境" filterable allow-create style="width:100%">
            <el-option v-for="e in baselineEnvironments" :key="e.id" :value="e.env_name" :label="e.env_name" />
          </el-select>
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="blDlgDescription" placeholder="可选描述信息" />
        </el-form-item>
      </el-form>
      <el-divider content-position="left">将录入的性能数据 (IO模型粒度)</el-divider>
      <el-table :data="blDlgEntries" v-loading="blDlgLoading" size="small" border style="width:100%" max-height="300">
        <template #empty>
          <div style="padding: 20px; color: #999; text-align: center;">
            当前任务没有已完成的子任务性能数据。<br/>
            请确保任务已成功执行并产生性能数据后再设为基线。
          </div>
        </template>
        <el-table-column prop="test_case" label="测试用例" min-width="200" show-overflow-tooltip />
        <el-table-column label="IOPS" width="100" align="right">
          <template #default="{ row }">{{ row.iops != null ? Number(row.iops).toLocaleString() : '-' }}</template>
        </el-table-column>
        <el-table-column label="BW(MiB/s)" width="110" align="right">
          <template #default="{ row }">{{ row.bw_mbs != null ? Number(row.bw_mbs).toFixed(2) : '-' }}</template>
        </el-table-column>
        <el-table-column label="Lat(ms)" width="90" align="right">
          <template #default="{ row }">{{ row.lat_ms != null ? Number(row.lat_ms).toFixed(2) : '-' }}</template>
        </el-table-column>
        <el-table-column label="P99(ms)" width="90" align="right">
          <template #default="{ row }">{{ row.lat_99_ms != null ? Number(row.lat_99_ms).toFixed(2) : '-' }}</template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="baselineDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="confirmSetBaseline" :loading="blDlgSaving" :disabled="!blDlgEntries.length">确认录入</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.task-detail-page { padding: 0; }
.task-header {
  display: flex; justify-content: space-between; align-items: flex-start;
  padding: 20px 24px; margin-bottom: 16px;
  background: #fff; border-radius: 8px; border: 1px solid #e8e8e8;
}
.task-header-left { flex: 1; }
.task-title-row { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.task-meta { display: flex; align-items: center; gap: 12px; color: #888; font-size: 13px; flex-wrap: wrap; }
.task-meta .meta-item { display: flex; align-items: center; gap: 4px; }
.task-header-right { display: flex; gap: 8px; align-items: center; }
.tab-card { border-radius: 8px; }
.tab-card :deep(.el-card__body) { padding: 16px 24px; }
.jitter-filters { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 16px; }
.jitter-filter-label { font-size: 13px; color: #606266; margin-right: 4px; white-space: nowrap; }
.preset-range-bar { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }
.preset-label { font-size: 13px; color: #606266; margin-right: 4px; white-space: nowrap; }
.range-display { margin-left: 12px; font-size: 13px; color: #409EFF; font-weight: 500; white-space: nowrap; }
.perf-toggle { margin-bottom: 16px; display: flex; align-items: center; gap: 12px; }
.chart-card { border-radius: 8px; }
.mb-16 { margin-bottom: 16px; }
.logs-toolbar { display: flex; align-items: center; margin-bottom: 16px; }
.log-card { border-radius: 8px; }
.log-viewer { max-height: 500px; overflow-y: auto; background: #1e1e1e; border-radius: 6px; padding: 12px; }
.log-lines { font-family: 'Consolas', 'Monaco', 'Courier New', monospace; font-size: 12px; line-height: 1.6; }
.log-line { color: #d4d4d4; padding: 1px 4px; border-radius: 2px; white-space: pre-wrap; word-break: break-all; }
.log-line:hover { background: rgba(255,255,255,0.06); }
.log-line.log-error { color: #f48771; background: rgba(244,135,113,0.1); }
.log-line.log-warn { color: #cca700; }
.subtask-header { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
.subtask-detail { padding: 4px 0; }
.log-error-text { color: #f56c6c; font-weight: 500; }
.scenario-edit-layout { display: flex; gap: 24px; }
.scenario-edit-left { flex: 1; min-width: 0; }
.scenario-edit-right { flex: 1; min-width: 0; border-left: 1px solid #e8e8e8; padding-left: 24px; }
:deep(.bl-row-failed) { background-color: #fef0f0 !important; }
:deep(.bl-row-failed:hover > td) { background-color: #fde2e2 !important; }
</style>
