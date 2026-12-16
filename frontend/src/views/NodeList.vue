<script setup>
import { ref, onMounted, computed, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { useNodeStore } from '@/stores/node'
import { getJumpHosts } from '@/api/jump_host'
import { getDeviceStatus } from '@/api/task'
import api from '@/api'

const store = useNodeStore()
const jumpHosts = ref([])
const deviceOccupancy = ref({})
const dialogVisible = ref(false)
const editMode = ref(false)
const form = ref(getEmptyForm())
const loading = ref(false)
const selectedIds = ref([])
const batchTestLoading = ref(false)
const batchTestResults = ref([])
const batchTestVisible = ref(false)
const keyword = ref('')
let debounceTimer = null
watch(keyword, () => { clearTimeout(debounceTimer); debounceTimer = setTimeout(loadData, 300) })

function getEmptyForm() {
  return {
    id: null, name: '', host: '', port: 22, auth_type: 'password',
    username: '', password: '', key_file_path: '', key_passphrase: '',
    need_ssh2nano: false, root_method: 'none', root_password: '', jump_host_id: null,
  }
}

const jumpHostMap = computed(() => {
  const m = {}
  for (const jh of jumpHosts.value) m[jh.id] = jh.name || jh.host
  return m
})

async function loadData() {
  loading.value = true
  try {
    await Promise.all([store.fetchNodes({ keyword: keyword.value || undefined }), loadJumpHosts(), loadDeviceOccupancy()])
  } finally {
    loading.value = false
  }
}

async function loadJumpHosts() {
  try {
    const res = await getJumpHosts()
    jumpHosts.value = res.jump_hosts || res.data || (Array.isArray(res) ? res : [])
  } catch { /* ignore */ }
}

async function loadDeviceOccupancy() {
  try {
    const data = await getDeviceStatus()
    const m = {}
    for (const item of (Array.isArray(data) ? data : [])) {
      const key = `${item.node_id}-${item.device}`
      m[key] = item
    }
    deviceOccupancy.value = m
  } catch { /* ignore */ }
}

function getOccupiedDevices(nodeId) {
  const result = []
  for (const [key, info] of Object.entries(deviceOccupancy.value)) {
    if (key.startsWith(`${nodeId}-`)) result.push(info)
  }
  return result
}

function sshStatusType(status) {
  const m = { online: 'success', offline: 'danger', unknown: 'info' }
  return m[status] || 'info'
}

function openAddDialog() {
  editMode.value = false
  form.value = getEmptyForm()
  dialogVisible.value = true
}

function openEditDialog(node) {
  editMode.value = true
  form.value = {
    id: node.id, name: node.name, host: node.host, port: node.port,
    auth_type: node.auth_type, username: node.username, password: node.password || '',
    key_file_path: node.key_file_path || '', key_passphrase: node.key_passphrase || '',
    need_ssh2nano: !!node.need_ssh2nano, root_method: node.root_method || 'none',
    root_password: node.root_password || '', jump_host_id: node.jump_host_id,
  }
  dialogVisible.value = true
}

async function submitForm() {
  if (!form.value.name || !form.value.host || !form.value.username) {
    ElMessage.warning('请填写节点名称、主机地址和用户名')
    return
  }
  try {
    if (editMode.value) form.value.node_id = form.value.id
    const url = editMode.value ? '/api/nodes/edit' : '/api/nodes/add'
    const res = await api.post(url, form.value)
    if (res.success !== false) {
      ElMessage.success(editMode.value ? '节点更新成功' : '节点添加成功')
      dialogVisible.value = false
      await loadData()
    } else {
      ElMessage.error(res.message || '操作失败')
    }
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function handleDelete(node) {
  try {
    const res = await store.deleteNode(node.id)
    if (res.success !== false) { ElMessage.success('删除成功'); await loadData() }
    else ElMessage.error(res.message || '删除失败')
  } catch (e) { ElMessage.error(e.message) }
}

async function handleTest(node) {
  try {
    const res = await store.testNode(node.id)
    if (res.success) ElMessage.success(`节点 ${node.name} 连接成功`)
    else ElMessage.error(`节点 ${node.name} 连接失败: ${res.message || res.error || ''}`)
  } catch (e) { ElMessage.error(e.message) }
  await loadData()
}

async function batchTest() {
  batchTestLoading.value = true
  batchTestResults.value = []
  batchTestVisible.value = true
  for (const node of store.nodes) {
    try {
      const res = await store.testNode(node.id)
      batchTestResults.value.push({ name: node.name, host: node.host, success: res.success === true, message: res.message || res.error || '' })
    } catch (e) {
      batchTestResults.value.push({ name: node.name, host: node.host, success: false, message: e.message })
    }
  }
  batchTestLoading.value = false
  await loadData()
}

async function handleBatchDelete() {
  if (!selectedIds.value.length) return
  await ElMessageBox.confirm(`确定删除 ${selectedIds.value.length} 个节点？`, '确认', { type: 'warning' })
  try {
    await store.batchDeleteNodes(selectedIds.value)
    ElMessage.success('批量删除成功')
    selectedIds.value = []
    await loadData()
  } catch (e) { ElMessage.error(e.message) }
}

function handleSelectionChange(rows) { selectedIds.value = rows.map(r => r.id) }

onMounted(loadData)
</script>

<template>
  <div>
    <div class="flex-between mb-16">
      <div style="display:flex;align-items:center;gap:8px">
        <el-button type="primary" @click="openAddDialog"><el-icon><Plus /></el-icon> 添加节点</el-button>
        <el-button @click="batchTest" :loading="batchTestLoading">全部测试</el-button>
        <el-button type="danger" plain :disabled="!selectedIds.length" @click="handleBatchDelete">删除选中 ({{ selectedIds.length }})</el-button>
        <el-input v-model="keyword" placeholder="搜索节点名称或IP..." clearable style="width:220px" @keyup.enter="loadData" @clear="loadData">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
      </div>
      <el-button @click="loadData" :loading="loading"><el-icon><Refresh /></el-icon> 刷新</el-button>
    </div>

    <el-table :data="store.nodes" stripe v-loading="loading" @selection-change="handleSelectionChange" size="small" style="width:100%">
      <el-table-column type="selection" width="40" />
      <el-table-column prop="id" label="ID" width="50" />
      <el-table-column prop="name" label="名称" min-width="120" show-overflow-tooltip />
      <el-table-column prop="host" label="主机" min-width="130" show-overflow-tooltip />
      <el-table-column prop="port" label="端口" width="60" />
      <el-table-column prop="username" label="用户" width="90" show-overflow-tooltip />
      <el-table-column label="认证" width="100">
        <template #default="{ row }">
          <el-tag size="small" :type="row.auth_type === 'key' ? 'info' : ''">{{ row.auth_type === 'key' ? '密钥' : '密码' }}</el-tag>
          <el-tag v-if="row.need_ssh2nano" size="small" type="warning" style="margin-left:2px">Nano</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="跳板机" width="100">
        <template #default="{ row }">{{ row.jump_host_id ? jumpHostMap[row.jump_host_id] || row.jump_host_id : '-' }}</template>
      </el-table-column>
      <el-table-column label="状态" width="80">
        <template #default="{ row }"><el-tag size="small" :type="sshStatusType(row.ssh_status)">{{ row.ssh_status || 'unknown' }}</el-tag></template>
      </el-table-column>
      <el-table-column label="操作" width="160" fixed="right">
        <template #default="{ row }">
          <el-button size="small" text type="primary" @click="handleTest(row)">测试</el-button>
          <el-button size="small" text type="primary" @click="openEditDialog(row)">编辑</el-button>
          <el-popconfirm :title="`确定删除 ${row.name}?`" @confirm="handleDelete(row)">
            <template #reference><el-button size="small" text type="danger">删除</el-button></template>
          </el-popconfirm>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" :title="editMode ? '编辑节点' : '添加节点'" width="560px">
      <el-form :model="form" label-width="100px" size="default">
        <el-form-item label="名称" required><el-input v-model="form.name" /></el-form-item>
        <el-form-item label="主机" required><el-input v-model="form.host" /></el-form-item>
        <el-form-item label="端口"><el-input-number v-model="form.port" :min="1" :max="65535" /></el-form-item>
        <el-form-item label="用户名" required><el-input v-model="form.username" /></el-form-item>
        <el-form-item label="密码"><el-input v-model="form.password" type="password" show-password /></el-form-item>
        <el-form-item label="认证方式">
          <el-radio-group v-model="form.auth_type"><el-radio value="password">密码</el-radio><el-radio value="key">密钥</el-radio></el-radio-group>
        </el-form-item>
        <el-form-item label="跳板机">
          <el-select v-model="form.jump_host_id" clearable placeholder="无" style="width:100%">
            <el-option v-for="jh in jumpHosts" :key="jh.id" :label="jh.name || jh.host" :value="jh.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="SSH2Nano"><el-switch v-model="form.need_ssh2nano" /></el-form-item>
        <el-form-item label="切Root方式">
          <el-select v-model="form.root_method" style="width:100%">
            <el-option label="不需要" value="none" /><el-option label="su" value="su" /><el-option label="sudo" value="sudo" />
          </el-select>
        </el-form-item>
        <el-form-item label="Root密码" v-if="form.root_method !== 'none'"><el-input v-model="form.root_password" type="password" show-password /></el-form-item>
      </el-form>
      <template #footer><el-button @click="dialogVisible = false">取消</el-button><el-button type="primary" @click="submitForm">确定</el-button></template>
    </el-dialog>

    <el-dialog v-model="batchTestVisible" title="批量测试结果" width="500px">
      <div v-if="batchTestLoading" style="text-align:center;padding:20px"><el-icon class="is-loading" :size="24"><Loading /></el-icon> 正在测试...</div>
      <div v-else><p>成功: {{ batchTestResults.filter(r => r.success).length }} / 失败: {{ batchTestResults.filter(r => !r.success).length }}</p></div>
      <el-table :data="batchTestResults" size="small" max-height="300">
        <el-table-column prop="name" label="节点" /><el-table-column prop="host" label="主机" />
        <el-table-column label="结果" width="80"><template #default="{ row }"><el-tag :type="row.success ? 'success' : 'danger'" size="small">{{ row.success ? '成功' : '失败' }}</el-tag></template></el-table-column>
        <el-table-column prop="message" label="详情" show-overflow-tooltip />
      </el-table>
    </el-dialog>
  </div>
</template>
