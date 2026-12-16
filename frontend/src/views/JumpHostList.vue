<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { getJumpHosts, createJumpHost, updateJumpHost, deleteJumpHost, testJumpHost } from '@/api/jump_host'

const jumpHosts = ref([])
const loading = ref(false)
const dialogVisible = ref(false)
const editMode = ref(false)
const form = ref(getEmptyForm())

function getEmptyForm() {
  return { id: null, name: '', host: '', port: 22, auth_type: 'password', username: '', password: '', description: '', max_concurrent_sessions: 20 }
}

async function loadData() {
  loading.value = true
  try {
    const res = await getJumpHosts()
    jumpHosts.value = res.jump_hosts || res.data || (Array.isArray(res) ? res : [])
  } finally { loading.value = false }
}

function openAddDialog() { editMode.value = false; form.value = getEmptyForm(); dialogVisible.value = true }

function openEditDialog(jh) {
  editMode.value = true
  form.value = { id: jh.id, name: jh.name, host: jh.host, port: jh.port, auth_type: jh.auth_type, username: jh.username, password: jh.password || '', description: jh.description || '', max_concurrent_sessions: jh.max_concurrent_sessions || 20 }
  dialogVisible.value = true
}

async function submitForm() {
  if (!form.value.name || !form.value.host || !form.value.username) { ElMessage.warning('请填写必要字段'); return }
  try {
    const payload = {
      name: form.value.name, host: form.value.host, port: form.value.port,
      auth_type: form.value.auth_type, username: form.value.username,
      password: form.value.password, description: form.value.description,
      max_concurrent_sessions: form.value.max_concurrent_sessions || 20,
      is_active: 1
    }
    const res = editMode.value ? await updateJumpHost(form.value.id, payload) : await createJumpHost(payload)
    if (res.success !== false) { ElMessage.success(editMode.value ? '更新成功' : '添加成功'); dialogVisible.value = false; await loadData() }
    else ElMessage.error(res.message || '操作失败')
  } catch (e) { ElMessage.error(e.message) }
}

async function handleDelete(jh) {
  try { await deleteJumpHost(jh.id); ElMessage.success('删除成功'); await loadData() }
  catch (e) { ElMessage.error(e.message) }
}

async function handleTest(jh) {
  try {
    const res = await testJumpHost(jh.id)
    if (res.success) ElMessage.success(`${jh.name} 连接成功`)
    else ElMessage.error(`${jh.name} 连接失败: ${res.message || res.error || ''}`)
  } catch (e) { ElMessage.error(e.message) }
}

onMounted(loadData)
</script>

<template>
  <div>
    <div class="flex-between mb-16">
      <el-button type="primary" @click="openAddDialog"><el-icon><Plus /></el-icon> 添加跳板机</el-button>
      <el-button @click="loadData" :loading="loading"><el-icon><Refresh /></el-icon> 刷新</el-button>
    </div>

    <el-table :data="jumpHosts" stripe v-loading="loading" size="small" style="width:100%">
      <el-table-column prop="id" label="ID" width="50" />
      <el-table-column prop="name" label="名称" min-width="120" show-overflow-tooltip />
      <el-table-column prop="host" label="主机" min-width="130" show-overflow-tooltip />
      <el-table-column prop="port" label="端口" width="60" />
      <el-table-column prop="username" label="用户" width="90" />
      <el-table-column label="认证" width="70">
        <template #default="{ row }"><el-tag size="small" :type="row.auth_type === 'key' ? 'info' : ''">{{ row.auth_type === 'key' ? '密钥' : '密码' }}</el-tag></template>
      </el-table-column>
      <el-table-column prop="description" label="描述" min-width="120" show-overflow-tooltip />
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

    <el-dialog v-model="dialogVisible" :title="editMode ? '编辑跳板机' : '添加跳板机'" width="500px">
      <el-form :model="form" label-width="80px" size="default">
        <el-form-item label="名称" required><el-input v-model="form.name" /></el-form-item>
        <el-form-item label="主机" required><el-input v-model="form.host" /></el-form-item>
        <el-form-item label="端口"><el-input-number v-model="form.port" :min="1" :max="65535" /></el-form-item>
        <el-form-item label="用户名" required><el-input v-model="form.username" /></el-form-item>
        <el-form-item label="密码"><el-input v-model="form.password" type="password" show-password /></el-form-item>
        <el-form-item label="描述"><el-input v-model="form.description" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="最大并发"><el-input-number v-model="form.max_concurrent_sessions" :min="1" :max="999" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="dialogVisible = false">取消</el-button><el-button type="primary" @click="submitForm">确定</el-button></template>
    </el-dialog>
  </div>
</template>
