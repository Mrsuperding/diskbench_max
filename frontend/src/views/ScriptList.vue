<script setup>
import { ref, watch, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { getScripts, createScript, deleteScript, batchDeleteScripts, cloneScript } from '@/api/custom_script'
import { getWorkspaces } from '@/api/workspace'

const router = useRouter()
const scripts = ref([])
const total = ref(0)
const loading = ref(false)
const createVisible = ref(false)
const selectedIds = ref([])
const workspaces = ref([])
const form = ref({ name: '', description: '', content: '', params: [{ key: '', value: '' }], workspace_id: null })
const keyword = ref('')
let debounceTimer = null
watch(keyword, () => { clearTimeout(debounceTimer); debounceTimer = setTimeout(loadData, 300) })

async function loadData() {
  loading.value = true
  try {
    const res = await getScripts({ page: 1, per_page: 50, keyword: keyword.value || undefined })
    if (res.success !== false) {
      scripts.value = res.data?.scripts || res.scripts || []
      total.value = res.data?.total || res.total || 0
    }
  } catch { /* */ }
  finally { loading.value = false }
}

async function loadWorkspaces() {
  try {
    const res = await getWorkspaces()
    if (res.success !== false) workspaces.value = res.workspaces || res.data || []
  } catch { /* */ }
}

function goDetail(id) { router.push(`/custom-scripts/${id}`) }

function addParam() {
  form.value.params.push({ key: '', value: '' })
}

function removeParam(index) {
  form.value.params.splice(index, 1)
}

async function handleCreate() {
  if (!form.value.name) return ElMessage.warning('请输入脚本名称')
  if (!form.value.content) return ElMessage.warning('请输入脚本内容')
  const inputParams = form.value.params
    .filter(p => p.key.trim())
    .map(p => ({ name: p.key.trim(), type: 'string', default: p.value, description: '' }))
  const res = await createScript({
    name: form.value.name,
    description: form.value.description,
    content: form.value.content,
    input_params: inputParams,
    output_params: [],
    workspace_id: form.value.workspace_id,
  })
  if (res.success !== false) {
    ElMessage.success('创建成功')
    createVisible.value = false
    form.value = { name: '', description: '', content: '', params: [{ key: '', value: '' }], workspace_id: null }
    loadData()
  } else {
    ElMessage.error(res.error || '创建失败')
  }
}

async function handleDelete(id) {
  await ElMessageBox.confirm('确定删除该脚本？', '提示', { type: 'warning' })
  const res = await deleteScript(id)
  if (res.success !== false) { ElMessage.success('已删除'); loadData() }
  else ElMessage.error(res.error || '删除失败')
}

async function handleClone(id) {
  try {
    const res = await cloneScript(id)
    if (res.success !== false) { ElMessage.success('克隆成功'); loadData() }
    else ElMessage.error(res.error || '克隆失败')
  } catch (e) { ElMessage.error(e.message || '克隆失败') }
}

async function handleBatchDelete() {
  if (!selectedIds.value.length) return ElMessage.warning('请先选择脚本')
  await ElMessageBox.confirm(`确定删除选中的 ${selectedIds.value.length} 个脚本？`, '提示', { type: 'warning' })
  const res = await batchDeleteScripts(selectedIds.value)
  if (res.success !== false) {
    const d = res.data || res
    ElMessage.success(`已删除 ${d.deleted} 个${d.skipped ? '，跳过 ' + d.skipped + ' 个' : ''}`)
    selectedIds.value = []
    loadData()
  } else {
    ElMessage.error(res.error || '批量删除失败')
  }
}

function handleSelectionChange(rows) {
  selectedIds.value = rows.map(r => r.id)
}

onMounted(() => { loadData(); loadWorkspaces() })
</script>

<template>
  <div>
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:20px">
      <div style="display:flex;align-items:center;gap:12px">
        <span style="font-size:18px;font-weight:600">自定义脚本</span>
        <el-input v-model="keyword" placeholder="搜索脚本名称..." clearable style="width:220px" @keyup.enter="loadData" @clear="loadData">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
      </div>
      <div>
        <el-button type="primary" size="small" @click="createVisible = true">创建脚本</el-button>
        <el-button v-if="selectedIds.length" type="danger" size="small" @click="handleBatchDelete">批量删除 ({{ selectedIds.length }})</el-button>
      </div>
    </div>

    <el-card>
      <el-table :data="scripts" v-loading="loading" stripe style="width:100%" @selection-change="handleSelectionChange">
        <el-table-column type="selection" width="45" />
        <el-table-column prop="name" label="脚本名称" min-width="160">
          <template #default="{ row }">
            <el-link type="primary" @click="goDetail(row.id)">{{ row.name }}</el-link>
          </template>
        </el-table-column>
        <el-table-column prop="description" label="描述" min-width="120" show-overflow-tooltip />
        <el-table-column label="工作空间" width="120">
          <template #default="{ row }">
            <el-tag v-if="row.workspace_id" size="small" type="info">{{ workspaces.find(w => w.id === row.workspace_id)?.name || '#' + row.workspace_id }}</el-tag>
            <span v-else style="color:#c0c4cc;font-size:12px">未归属</span>
          </template>
        </el-table-column>
        <el-table-column prop="current_version" label="版本" width="80" align="center" />
        <el-table-column prop="execution_count" label="执行次数" width="90" align="center" />
        <el-table-column prop="updated_at" label="更新时间" width="160" />
        <el-table-column label="操作" width="200" align="center">
          <template #default="{ row }">
            <el-button size="small" type="primary" @click="goDetail(row.id)">详情</el-button>
            <el-button size="small" type="warning" @click="handleClone(row.id)">克隆</el-button>
            <el-button size="small" type="danger" text @click="handleDelete(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="createVisible" title="创建脚本" width="700px">
      <el-form label-width="100px">
        <el-form-item label="脚本名称" required>
          <el-input v-model="form.name" placeholder="中文/英文字母/数字/下划线/连字符" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="工作空间">
          <el-select v-model="form.workspace_id" placeholder="选择归属空间（可选）" clearable style="width:100%">
            <el-option v-for="ws in workspaces" :key="ws.id" :label="ws.name" :value="ws.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="脚本内容" required>
          <el-input v-model="form.content" type="textarea" :rows="12" placeholder="粘贴脚本内容，如：#!/bin/bash&#10;echo hello" style="font-family:monospace" />
        </el-form-item>
        <el-form-item label="输入参数">
          <div style="width:100%">
            <div v-for="(p, idx) in form.params" :key="idx" style="display:flex;gap:8px;align-items:center;margin-bottom:8px">
              <el-input v-model="p.key" placeholder="参数名 (Key)" style="flex:1" />
              <el-input v-model="p.value" placeholder="默认值 (Value)" style="flex:1" />
              <el-button v-if="form.params.length > 1" type="danger" text size="small" @click="removeParam(idx)">删除</el-button>
            </div>
            <el-button type="primary" text size="small" @click="addParam">+ 添加参数</el-button>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" @click="handleCreate">创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>
