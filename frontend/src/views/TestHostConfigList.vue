<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '@/api'

const hostConfigs = ref([])
const nodes = ref([])
const loading = ref(false)
const dialogVisible = ref(false)
const editMode = ref(false)
const form = ref(getEmptyForm())

function getEmptyForm() {
  return { id: null, name: '', description: '', node_id: null, devices: '', is_pressure: false }
}

async function loadData() {
  loading.value = true
  try {
    const [hcRes, nodeRes] = await Promise.all([
      api.get('/api/test_host_configs'),
      api.get('/api/nodes')
    ])
    hostConfigs.value = hcRes.configs || hcRes.data || []
    const raw = nodeRes.nodes || nodeRes.data || []
    nodes.value = Array.isArray(raw) ? raw : []
  } finally { loading.value = false }
}

function openAddDialog() {
  editMode.value = false
  form.value = getEmptyForm()
  dialogVisible.value = true
}

function openEditDialog(row) {
  editMode.value = true
  form.value = {
    id: row.id, name: row.name, description: row.description || '',
    node_id: row.node_id, devices: row.devices || '',
    is_pressure: !!row.is_pressure
  }
  dialogVisible.value = true
}

async function submitForm() {
  if (!form.value.name || !form.value.node_id) {
    ElMessage.warning('请填写配置名称并选择节点')
    return
  }
  try {
    const url = editMode.value ? `/api/test_host_configs/${form.value.id}` : '/api/test_host_configs'
    const method = editMode.value ? 'put' : 'post'
    const res = await api[method](url, { ...form.value, is_pressure: form.value.is_pressure ? 1 : 0 })
    if (res.success !== false) {
      ElMessage.success(editMode.value ? '更新成功' : '添加成功')
      dialogVisible.value = false
      await loadData()
    } else {
      ElMessage.error(res.message || '操作失败')
    }
  } catch (e) { ElMessage.error(e.message) }
}

async function handleDelete(row) {
  await ElMessageBox.confirm(`确定删除 "${row.name}"？`, '确认', { type: 'warning' })
  try {
    await api.delete(`/api/test_host_configs/${row.id}`)
    ElMessage.success('删除成功')
    await loadData()
  } catch (e) { ElMessage.error(e.message) }
}

const nodeMap = ref({})
function getNodeName(nodeId) { return nodeMap.value[nodeId] || nodeId }

onMounted(async () => { await loadData(); nodeMap.value = Object.fromEntries(nodes.value.map(n => [n.id, n.name || n.host])) })
</script>

<template>
  <div>
    <div class="flex-between mb-16">
      <el-button type="primary" @click="openAddDialog"><el-icon><Plus /></el-icon> 添加主机配置</el-button>
      <el-button @click="loadData" :loading="loading"><el-icon><Refresh /></el-icon> 刷新</el-button>
    </div>

    <el-table :data="hostConfigs" stripe v-loading="loading" size="small" style="width:100%">
      <el-table-column prop="id" label="ID" width="50" />
      <el-table-column prop="name" label="名称" min-width="120" show-overflow-tooltip />
      <el-table-column label="节点" width="130">
        <template #default="{ row }">{{ row.node_name || row.host || getNodeName(row.node_id) }}</template>
      </el-table-column>
      <el-table-column prop="devices" label="设备" min-width="120" show-overflow-tooltip />
      <el-table-column label="加压机" width="70">
        <template #default="{ row }"><el-tag size="small" :type="row.is_pressure ? 'warning' : 'info'">{{ row.is_pressure ? '是' : '否' }}</el-tag></template>
      </el-table-column>
      <el-table-column label="操作" width="140" fixed="right">
        <template #default="{ row }">
          <el-button size="small" text type="primary" @click="openEditDialog(row)">编辑</el-button>
          <el-popconfirm :title="`确定删除 ${row.name}?`" @confirm="handleDelete(row)">
            <template #reference><el-button size="small" text type="danger">删除</el-button></template>
          </el-popconfirm>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" :title="editMode ? '编辑主机配置' : '添加主机配置'" width="500px">
      <el-form :model="form" label-width="100px" size="default">
        <el-form-item label="名称" required><el-input v-model="form.name" /></el-form-item>
        <el-form-item label="节点" required>
          <el-select v-model="form.node_id" style="width:100%">
            <el-option v-for="n in nodes" :key="n.id" :label="n.name || n.host" :value="n.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="设备" required><el-input v-model="form.devices" placeholder="/dev/sdb,/dev/sdc" /></el-form-item>
        <el-form-item label="加压机"><el-switch v-model="form.is_pressure" /></el-form-item>
        <el-form-item label="描述"><el-input v-model="form.description" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="dialogVisible = false">取消</el-button><el-button type="primary" @click="submitForm">确定</el-button></template>
    </el-dialog>
  </div>
</template>
