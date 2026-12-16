<script setup>
import { ref, onMounted, computed, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { useScenarioStore } from '@/stores/scenario'
import api from '@/api'

const store = useScenarioStore()
const loading = ref(false)
const dialogVisible = ref(false)
const editMode = ref(false)
const selectedIds = ref([])
const form = ref(getEmptyForm())
const preview = ref([])
const keyword = ref('')
let debounceTimer = null
watch(keyword, () => { clearTimeout(debounceTimer); debounceTimer = setTimeout(loadData, 300) })

const rwLabels = {
  read: '顺序读', write: '顺序写', randread: '随机读', randwrite: '随机写',
  rw: '混合读写', randrw: '随机混合',
}

function getEmptyForm() {
  return {
    id: null, name: '', description: '',
    bs: '4k', rw: 'randread', iodepth: '1',
    numjobs: 1, runtime: 60, readpct: 70,
    size: '', offset: '', rampTime: 0,
    direct: true, time_based: true, extra_opts: '',
    precondition: false, precondition_passes: 1,
    warmup_rounds: 0, think_time: 0,
  }
}

const isRandrw = computed(() => {
  const rws = (form.value.rw || '').split(',').map(s => s.trim())
  return rws.some(r => r === 'randrw' || r === 'rw')
})

async function loadData() {
  loading.value = true
  try { await store.fetchScenarios({ keyword: keyword.value || undefined }) } finally { loading.value = false }
}

function updatePreview() {
  const f = form.value
  const bsList = f.bs ? f.bs.split(',').map(s => s.trim()).filter(Boolean) : ['?']
  const rwList = f.rw ? f.rw.split(',').map(s => s.trim()).filter(Boolean) : ['?']
  const depthList = f.iodepth ? f.iodepth.split(',').map(s => s.trim()).filter(Boolean) : ['1']
  const combos = []
  for (const bs of bsList) {
    for (const depth of depthList) {
      for (const rw of rwList) {
        const rwLabel = rwLabels[rw] || rw
        const mix = (rw === 'randrw' || rw === 'rw') ? `_${f.readpct}R` : ''
        combos.push({
          bs, rw, iodepth: depth,
          label: `${bs}_${rwLabel}${mix}_${depth}D_${f.numjobs}J`,
        })
      }
    }
  }
  preview.value = combos
}

function openAddDialog() {
  editMode.value = false
  form.value = getEmptyForm()
  updatePreview()
  dialogVisible.value = true
}

function openEditDialog(sc) {
  editMode.value = true
  form.value = {
    id: sc.id, name: sc.name, description: sc.description || '',
    bs: sc.bs || '4k', rw: sc.rw || 'randread', iodepth: String(sc.iodepth || '1'),
    numjobs: sc.numjobs || 1, runtime: sc.runtime || 60, readpct: sc.rwmixread || 70,
    size: sc.size || '', offset: sc.offset || '', rampTime: sc.ramp_time || 0,
    direct: sc.direct != null ? !!sc.direct : true,
    time_based: sc.time_based != null ? !!sc.time_based : true,
    extra_opts: sc.extra_opts || '',
    precondition: !!sc.precondition, precondition_passes: sc.precondition_passes || 1,
    warmup_rounds: sc.warmup_rounds || 0, think_time: sc.think_time || 0,
  }
  updatePreview()
  dialogVisible.value = true
}

async function submitForm() {
  if (!form.value.name) {
    ElMessage.warning('请填写场景名称')
    return
  }
  try {
    const url = editMode.value ? '/api/scenarios/edit' : '/api/scenarios/add'
    const payload = {
      name: form.value.name,
      description: form.value.description,
      bs: form.value.bs,
      rw: form.value.rw,
      iodepth: form.value.iodepth,
      numjobs: form.value.numjobs,
      runtime: form.value.runtime,
      rwmixread: form.value.readpct,
      extra_opts: form.value.extra_opts,
      precondition: form.value.precondition ? 1 : 0,
      precondition_passes: form.value.precondition_passes,
      warmup_rounds: form.value.warmup_rounds,
      think_time: form.value.think_time,
      size: form.value.size || '',
      offset: form.value.offset || '',
      direct: form.value.direct ? 1 : 0,
      time_based: form.value.time_based ? 1 : 0,
      ramp_time: form.value.rampTime || 0,
    }
    if (editMode.value) payload.scenario_id = form.value.id
    const res = await api.post(url, payload)
    if (res.success !== false) {
      ElMessage.success(editMode.value ? '场景更新成功' : '场景添加成功')
      dialogVisible.value = false
      await loadData()
    } else {
      ElMessage.error(res.message || '操作失败')
    }
  } catch (e) { ElMessage.error(e.message) }
}

async function handleDelete(sc) {
  try {
    await store.deleteScenario(sc.id)
    ElMessage.success('删除成功')
    await loadData()
  } catch (e) { ElMessage.error(e.message) }
}

async function handleBatchDelete() {
  if (!selectedIds.value.length) return
  await ElMessageBox.confirm(`确定删除 ${selectedIds.value.length} 个场景？`, '确认', { type: 'warning' })
  try {
    await store.batchDeleteScenarios(selectedIds.value)
    ElMessage.success('批量删除成功')
    selectedIds.value = []
    await loadData()
  } catch (e) { ElMessage.error(e.message) }
}

function handleSelectionChange(rows) { selectedIds.value = rows.map(r => r.id) }

function rwLabel(rw) {
  return rwLabels[rw] || rw
}

onMounted(loadData)
</script>

<template>
  <div>
    <div class="flex-between mb-16">
      <div style="display:flex;align-items:center;gap:8px">
        <el-button type="primary" @click="openAddDialog"><el-icon><Plus /></el-icon> 添加场景</el-button>
        <el-button type="danger" plain :disabled="!selectedIds.length" @click="handleBatchDelete">删除选中 ({{ selectedIds.length }})</el-button>
        <el-input v-model="keyword" placeholder="搜索场景名称..." clearable style="width:220px" @keyup.enter="loadData" @clear="loadData">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
      </div>
      <el-button @click="loadData" :loading="loading"><el-icon><Refresh /></el-icon> 刷新</el-button>
    </div>

    <el-table :data="store.scenarios" stripe v-loading="loading" @selection-change="handleSelectionChange" size="small" style="width:100%">
      <el-table-column type="selection" width="40" />
      <el-table-column prop="id" label="ID" width="50" />
      <el-table-column prop="name" label="名称" min-width="140" show-overflow-tooltip />
      <el-table-column prop="bs" label="块大小" width="80" />
      <el-table-column label="读写模式" width="100">
        <template #default="{ row }">{{ rwLabel(row.rw) || row.rw }}</template>
      </el-table-column>
      <el-table-column prop="iodepth" label="队列深度" width="80" />
      <el-table-column prop="numjobs" label="Jobs" width="60" />
      <el-table-column prop="runtime" label="时长(s)" width="70" />
      <el-table-column prop="description" label="描述" min-width="120" show-overflow-tooltip />
      <el-table-column label="操作" width="140" fixed="right">
        <template #default="{ row }">
          <el-button size="small" text type="primary" @click="openEditDialog(row)">编辑</el-button>
          <el-popconfirm :title="`确定删除 ${row.name}?`" @confirm="handleDelete(row)">
            <template #reference><el-button size="small" text type="danger">删除</el-button></template>
          </el-popconfirm>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" :title="editMode ? '编辑场景' : '添加场景'" width="860px" :close-on-click-modal="false">
      <div class="scenario-edit-layout">
        <div class="scenario-edit-left">
          <el-form :model="form" label-width="110px" size="default">
            <el-form-item label="名称" required><el-input v-model="form.name" placeholder="场景名称" /></el-form-item>
            <el-form-item label="Block Size">
              <el-input v-model="form.bs" placeholder="如 4k,8k (逗号分隔)" @input="updatePreview" />
            </el-form-item>
            <el-form-item label="读写模式">
              <el-input v-model="form.rw" placeholder="如 randread,read (逗号分隔)" @input="updatePreview" />
              <div style="font-size:12px;color:#888;margin-top:4px">可选: randread, randwrite, read, write, randrw, rw</div>
            </el-form-item>
            <el-form-item label="IO Depth">
              <el-input v-model="form.iodepth" placeholder="如 1,4,32 (逗号分隔)" @input="updatePreview" />
            </el-form-item>
            <el-form-item label="Numjobs"><el-input-number v-model="form.numjobs" :min="1" :max="128" @change="updatePreview" /></el-form-item>
            <el-form-item label="Read%(rwmixread)" v-if="isRandrw"><el-input-number v-model="form.readpct" :min="0" :max="100" @change="updatePreview" /></el-form-item>
            <el-form-item label="数据大小"><el-input v-model="form.size" placeholder="如 10G (留空=全盘)" /></el-form-item>
            <el-form-item label="偏移量"><el-input v-model="form.offset" placeholder="如 0 (留空=不偏移)" /></el-form-item>
            <el-form-item label="预热时间(s)"><el-input-number v-model="form.rampTime" :min="0" /></el-form-item>
            <el-form-item label="运行时长(s)"><el-input-number v-model="form.runtime" :min="1" /></el-form-item>
            <el-form-item label="选项">
              <el-checkbox v-model="form.direct">direct=1</el-checkbox>
              <el-checkbox v-model="form.time_based" style="margin-left:16px">time_based=1</el-checkbox>
            </el-form-item>
            <el-form-item label="预处理"><el-switch v-model="form.precondition" /></el-form-item>
            <el-form-item label="预处理轮次" v-if="form.precondition"><el-input-number v-model="form.precondition_passes" :min="1" /></el-form-item>
            <el-form-item label="预热轮次"><el-input-number v-model="form.warmup_rounds" :min="0" /></el-form-item>
            <el-form-item label="思考时间(s)"><el-input-number v-model="form.think_time" :min="0" /></el-form-item>
            <el-form-item label="扩展参数"><el-input v-model="form.extra_opts" type="textarea" :rows="2" placeholder="额外FIO参数，如 --norandommap=1" /></el-form-item>
            <el-form-item label="描述"><el-input v-model="form.description" type="textarea" :rows="2" /></el-form-item>
          </el-form>
        </div>
        <div class="scenario-edit-right">
          <h4 style="margin:0 0 8px;font-size:14px;color:#606266">IO 模型预览</h4>
          <el-tag size="small" type="info" style="margin-bottom:8px">共 {{ preview.length }} 个组合</el-tag>
          <el-table :data="preview" size="small" border style="width:100%" max-height="400">
            <el-table-column prop="bs" label="BS" width="70" />
            <el-table-column prop="rw" label="RW" width="120"><template #default="{ row }">{{ rwLabels[row.rw] || row.rw }}</template></el-table-column>
            <el-table-column prop="iodepth" label="Depth" width="60" />
            <el-table-column prop="label" label="模型" min-width="160" show-overflow-tooltip />
          </el-table>
        </div>
      </div>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" @click="submitForm">{{ editMode ? '保存' : '添加' }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.scenario-edit-layout {
  display: flex;
  gap: 20px;
}
.scenario-edit-left {
  flex: 1;
  min-width: 0;
}
.scenario-edit-right {
  width: 300px;
  flex-shrink: 0;
  border-left: 1px solid #ebeef5;
  padding-left: 20px;
}
.flex-between {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.mb-16 {
  margin-bottom: 16px;
}
</style>
