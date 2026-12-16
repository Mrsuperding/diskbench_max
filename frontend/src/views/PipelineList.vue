<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getPipelines, createPipeline, deletePipeline, batchDeletePipelines, runPipeline, cancelPipeline, getPipelineStats, clonePipeline } from '@/api/pipeline'

const router = useRouter()
const pipelines = ref([])
const stats = ref({})
const loading = ref(false)
const createVisible = ref(false)
const selectedIds = ref([])
const form = ref({ name: '', description: '', tags: '' })
const cloneVisible = ref(false)
const cloneForm = ref({ id: null, name: '', description: '', tags: '' })

async function loadData() {
  loading.value = true
  try {
    const res = await getPipelines()
    if (res.success !== false) pipelines.value = res.pipelines || []
  } catch { /* */ }
  finally { loading.value = false }
  try {
    const s = await getPipelineStats()
    if (s.success !== false) stats.value = s.stats || {}
  } catch { /* */ }
}

function goDetail(id) { router.push(`/pipelines/${id}`) }

async function handleCreate() {
  if (!form.value.name) return ElMessage.warning('请输入名称')
  const res = await createPipeline(form.value)
  if (res.success !== false) {
    ElMessage.success('创建成功')
    createVisible.value = false
    form.value = { name: '', description: '', tags: '' }
    loadData()
  }
}

async function handleDelete(id) {
  await ElMessageBox.confirm('确定删除该流水线？', '提示', { type: 'warning' })
  const res = await deletePipeline(id)
  if (res.success !== false) { ElMessage.success('已删除'); loadData() }
  else ElMessage.error(res.message || '删除失败')
}

function openClone(id, name) {
  cloneForm.value = { id, name: name + '_clone', description: '', tags: '' }
  cloneVisible.value = true
}

async function handleClone() {
  if (!cloneForm.value.name) return ElMessage.warning('请输入名称')
  const res = await clonePipeline(cloneForm.value.id, { name: cloneForm.value.name, description: cloneForm.value.description, tags: cloneForm.value.tags })
  if (res.success !== false) {
    ElMessage.success('克隆成功')
    cloneVisible.value = false
    loadData()
  } else {
    ElMessage.error(res.message || '克隆失败')
  }
}

async function handleBatchDelete() {
  if (!selectedIds.value.length) return ElMessage.warning('请先选择流水线')
  await ElMessageBox.confirm(`确定删除选中的 ${selectedIds.value.length} 个流水线？`, '提示', { type: 'warning' })
  const res = await batchDeletePipelines(selectedIds.value)
  if (res.success !== false) {
    const d = res.data || res
    ElMessage.success(`已删除 ${d.deleted} 个${d.skipped ? '，跳过 ' + d.skipped + ' 个（运行中）' : ''}`)
    selectedIds.value = []
    loadData()
  } else {
    ElMessage.error(res.message || '批量删除失败')
  }
}

function handleSelectionChange(rows) {
  selectedIds.value = rows.map(r => r.id)
}

async function handleRun(id) {
  const res = await runPipeline(id)
  if (res.success !== false) ElMessage.success(`已触发运行 #${res.run_id}`)
  else ElMessage.error(res.message || '运行失败')
  loadData()
}

async function handleCancel(id) {
  const res = await cancelPipeline(id)
  if (res.success !== false) ElMessage.success('已终止')
  else ElMessage.error(res.message || '终止失败')
  loadData()
}

function statusType(s) {
  const m = { success: 'success', failed: 'danger', running: '', pending: 'info', partial: 'warning', cancelled: 'info', paused: 'warning' }
  return m[s] || 'info'
}

onMounted(loadData)
</script>

