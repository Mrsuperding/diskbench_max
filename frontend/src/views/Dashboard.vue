<script setup>
import { ref, onMounted } from 'vue'
import api from '@/api'

const stats = ref({ nodes: 0, scenarios: 0, tasks: 0, baselines: 0 })
const recentTasks = ref([])

onMounted(async () => {
  try {
    const res = await api.get('/api/dashboard/stats')
    if (res.success !== false) {
      stats.value = res.stats || res
      recentTasks.value = res.recent_tasks || []
    }
  } catch {
    // Fallback: 逐个请求
    try {
      const [nodes, scenarios, tasks, baselines] = await Promise.allSettled([
        api.get('/api/nodes'),
        api.get('/api/scenarios'),
        api.get('/api/tasks'),
        api.get('/api/baselines'),
      ])
      stats.value.nodes = Array.isArray(nodes.value) ? nodes.value.length : (nodes.value?.total || 0)
      stats.value.scenarios = Array.isArray(scenarios.value) ? scenarios.value.length : (scenarios.value?.total || 0)
      stats.value.tasks = tasks.value?.total || 0
      stats.value.baselines = Array.isArray(baselines.value) ? baselines.value.length : (baselines.value?.total || 0)
    } catch { /* ignore */ }
  }
})

function statusTagType(status) {
  const map = { completed: 'success', running: 'primary', pending: 'info', failed: 'danger', partial_failed: 'warning' }
  return map[status] || 'info'
}
</script>

<template>
  <div>
    <div class="stat-cards">
      <div class="stat-card">
        <div class="stat-value">{{ stats.nodes }}</div>
        <div class="stat-label">节点数</div>
      </div>
      <div class="stat-card">
        <div class="stat-value">{{ stats.scenarios }}</div>
        <div class="stat-label">场景数</div>
      </div>
      <div class="stat-card">
        <div class="stat-value">{{ stats.tasks }}</div>
        <div class="stat-label">任务数</div>
      </div>
      <div class="stat-card">
        <div class="stat-value">{{ stats.baselines }}</div>
        <div class="stat-label">基线数</div>
      </div>
    </div>

    <div class="card" v-if="recentTasks.length">
      <div class="card-header">
        <span class="card-title">最近任务</span>
        <router-link to="/tasks">
          <el-button size="small" text>查看全部</el-button>
        </router-link>
      </div>
      <el-table :data="recentTasks" stripe size="small">
        <el-table-column prop="id" label="ID" width="60" />
        <el-table-column prop="name" label="任务名称" min-width="150" />
        <el-table-column prop="scenario_name" label="场景" min-width="120" />
        <el-table-column prop="status" label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusTagType(row.status)" size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="total_iops" label="IOPS" width="100" align="right" />
        <el-table-column prop="created_at" label="创建时间" width="170" />
      </el-table>
    </div>
  </div>
</template>
