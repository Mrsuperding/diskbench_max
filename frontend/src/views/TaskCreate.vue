<script setup>
import { ref, onMounted, computed } from 'vue'
import { ElMessage } from 'element-plus'
import { useRouter } from 'vue-router'
import api from '@/api'
import { useScenarioStore } from '@/stores/scenario'
import { useNodeStore } from '@/stores/node'
import { getWorkspaces } from '@/api/workspace'

const router = useRouter()
const scenarioStore = useScenarioStore()
const nodeStore = useNodeStore()
const submitting = ref(false)
const mode = ref('simple')
const workspaces = ref([])

const form = ref({
  name: new Date().toISOString().slice(0, 10).replace(/-/g, '') + '_' + new Date().toTimeString().slice(0, 8).replace(/:/g, ''),
  scenario_id: null, runtime: 0,
  selectedNodeIds: [], nodeDevices: {},
  workspace_id: null, version: '', notes: '', cluster_info: '', pool_config: '',
})

const advancedSubTasks = ref([])
const jumpHostMap = ref({})
const hostConfigs = ref([])
const testCases = ref([])
const selectedHostConfigIds = ref([])
const selectedTestCaseIds = ref([])
const nodeDevicesCache = ref({})

async function loadNodeDevices(nodeId) {
  if (nodeDevicesCache.value[nodeId]) return
  try {
    const res = await api.get(`/api/nodes/${nodeId}/devices`)
    if (res.success && res.devices && res.devices.length) {
      nodeDevicesCache.value[nodeId] = res.devices
    } else {
      nodeDevicesCache.value[nodeId] = []
    }
  } catch {
    nodeDevicesCache.value[nodeId] = []
  }
}

function getNodeDeviceOptions(nodeId) {
  const cached = nodeDevicesCache.value[nodeId]
  if (cached && cached.length) return cached
  return []
}

function onNodeSelectionChange() {
  for (const nid of form.value.selectedNodeIds) {
    loadNodeDevices(nid)
    if (!form.value.nodeDevices[nid]) form.value.nodeDevices[nid] = []
  }
}

async function refreshDevices(nodeId) {
  try {
    const res = await api.post(`/api/nodes/${nodeId}/discover_devices`)
    if (res.success && res.devices) {
      nodeDevicesCache.value[nodeId] = res.devices
    }
  } catch (e) {
    ElMessage.warning(`设备发现失败: ${e.message}`)
  }
}

async function loadData() {
  await Promise.all([scenarioStore.fetchScenarios(), nodeStore.fetchNodes()])
  if (scenarioStore.scenarios.length) form.value.scenario_id = scenarioStore.scenarios[0].id
  try {
    const res = await api.get('/api/jump_hosts') || []
    const jhs = res.jump_hosts || res.data || (Array.isArray(res) ? res : [])
    for (const jh of jhs) jumpHostMap.value[jh.id] = jh.name || jh.host
  } catch { /* ignore */ }
  try {
    const res = await getWorkspaces()
    workspaces.value = res.workspaces || []
  } catch { /* ignore */ }
  try {
    const [hcRes, tcRes] = await Promise.all([
      api.get('/api/test_host_configs'),
      api.get('/api/test_cases')
    ])
    hostConfigs.value = hcRes.configs || hcRes.data || []
    testCases.value = tcRes.cases || tcRes.data || []
  } catch { /* ignore */ }
}

const selectedScenario = computed(() => scenarioStore.scenarios.find(s => s.id === form.value.scenario_id))

function addAdvancedSubTask() {
  advancedSubTasks.value.push({
    scenario_id: form.value.scenario_id, node_id: null, device: '',
    exec_order: advancedSubTasks.value.length, runtime: 60, start_delay: 0,
  })
}

function removeAdvancedSubTask(idx) { advancedSubTasks.value.splice(idx, 1) }

