<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { getBaselines, deleteBaseline, batchDeleteBaselines, setActiveBaseline } from '@/api/baseline'
import { useRouter } from 'vue-router'

const router = useRouter()
const baselines = ref([])
const loading = ref(false)
const selectedIds = ref([])

async function loadData() {
  loading.value = true
  try {
    const res = await getBaselines()
    baselines.value = res.baselines || res.data || (Array.isArray(res) ? res : [])
  } finally { loading.value = false }
}

async function handleDelete(bl) {
  try { await deleteBaseline(bl.id); ElMessage.success('删除成功'); await loadData() }
  catch (e) { ElMessage.error(e.message) }
}

async function handleSetActive(bl) {
  try { await setActiveBaseline(bl.id); ElMessage.success('已设为活跃基线'); await loadData() }
  catch (e) { ElMessage.error(e.message) }
}

async function handleBatchDelete() {
  if (!selectedIds.value.length) return
  await ElMessageBox.confirm(`确定删除 ${selectedIds.value.length} 条基线？`, '确认', { type: 'warning' })
  try { await batchDeleteBaselines(selectedIds.value); ElMessage.success('删除成功'); selectedIds.value = []; await loadData() }
  catch (e) { ElMessage.error(e.message) }
}

function goCompare(taskId, baselineId) {
  router.push(`/tasks/${taskId}/compare/${baselineId}`)
}

function handleSelectionChange(rows) { selectedIds.value = rows.map(r => r.id) }

onMounted(loadData)
</script>

<template>
  <div>
    <div class="flex-between mb-16">
      <el-button type="danger" plain :disabled="!selectedIds.length" @click="handleBatchDelete">删除选中 ({{ selectedIds.length }})</el-button>
      <el-button @click="loadData" :loading="loading"><el-icon><Refresh /></el-icon> 刷新</el-button>
    </div>

    <el-table :data="baselines" stripe v-loading="loading" @selection-change="handleSelectionChange" size="small" style="width:100%">
      <el-table-column type="selection" width="40" />
      <el-table-column prop="id" label="ID" width="50" />
      <el-table-column prop="scenario_name" label="场景" min-width="140" show-overflow-tooltip />
      <el-table-column prop="task_name" label="来源任务" min-width="140" show-overflow-tooltip />
      <el-table-column label="活跃" width="70">
        <template #default="{ row }"><el-tag :type="row.is_active ? 'success' : 'info'" size="small">{{ row.is_active ? '活跃' : '-' }}</el-tag></template>
      </el-table-column>
      <el-table-column prop="created_at" label="创建时间" width="170" />
      <el-table-column label="操作" width="160" fixed="right">
        <template #default="{ row }">
          <el-button v-if="!row.is_active" size="small" text type="primary" @click="handleSetActive(row)">设为活跃</el-button>
          <el-button size="small" text type="primary" @click="goCompare(row.task_id, row.id)">对比</el-button>
          <el-popconfirm title="确定删除?" @confirm="handleDelete(row)">
            <template #reference><el-button size="small" text type="danger">删除</el-button></template>
          </el-popconfirm>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>
