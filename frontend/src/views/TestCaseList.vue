<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '@/api'

const testCases = ref([])
const loading = ref(false)
const dialogVisible = ref(false)
const editMode = ref(false)
const form = ref(getEmptyForm())

const RW_OPTIONS = [
  { value: 'read', label: '顺序读' }, { value: 'write', label: '顺序写' },
  { value: 'randread', label: '随机读' }, { value: 'randwrite', label: '随机写' },
  { value: 'rw', label: '混合读写' }, { value: 'randrw', label: '随机混合' },
]

function getEmptyForm() {
  return {
    id: null, name: '', description: '', bs: '4k', rw: 'randread',
    iodepth: 1, numjobs: 1, runtime: 60, rwmixread: 70, extra_opts: '',
    exec_order: 0, baseline_iops: null, baseline_bw: null, baseline_lat: null
  }
}

const isRandrw = ref(false)

async function loadData() {
  loading.value = true
  try {
    const res = await api.get('/api/test_cases')
    testCases.value = res.cases || res.data || []
  } finally { loading.value = false }
}

function openAddDialog() {
  editMode.value = false
  form.value = getEmptyForm()
  dialogVisible.value = true
}

function openEditDialog(tc) {
  editMode.value = true
  form.value = {
    id: tc.id, name: tc.name, description: tc.description || '',
    bs: tc.bs || '4k', rw: tc.rw || 'randread',
    iodepth: tc.iodepth || 1, numjobs: tc.numjobs || 1,
    runtime: tc.runtime || 60, rwmixread: tc.rwmixread || 70,
    extra_opts: tc.extra_opts || '', exec_order: tc.exec_order || 0,
    baseline_iops: tc.baseline_iops, baseline_bw: tc.baseline_bw, baseline_lat: tc.baseline_lat
  }
  isRandrw.value = ['rw', 'randrw'].includes(tc.rw)
  dialogVisible.value = true
}

async function submitForm() {
  if (!form.value.name || !form.value.bs) {
    ElMessage.warning('请填写用例名称和块大小')
    return
  }
  try {
    const url = editMode.value ? `/api/test_cases/${form.value.id}` : '/api/test_cases'
    const method = editMode.value ? 'put' : 'post'
    const res = await api[method](url, form.value)
    if (res.success !== false) {
      ElMessage.success(editMode.value ? '更新成功' : '添加成功')
      dialogVisible.value = false
      await loadData()
    } else {
      ElMessage.error(res.message || '操作失败')
    }
  } catch (e) { ElMessage.error(e.message) }
}

async function handleDelete(tc) {
  await ElMessageBox.confirm(`确定删除用例 "${tc.name}"？`, '确认', { type: 'warning' })
  try {
    await api.delete(`/api/test_cases/${tc.id}`)
    ElMessage.success('删除成功')
    await loadData()
  } catch (e) { ElMessage.error(e.message) }
}

function rwLabel(rw) {
  const m = { read: '顺序读', write: '顺序写', randread: '随机读', randwrite: '随机写', rw: '混合读写', randrw: '随机混合' }
  return m[rw] || rw
}

onMounted(loadData)
</script>

<template>
  <div>
    <div class="flex-between mb-16">
      <el-button type="primary" @click="openAddDialog"><el-icon><Plus /></el-icon> 添加用例</el-button>
      <el-button @click="loadData" :loading="loading"><el-icon><Refresh /></el-icon> 刷新</el-button>
    </div>

    <el-table :data="testCases" stripe v-loading="loading" size="small" style="width:100%">
      <el-table-column prop="id" label="ID" width="50" />
      <el-table-column prop="name" label="名称" min-width="120" show-overflow-tooltip />
      <el-table-column prop="bs" label="块大小" width="70" />
      <el-table-column label="读写模式" width="90">
        <template #default="{ row }">{{ rwLabel(row.rw) }}</template>
      </el-table-column>
      <el-table-column prop="iodepth" label="队列深度" width="80" />
      <el-table-column prop="runtime" label="时长(s)" width="70" />
      <el-table-column label="基线IOPS" width="90">
        <template #default="{ row }">{{ row.baseline_iops || '-' }}</template>
      </el-table-column>
      <el-table-column label="基线BW" width="80">
        <template #default="{ row }">{{ row.baseline_bw || '-' }}</template>
      </el-table-column>
      <el-table-column label="基线LAT" width="80">
        <template #default="{ row }">{{ row.baseline_lat || '-' }}</template>
      </el-table-column>
      <el-table-column prop="exec_order" label="顺序" width="60" />
      <el-table-column label="操作" width="140" fixed="right">
        <template #default="{ row }">
          <el-button size="small" text type="primary" @click="openEditDialog(row)">编辑</el-button>
          <el-popconfirm :title="`确定删除 ${row.name}?`" @confirm="handleDelete(row)">
            <template #reference><el-button size="small" text type="danger">删除</el-button></template>
          </el-popconfirm>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" :title="editMode ? '编辑用例' : '添加用例'" width="600px">
      <el-form :model="form" label-width="100px" size="default">
        <el-form-item label="名称" required><el-input v-model="form.name" /></el-form-item>
        <el-form-item label="块大小" required><el-input v-model="form.bs" placeholder="4k, 8k..." /></el-form-item>
        <el-form-item label="读写模式" required>
          <el-select v-model="form.rw" style="width:100%">
            <el-option v-for="opt in RW_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="队列深度"><el-input-number v-model="form.iodepth" :min="1" :max="128" /></el-form-item>
        <el-form-item label="Jobs"><el-input-number v-model="form.numjobs" :min="1" :max="64" /></el-form-item>
        <el-form-item label="运行时长(s)"><el-input-number v-model="form.runtime" :min="1" /></el-form-item>
        <el-form-item label="读写比例" v-if="['rw','randrw'].includes(form.rw)"><el-slider v-model="form.rwmixread" :min="0" :max="100" show-input /></el-form-item>
        <el-form-item label="执行顺序"><el-input-number v-model="form.exec_order" :min="0" /></el-form-item>
        <el-divider content-position="left">基线阈值（留空不判定）</el-divider>
        <el-form-item label="基线IOPS"><el-input-number v-model="form.baseline_iops" :min="0" :precision="1" controls-position="right" /></el-form-item>
        <el-form-item label="基线BW"><el-input-number v-model="form.baseline_bw" :min="0" :precision="1" controls-position="right" /></el-form-item>
        <el-form-item label="基线LAT(us)"><el-input-number v-model="form.baseline_lat" :min="0" :precision="1" controls-position="right" /></el-form-item>
        <el-form-item label="额外参数"><el-input v-model="form.extra_opts" placeholder="如: --size=10G" /></el-form-item>
        <el-form-item label="描述"><el-input v-model="form.description" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="dialogVisible = false">取消</el-button><el-button type="primary" @click="submitForm">确定</el-button></template>
    </el-dialog>
  </div>
</template>