<template>
  <div>
    <div style="display:flex;gap:16px;margin-bottom:20px">
      <el-card shadow="hover" style="flex:1;text-align:center">
        <div style="font-size:28px;font-weight:700;color:#409eff">{{ stats.total_pipelines || 0 }}</div>
        <div style="color:#909399;font-size:13px;margin-top:4px">流水线总数</div>
      </el-card>
      <el-card shadow="hover" style="flex:1;text-align:center">
        <div style="font-size:28px;font-weight:700;color:#67c23a">{{ stats.today_runs || 0 }}</div>
        <div style="color:#909399;font-size:13px;margin-top:4px">今日运行</div>
      </el-card>
      <el-card shadow="hover" style="flex:1;text-align:center">
        <div style="font-size:28px;font-weight:700;color:#e6a23c">{{ stats.success_rate || 0 }}%</div>
        <div style="color:#909399;font-size:13px;margin-top:4px">成功率</div>
      </el-card>
      <el-card shadow="hover" style="flex:1;text-align:center">
        <div style="font-size:28px;font-weight:700;color:#409eff">{{ stats.running_count || 0 }}</div>
        <div style="color:#909399;font-size:13px;margin-top:4px">运行中</div>
      </el-card>
    </div>

    <el-card>
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">
        <span style="font-size:16px;font-weight:600">流水线列表</span>
        <el-button type="primary" size="small" @click="createVisible = true">新建流水线</el-button>
        <el-button v-if="selectedIds.length" type="danger" size="small" @click="handleBatchDelete">批量删除 ({{ selectedIds.length }})</el-button>
      </div>
      <el-table :data="pipelines" v-loading="loading" stripe style="width:100%" @selection-change="handleSelectionChange">
        <el-table-column type="selection" width="45" />
        <el-table-column prop="name" label="名称" min-width="160">
          <template #default="{ row }">
            <el-link type="primary" @click="goDetail(row.id)">{{ row.name }}</el-link>
          </template>
        </el-table-column>
        <el-table-column prop="description" label="描述" min-width="120" show-overflow-tooltip />
        <el-table-column prop="node_count" label="节点数" width="80" align="center" />
        <el-table-column label="最近状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.last_run_status" :type="statusType(row.last_run_status)" size="small">{{ row.last_run_status }}</el-tag>
            <span v-else style="color:#c0c4cc">未运行</span>
          </template>
        </el-table-column>
        <el-table-column prop="last_run_at" label="最近运行" width="160" />
        <el-table-column prop="created_by" label="创建人" width="100" />
        <el-table-column label="操作" width="280" align="center">
          <template #default="{ row }">
            <el-button size="small" type="success" @click="handleRun(row.id)" :disabled="row.last_run_status === 'running'">运行</el-button>
            <el-button v-if="row.last_run_status === 'running'" size="small" type="warning" @click="handleCancel(row.id)">终止</el-button>
            <el-button size="small" @click="goDetail(row.id)">详情</el-button>
            <el-button size="small" type="info" text @click="openClone(row.id, row.name)">克隆</el-button>
            <el-button size="small" type="danger" text @click="handleDelete(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="createVisible" title="新建流水线" width="480px">
      <el-form :model="form" label-width="80px">
        <el-form-item label="名称"><el-input v-model="form.name" placeholder="如：RDMA回归测试" /></el-form-item>
        <el-form-item label="描述"><el-input v-model="form.description" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="标签"><el-input v-model="form.tags" placeholder="逗号分隔，如：RDMA,回归" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" @click="handleCreate">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="cloneVisible" title="克隆流水线" width="480px">
      <el-form :model="cloneForm" label-width="80px">
        <el-form-item label="名称"><el-input v-model="cloneForm.name" placeholder="克隆后的流水线名称" /></el-form-item>
        <el-form-item label="描述"><el-input v-model="cloneForm.description" type="textarea" :rows="2" placeholder="留空则继承原流水线描述" /></el-form-item>
        <el-form-item label="标签"><el-input v-model="cloneForm.tags" placeholder="留空则继承原流水线标签" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="cloneVisible = false">取消</el-button>
        <el-button type="primary" @click="handleClone">克隆</el-button>
      </template>
    </el-dialog>
  </div>
</template>
