<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getExecutions, cancelExecution, startExecution } from '@/api/custom_script'

const router = useRouter()
const executions = ref([])
const total = ref(0)
const loading = ref(false)
const currentStatus = ref('')

async function loadData() {
  loading.value = true
  try {
    const params = { page: 1, per_page: 50 }
    if (currentStatus.value) params.status = currentStatus.value
    const res = await getExecutions(params)
    if (res.success !== false) {
      executions.value = res.data?.executions || res.executions || []
      total.value = res.data?.total || res.total || 0
    }
  } catch { /* */ }
  finally { loading.value = false }
}

function goDetail(id) { router.push(`/script-executions/${id}`) }

async function handleCancel(id) {
  const res = await cancelExecution(id)
  if (res.success !== false) { ElMessage.success('已取消'); loadData() }
  else ElMessage.error(res.error || '取消失败')
}

async function handleStart(id) {
  try {
    await ElMessageBox.confirm('确认开始执行？', '开始执行', { confirmButtonText: '开始', cancelButtonText: '取消', type: 'warning' })
  } catch { return }
  try {
    const res = await startExecution(id)
    if (res.success !== false) {
      const data = res.data || res
      if (data.need_confirm && data.conflicts?.length) {
        const conflictMsg = data.conflicts.map(c => `${c.node_name || '节点'}: ${c.task_info}`).join('\n')
        try {
          await ElMessageBox.confirm(conflictMsg + '\n是否继续？', '节点冲突', { confirmButtonText: '继续', cancelButtonText: '取消', type: 'warning' })
        } catch { return }
        const res2 = await startExecution(id, { force: true })
        if (res2.success !== false) { ElMessage.success('执行已开始'); loadData() }
        else ElMessage.error((res2.data || res2).error || res2.error || '开始失败')
      } else {
        ElMessage.success('执行已开始'); loadData()
      }
    } else {
      ElMessage.error(res.error || '开始失败')
    }
  } catch (e) {
    ElMessage.error('开始执行请求失败')
  }
}

function statusType(s) {
  const m = { completed: 'success', failed: 'danger', running: '', pending: 'info', timeout: 'warning', partial_failed: 'warning', cancelled: 'info', collect_failed: 'warning', force_stopped: 'danger' }
  return m[s] || 'info'
}

onMounted(loadData)
</script>

<template>
  <div>
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:20px">
      <span style="font-size:18px;font-weight:600">脚本执行列表</span>
      <el-select v-model="currentStatus" placeholder="状态筛选" clearable size="small" style="width:140px" @change="loadData">
        <el-option label="待执行" value="pending" />
        <el-option label="执行中" value="running" />
        <el-option label="已完成" value="completed" />
        <el-option label="失败" value="failed" />
        <el-option label="超时" value="timeout" />
        <el-option label="部分失败" value="partial_failed" />
        <el-option label="已取消" value="cancelled" />
        <el-option label="强制停止" value="force_stopped" />
      </el-select>
    </div>

    <el-card>
      <el-table :data="executions" v-loading="loading" stripe style="width:100%">
        <el-table-column prop="name" label="执行名称" min-width="160">
          <template #default="{ row }">
            <el-link type="primary" @click="goDetail(row.id)">{{ row.name }}</el-link>
          </template>
        </el-table-column>
        <el-table-column prop="script_version" label="版本" width="70" align="center" />
        <el-table-column label="状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="timeout" label="超时(s)" width="80" align="center" />
        <el-table-column prop="started_at" label="开始时间" width="160" />
        <el-table-column prop="finished_at" label="结束时间" width="160" />
        <el-table-column label="操作" width="200" align="center">
          <template #default="{ row }">
            <el-button size="small" @click="goDetail(row.id)">详情</el-button>
            <el-button v-if="row.status === 'pending'" size="small" type="success" text @click="handleStart(row.id)">开始</el-button>
            <el-button v-if="row.status === 'running' || row.status === 'pending'" size="small" type="danger" text @click="handleCancel(row.id)">取消</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>
