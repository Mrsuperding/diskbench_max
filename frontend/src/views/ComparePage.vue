<script setup>
import { ref, onMounted, computed } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import api from '@/api'

const route = useRoute()
const taskId = parseInt(route.params.id)
const baselineId = parseInt(route.params.baselineId)
const loading = ref(true)
const data = ref({})

const metricLabels = {
  iops: 'IOPS',
  bw: 'BW(MiB/s)',
  lat_avg: 'Avg Lat(us)',
  lat_99: 'P99(us)',
  lat_999: 'P999(us)',
  lat_9999: 'P9999(us)',
  lat_max: 'Max Lat(us)',
}

async function loadData() {
  loading.value = true
  try {
    const res = await api.get(`/api/tasks/${taskId}/compare/${baselineId}`)
    if (res.success !== false) {
      data.value = res
    } else {
      ElMessage.error(res.message || '加载对比数据失败')
    }
  } catch (e) {
    ElMessage.error('加载对比数据失败: ' + e.message)
  } finally { loading.value = false }
}

function changeClass(status) {
  if (status === 'FAIL') return 'color:#f56c6c;font-weight:600'
  if (status === 'WARN') return 'color:#e6a23c;font-weight:600'
  return 'color:#67c23a'
}

function pctClass(pct) {
  if (pct === null || pct === undefined) return ''
  if (pct <= -5) return 'color:#67c23a'
  if (pct >= 10) return 'color:#f56c6c'
  return 'color:#e6a23c'
}

function overallType(overall) {
  if (overall === 'FAIL') return 'danger'
  if (overall === 'WARN') return 'warning'
  return 'success'
}

const compareResults = computed(() => data.value.compare_results || [])
const compareResult = computed(() => data.value.compare_result || null)

onMounted(loadData)
</script>

<template>
  <div v-loading="loading">
    <el-card class="mb-16">
      <template #header>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <span>性能对比: 任务 #{{ taskId }} vs 基线 #{{ baselineId }}</span>
          <el-tag v-if="data.overall" :type="overallType(data.overall)" size="large">{{ data.overall }}</el-tag>
        </div>
      </template>

      <div v-if="data.task" style="margin-bottom:16px;color:#666">
        当前任务: <strong>{{ data.task.name }}</strong>
        &nbsp;&nbsp;|&nbsp;&nbsp;
        基线任务: <strong>{{ data.baseline_task?.name }}</strong>
      </div>

      <!-- 子任务级对比（多场景） -->
      <template v-if="compareResults.length">
        <div v-if="data.pass_count !== undefined" style="margin-bottom:16px">
          <el-tag type="success" style="margin-right:8px">PASS: {{ data.pass_count }}</el-tag>
          <el-tag type="warning" style="margin-right:8px">WARN: {{ data.warn_count }}</el-tag>
          <el-tag type="danger">FAIL: {{ data.fail_count }}</el-tag>
        </div>

        <el-table :data="compareResults" stripe size="small" style="width:100%" border>
          <el-table-column prop="scenario" label="场景" min-width="120" show-overflow-tooltip />
          <el-table-column prop="device" label="设备" width="120" />
          <el-table-column prop="node_name" label="节点" width="100" />
          <el-table-column v-for="(label, key) in metricLabels" :key="key" :label="label" width="150">
            <template #default="{ row }">
              <template v-if="row.metrics && row.metrics[key]">
                <div style="font-size:12px">
                  <span style="color:#999">基: {{ row.metrics[key].baseline }}</span>
                  <span style="margin:0 4px">→</span>
                  <span>今: {{ row.metrics[key].current }}</span>
                  <span :style="pctClass(row.metrics[key].change_pct)" style="margin-left:6px">
                    {{ row.metrics[key].change_pct > 0 ? '+' : '' }}{{ row.metrics[key].change_pct }}%
                  </span>
                </div>
              </template>
              <span v-else style="color:#ccc">-</span>
            </template>
          </el-table-column>
        </el-table>
      </template>

      <!-- 任务级对比（单场景汇总） -->
      <template v-else-if="compareResult && compareResult.details">
        <el-descriptions :column="1" border size="small">
          <el-descriptions-item v-for="(detail, key) in compareResult.details" :key="key" :label="key">
            <span style="color:#999">基线: {{ detail.baseline }}</span>
            <span style="margin:0 8px">→</span>
            <span>当前: {{ detail.current }}</span>
            <span :style="changeClass(detail.status)" style="margin-left:12px">
              {{ detail.change_pct > 0 ? '+' : '' }}{{ detail.change_pct }}%
              [{{ detail.status }}]
            </span>
            <span v-if="detail.reason" style="color:#999;margin-left:8px">({{ detail.reason }})</span>
          </el-descriptions-item>
        </el-descriptions>
      </template>

      <el-empty v-else-if="!loading" description="暂无对比数据" />
    </el-card>
  </div>
</template>