async function handleSubmit() {
  if (!form.value.name) { ElMessage.warning('请填写任务名称'); return }
  submitting.value = true
  try {
    const payload = {
      mode: mode.value,
      task_name: form.value.name,
      version: form.value.version,
      notes: form.value.notes,
      cluster_info: form.value.cluster_info,
      pool_config: form.value.pool_config,
      workspace_id: form.value.workspace_id || null,
    }

    if (mode.value === 'simple') {
      payload.scenario_id = form.value.scenario_id
      payload.runtime = form.value.runtime
      payload.node_devices = {}
      for (const nid of form.value.selectedNodeIds) {
        const devs = form.value.nodeDevices[nid]
        if (Array.isArray(devs) && devs.length) {
          payload.node_devices[nid] = devs.join(',')
        } else if (typeof devs === 'string' && devs) {
          payload.node_devices[nid] = devs
        } else {
          ElMessage.warning('请为所有节点选择设备'); submitting.value = false; return
        }
      }
      if (form.value.selectedNodeIds.length === 0) {
        ElMessage.warning('请选择至少一个节点'); submitting.value = false; return
      }
    } else if (mode.value === 'diskbench') {
      payload.host_config_ids = selectedHostConfigIds.value
      payload.test_case_ids = selectedTestCaseIds.value
      if (!selectedHostConfigIds.value.length) {
        ElMessage.warning('请选择至少一个主机配置'); submitting.value = false; return
      }
      if (!selectedTestCaseIds.value.length) {
        ElMessage.warning('请选择至少一个测试用例'); submitting.value = false; return
      }
    } else {
      if (!advancedSubTasks.value.length) { ElMessage.warning('请添加子任务'); submitting.value = false; return }
      payload.sub_tasks = advancedSubTasks.value
    }

    const res = await api.post('/api/tasks/create', payload)
    if (res && res.success) {
      if (res.warnings && res.warnings.length) {
        ElMessage.warning({ message: res.warnings.join('; '), duration: 8000 })
      }
      ElMessage.success('任务已提交')
      router.push(`/tasks/${res.task_id}`)
    } else {
      ElMessage.error(res?.message || '提交失败')
    }
  } catch (e) {
    ElMessage.error(e.message)
  } finally { submitting.value = false }
}

onMounted(loadData)
</script>

