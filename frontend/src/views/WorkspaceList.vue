<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { getWorkspaces, createWorkspace, updateWorkspace, deleteWorkspace } from '@/api/workspace'

const workspaces = ref([])
const loading = ref(false)
const dialogVisible = ref(false)
const editMode = ref(false)
const form = ref({ id: null, name: '', description: '', color: '#409EFF' })

const COLORS = ['#409EFF', '#67C23A', '#E6A23C', '#F56C6C', '#909399', '#00D1B2', '#7B68EE', '#FF6B6B']

async function loadData() {
  loading.value = true
  try {
    const res = await getWorkspaces()
    workspaces.value = res.workspaces || []
  } catch (e) { ElMessage.error(e.message) }
  finally { loading.value = false }
}

function openAdd() {
  editMode.value = false
  form.value = { id: null, name: '', description: '', color: '#409EFF' }
  dialogVisible.value = true
}

function openEdit(ws) {
  editMode.value = true
  form.value = { id: ws.id, name: ws.name, description: ws.description || '', color: ws.color || '#409EFF' }
  dialogVisible.value = true
}

async function submitForm() {
  if (!form.value.name) { ElMessage.warning('请输入空间名称'); return }
  try {
    const res = editMode.value
      ? await updateWorkspace(form.value.id, form.value)
      : await createWorkspace(form.value)
    if (res.success) { ElMessage.success(editMode.value ? '更新成功' : '创建成功'); dialogVisible.value = false; await loadData() }
    else ElMessage.error(res.message || '操作失败')
  } catch (e) { ElMessage.error(e.message) }
}

async function handleDelete(ws) {
  try { await deleteWorkspace(ws.id); ElMessage.success('已删除'); await loadData() }
  catch (e) { ElMessage.error(e.message) }
}

onMounted(loadData)
</script>

<template>
  <div>
    <div class="flex-between mb-16">
      <el-button type="primary" @click="openAdd"><el-icon><Plus /></el-icon> 新建空间</el-button>
      <el-button @click="loadData" :loading="loading"><el-icon><Refresh /></el-icon> 刷新</el-button>
    </div>

    <el-row :gutter="16">
      <el-col :span="6" v-for="ws in workspaces" :key="ws.id">
        <el-card shadow="hover" style="margin-bottom:16px;cursor:pointer" @click="$router.push(`/workspaces/${ws.id}`)">
          <div style="display:flex;align-items:center;margin-bottom:8px">
            <span :style="{display:'inline-block',width:'12px',height:'12px',borderRadius:'50%',backgroundColor:ws.color||'#409EFF',marginRight:'8px'}"></span>
            <span style="font-weight:600;font-size:15px">{{ ws.name }}</span>
          </div>
          <div style="color:#999;font-size:13px;margin-bottom:8px">{{ ws.description || '暂无描述' }}</div>
          <div style="display:flex;justify-content:space-between;align-items:center">
            <el-tag size="small" type="info">{{ ws.task_count || 0 }} 个任务</el-tag>
            <div @click.stop>
              <el-button size="small" text type="primary" @click="openEdit(ws)">编辑</el-button>
              <el-popconfirm :title="`确定删除 ${ws.name}?`" @confirm="handleDelete(ws)">
                <template #reference><el-button size="small" text type="danger">删除</el-button></template>
              </el-popconfirm>
            </div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-empty v-if="!loading && !workspaces.length" description="暂无任务空间">
      <el-button type="primary" @click="openAdd">创建第一个空间</el-button>
    </el-empty>

    <el-dialog v-model="dialogVisible" :title="editMode ? '编辑空间' : '新建空间'" width="420px">
      <el-form :model="form" label-width="80px">
        <el-form-item label="名称" required><el-input v-model="form.name" /></el-form-item>
        <el-form-item label="描述"><el-input v-model="form.description" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="颜色">
          <div style="display:flex;gap:8px">
            <span v-for="c in COLORS" :key="c" @click="form.color = c"
              :style="{width:'24px',height:'24px',borderRadius:'50%',backgroundColor:c,cursor:'pointer',border:form.color===c?'2px solid #333':'2px solid transparent'}"></span>
          </div>
        </el-form-item>
      </el-form>
      <template #footer><el-button @click="dialogVisible = false">取消</el-button><el-button type="primary" @click="submitForm">确定</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.flex-between { display: flex; justify-content: space-between; align-items: center; }
.mb-16 { margin-bottom: 16px; }
</style>