<template>
  <div>
    <el-card>
      <template #header><span style="font-weight:600">发起测试</span></template>
      <el-form label-width="100px" size="default">
        <el-form-item label="任务名称"><el-input v-model="form.name" /></el-form-item>
        <el-form-item label="任务空间">
          <el-select v-model="form.workspace_id" clearable placeholder="未分类" style="width:100%">
            <el-option v-for="ws in workspaces" :key="ws.id" :label="ws.name" :value="ws.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="创建模式">
          <el-radio-group v-model="mode">
            <el-radio value="simple">简单模式</el-radio>
            <el-radio value="diskbench">Diskbench模式</el-radio>
            <el-radio value="advanced">高级模式</el-radio>
          </el-radio-group>
        </el-form-item>

        <template v-if="mode === 'simple'">
          <el-form-item label="场景">
            <el-select v-model="form.scenario_id" style="width:100%">
              <el-option v-for="sc in scenarioStore.scenarios" :key="sc.id" :label="sc.name" :value="sc.id">
                <span>{{ sc.name }}</span>
                <span style="color:#999;margin-left:8px">{{ sc.bs }} {{ sc.rw }} {{ sc.iodepth }}D</span>
              </el-option>
            </el-select>
          </el-form-item>
          <el-form-item label="运行时长(s)">
            <el-input-number v-model="form.runtime" :min="0" />
            <span style="color:#999;margin-left:8px">0=使用场景默认</span>
          </el-form-item>
          <el-form-item label="选择节点">
            <el-checkbox-group v-model="form.selectedNodeIds" @change="onNodeSelectionChange">
              <el-checkbox v-for="node in nodeStore.nodes" :key="node.id" :value="node.id" :label="node.id">
                {{ node.name }} ({{ node.host }}) {{ node.ssh_status === 'online' ? '' : '[离线]' }}
              </el-checkbox>
            </el-checkbox-group>
          </el-form-item>
          <el-form-item v-for="nid in form.selectedNodeIds" :key="nid" :label="设备">
            <el-select v-model="form.nodeDevices[nid]" multiple placeholder="选择设备" style="width:100%"
                       @focus="loadNodeDevices(nid)" :loading="!nodeDevicesCache[nid]">
              <el-option v-for="dev in getNodeDeviceOptions(nid)" :key="dev.id" :value="dev.device_path"
                         :label="`${dev.device_path} (${dev.size_gb}GB${dev.device_type === 'disk' ? '' : ' ' + dev.device_type})`">
              </el-option>
            </el-select>
            <el-button size="small" text type="primary" @click="refreshDevices(nid)" style="margin-left:8px">
              <el-icon><Refresh /></el-icon> 刷新
            </el-button>
            <span style="color:#999;margin-left:8px">{{ nodeStore.nodes.find(n => n.id === nid)?.name }}</span>
          </el-form-item>
        </template>

        <template v-else-if="mode === 'diskbench'">
          <el-form-item label="主机配置">
            <el-checkbox-group v-model="selectedHostConfigIds">
              <el-checkbox v-for="hc in hostConfigs" :key="hc.id" :value="hc.id" :label="hc.id">
                {{ hc.name }} ({{ hc.node_name || hc.host }}) → {{ hc.devices }}
              </el-checkbox>
            </el-checkbox-group>
            <div style="color:#999;margin-top:4px">定义"哪些主机参与测试"，先在<a href="/test-host-configs">主机配置</a>页添加</div>
          </el-form-item>
          <el-form-item label="测试用例">
            <el-checkbox-group v-model="selectedTestCaseIds">
              <el-checkbox v-for="tc in testCases" :key="tc.id" :value="tc.id" :label="tc.id">
                {{ tc.name }} ({{ tc.bs }}_{{ tc.rw }}_{{ tc.iodepth }}D_{{ tc.runtime }}s)
              </el-checkbox>
            </el-checkbox-group>
            <div style="color:#999;margin-top:4px">定义"测什么"，每个用例在所有主机上执行。先在<a href="/test-cases">测试用例</a>页添加</div>
          </el-form-item>
        </template>

        <template v-else>
          <el-form-item label="子任务列表">
            <el-button @click="addAdvancedSubTask" size="small"><el-icon><Plus /></el-icon> 添加</el-button>
          </el-form-item>
          <el-table :data="advancedSubTasks" size="small" style="width:100%">
            <el-table-column label="场景" min-width="150">
              <template #default="{ row }">
                <el-select v-model="row.scenario_id" size="small">
                  <el-option v-for="sc in scenarioStore.scenarios" :key="sc.id" :label="sc.name" :value="sc.id" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="节点" width="140">
              <template #default="{ row }">
                <el-select v-model="row.node_id" size="small">
                  <el-option v-for="n in nodeStore.nodes" :key="n.id" :label="n.name" :value="n.id" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="设备" width="130">
              <template #default="{ row }"><el-input v-model="row.device" size="small" placeholder="/dev/sdb" /></template>
            </el-table-column>
            <el-table-column label="时长" width="80">
              <template #default="{ row }"><el-input-number v-model="row.runtime" size="small" :min="1" /></template>
            </el-table-column>
            <el-table-column label="执行组" width="80">
              <template #default="{ row }"><el-input-number v-model="row.exec_order" size="small" :min="0" /></template>
            </el-table-column>
            <el-table-column label="操作" width="60">
              <template #default="{ $index }"><el-button size="small" text type="danger" @click="removeAdvancedSubTask($index)">删除</el-button></template>
            </el-table-column>
          </el-table>
        </template>

        <el-divider />
        <el-form-item label="版本号"><el-input v-model="form.version" placeholder="可选" /></el-form-item>
        <el-form-item label="备注"><el-input v-model="form.notes" type="textarea" :rows="2" /></el-form-item>
        <el-form-item>
          <el-button type="primary" @click="handleSubmit" :loading="submitting" size="large">提交任务</el-button>
          <el-button @click="router.back()">取消</el-button>
        </el-form-item>
      </el-form>
    </el-card>
  </div>
</template>
