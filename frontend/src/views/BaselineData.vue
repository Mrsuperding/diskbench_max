<template>
  <div class="baseline-data-page">
    <!-- 筛选栏 -->
    <div class="filter-bar">
      <el-select v-model="filters.category_id" placeholder="选择分类" clearable @change="onCategoryChange" style="width: 160px">
        <el-option v-for="c in categories" :key="c.id" :label="c.display_name || c.name" :value="c.id">
          <span>{{ c.display_name || c.name }}</span>
          <span style="float: right; color: #999; font-size: 12px">{{ c.data_count || 0 }}</span>
        </el-option>
      </el-select>

      <el-select v-model="filters.version_id" placeholder="选择版本" clearable :disabled="!filters.category_id" @change="onVersionChange" style="width: 160px">
        <el-option v-for="v in versions" :key="v.id" :label="v.version" :value="v.id">
          <span>{{ v.version }}</span>
          <span style="float: right; color: #999; font-size: 12px">{{ v.data_count || 0 }}</span>
        </el-option>
      </el-select>

      <el-select v-model="filters.env_id" placeholder="选择环境" clearable :disabled="!filters.version_id" @change="onEnvChange" style="width: 320px" :teleported="true" :popper-class="'env-select-popper'">
        <el-option v-for="e in environments" :key="e.id" :label="e.env_name" :value="e.id">
          <el-tooltip :content="e.env_name" placement="top" :show-after="300" :disabled="!e.env_name || e.env_name.length <= 30">
            <span style="max-width: 420px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: inline-block">{{ e.env_name }}</span>
          </el-tooltip>
          <span style="float: right; color: #999; font-size: 12px">{{ e.data_count || 0 }}</span>
        </el-option>
      </el-select>

      <el-select v-model="filters.perf_level" placeholder="性能层级" clearable :disabled="!filters.env_id" style="width: 140px">
        <el-option v-for="lv in perfLevels" :key="lv" :label="lv" :value="lv" />
      </el-select>

      <el-input v-model="filters.search" placeholder="搜索测试用例" clearable :disabled="!filters.env_id" style="width: 200px" @keyup.enter="loadPerfData">
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>

      <el-button type="primary" :disabled="!filters.env_id" @click="loadPerfData" :loading="loading">
        查询
      </el-button>

      <el-button type="success" @click="openImportDialog">
        导入数据
      </el-button>
    </div>

    <!-- 环境信息（5大类折叠面板） -->
    <div v-if="envInfo" style="margin-bottom: 16px">
      <!-- 环境编辑操作栏 -->
      <div style="margin-bottom: 8px; display: flex; gap: 8px; align-items: center">
        <span style="font-weight: bold; color: #303133">环境信息</span>
        <el-button v-if="!editingEnv" type="primary" size="small" @click="startEditEnv">
          编辑环境
        </el-button>
        <template v-else>
          <el-button type="success" size="small" @click="saveEnvInfo" :loading="savingEnv">保存</el-button>
          <el-button size="small" @click="cancelEditEnv">取消</el-button>
        </template>
      </div>

      <el-collapse v-model="envInfoExpanded" style="max-height: 480px; overflow-y: auto">
        <!-- 1. 计算节点硬件配置 -->
        <el-collapse-item title="🖥️ 计算节点硬件配置" name="compute_hardware">
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item v-for="(label, key) in fieldLabels.compute_hardware" :key="key" :label="label">
              <template v-if="editingEnv">
                <el-input v-model="editEnvInfo.compute_hardware[key]" size="small" />
              </template>
              <template v-else>
                {{ envInfo.compute_hardware?.[key] || '-' }}
              </template>
            </el-descriptions-item>
          </el-descriptions>
        </el-collapse-item>

        <!-- 2. 计算节点业务配置 -->
        <el-collapse-item title="⚙️ 计算节点业务配置" name="compute_business">
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item label="业务版本">
              <template v-if="editingEnv">
                <el-input v-model="editEnvInfo.compute_business.version" size="small" />
              </template>
              <template v-else>
                {{ envInfo.compute_business?.version || '-' }}
              </template>
            </el-descriptions-item>
            <el-descriptions-item label="IP列表">
              <!-- 展示模式 -->
              <template v-if="!editingEnv">
                <el-tag v-for="ip in (envInfo.compute_business?.ip_list || [])" :key="ip" size="small" style="margin: 2px">{{ ip }}</el-tag>
                <span v-if="!envInfo.compute_business?.ip_list?.length">-</span>
              </template>
              <!-- 编辑模式 -->
              <template v-else>
                <el-tag v-for="(ip, idx) in editEnvInfo.compute_business.ip_list" :key="idx" closable @close="editEnvInfo.compute_business.ip_list.splice(idx, 1)" size="small" style="margin: 2px">{{ ip }}</el-tag>
                <el-input size="small" style="width: 150px" placeholder="输入IP后回车" @keyup.enter="addComputeIp" />
              </template>
            </el-descriptions-item>
          </el-descriptions>
          <!-- VBS配置文件参数（编辑模式下只读） -->
          <div v-if="displayEnv.compute_business?.vbs_config && Object.keys(displayEnv.compute_business.vbs_config).length" style="margin-top: 12px">
            <div style="font-weight: bold; margin-bottom: 8px; color: #606266">VBS配置参数{{ editingEnv ? '（只读）' : '' }}</div>
            <el-collapse v-model="vbsExpanded">
              <el-collapse-item :title="`VBS配置 (${Object.keys(displayEnv.compute_business.vbs_config).length} 个参数)`">
                <div class="cfg-grid">
                  <div v-for="(val, key) in displayEnv.compute_business.vbs_config" :key="key" class="cfg-item">
                    <span class="cfg-key">{{ key }}</span>
                    <span class="cfg-val">{{ val }}</span>
                  </div>
                </div>
              </el-collapse-item>
            </el-collapse>
          </div>
        </el-collapse-item>

        <!-- 3. 存储节点硬件配置 -->
        <el-collapse-item title="💾 存储节点硬件配置" name="storage_hardware">
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item v-for="(label, key) in fieldLabels.storage_hardware" :key="key" :label="label">
              <template v-if="editingEnv">
                <el-input v-model="editEnvInfo.storage_hardware[key]" size="small" />
              </template>
              <template v-else>
                {{ envInfo.storage_hardware?.[key] || '-' }}
              </template>
            </el-descriptions-item>
          </el-descriptions>
        </el-collapse-item>

        <!-- 4. 存储节点业务配置 -->
        <el-collapse-item title="🔧 存储节点业务配置" name="storage_business">
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item label="业务版本">
              <template v-if="editingEnv">
                <el-input v-model="editEnvInfo.storage_business.version" size="small" />
              </template>
              <template v-else>
                {{ envInfo.storage_business?.version || '-' }}
              </template>
            </el-descriptions-item>
            <el-descriptions-item label="IP列表">
              <!-- 展示模式 -->
              <template v-if="!editingEnv">
                <el-tag v-for="ip in (envInfo.storage_business?.ip_list || [])" :key="ip" size="small" style="margin: 2px">{{ ip }}</el-tag>
                <span v-if="!envInfo.storage_business?.ip_list?.length">-</span>
              </template>
              <!-- 编辑模式 -->
              <template v-else>
                <el-tag v-for="(ip, idx) in editEnvInfo.storage_business.ip_list" :key="idx" closable @close="editEnvInfo.storage_business.ip_list.splice(idx, 1)" size="small" style="margin: 2px">{{ ip }}</el-tag>
                <el-input size="small" style="width: 150px" placeholder="输入IP后回车" @keyup.enter="addStorageIp" />
              </template>
            </el-descriptions-item>
          </el-descriptions>
          <!-- OSD配置参数（编辑模式下只读） -->
          <div v-if="displayEnv.storage_business?.osd_config && Object.keys(displayEnv.storage_business.osd_config).length" style="margin-top: 12px">
            <div style="font-weight: bold; margin-bottom: 8px; color: #606266">OSD配置参数{{ editingEnv ? '（只读）' : '' }}</div>
            <el-collapse v-model="osdExpanded">
              <el-collapse-item :title="`OSD配置 (${Object.keys(displayEnv.storage_business.osd_config).length} 个参数)`">
                <div class="cfg-grid">
                  <div v-for="(val, key) in displayEnv.storage_business.osd_config" :key="key" class="cfg-item">
                    <span class="cfg-key">{{ key }}</span>
                    <span class="cfg-val">{{ val }}</span>
                  </div>
                </div>
              </el-collapse-item>
            </el-collapse>
          </div>
          <!-- Agent配置参数（编辑模式下只读） -->
          <div v-if="displayEnv.storage_business?.agent_config && Object.keys(displayEnv.storage_business.agent_config).length" style="margin-top: 12px">
            <div style="font-weight: bold; margin-bottom: 8px; color: #606266">Agent配置参数{{ editingEnv ? '（只读）' : '' }}</div>
            <el-collapse v-model="agentExpanded">
              <el-collapse-item :title="`Agent配置 (${Object.keys(displayEnv.storage_business.agent_config).length} 个参数)`">
                <div class="cfg-grid">
                  <div v-for="(val, key) in displayEnv.storage_business.agent_config" :key="key" class="cfg-item">
                    <span class="cfg-key">{{ key }}</span>
                    <span class="cfg-val">{{ val }}</span>
                  </div>
                </div>
              </el-collapse-item>
            </el-collapse>
          </div>
        </el-collapse-item>

        <!-- 5. 存储池配置 -->
        <el-collapse-item title="📦 存储池配置" name="storage_pool">
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item v-for="(label, key) in fieldLabels.storage_pool" :key="key" :label="label">
              <template v-if="editingEnv">
                <el-input v-model="editEnvInfo.storage_pool[key]" size="small" />
              </template>
              <template v-else>
                {{ envInfo.storage_pool?.[key] || '-' }}
              </template>
            </el-descriptions-item>
          </el-descriptions>
        </el-collapse-item>
      </el-collapse>
    </div>

    <!-- 性能数据表格 -->
    <el-table :data="perfData" stripe border style="width: 100%" :max-height="tableHeight"
              v-loading="loading" empty-text="请选择分类、版本、环境后查询"
              :default-sort="{ prop: 'test_case', order: 'ascending' }"
              @sort-change="onSortChange">
      <el-table-column prop="test_case" label="测试用例" min-width="260" fixed sortable="custom" show-overflow-tooltip>
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-input v-model="editRowData.test_case" size="small" />
          </template>
          <template v-else>{{ row.test_case }}</template>
        </template>
      </el-table-column>
      <el-table-column prop="iops" label="IOPS" width="120" align="right" sortable="custom">
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-input v-model="editRowData.iops" size="small" type="number" />
          </template>
          <template v-else>{{ formatNumber(row.iops) }}</template>
        </template>
      </el-table-column>
      <el-table-column prop="bw_mbs" label="BW(MB/s)" width="120" align="right" sortable="custom">
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-input v-model="editRowData.bw_mbs" size="small" type="number" />
          </template>
          <template v-else>{{ formatNumber(row.bw_mbs, 2) }}</template>
        </template>
      </el-table-column>
      <el-table-column prop="lat_ms" label="lat(ms)" width="100" align="right" sortable="custom">
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-input v-model="editRowData.lat_ms" size="small" type="number" />
          </template>
          <template v-else>{{ formatNumber(row.lat_ms, 3) }}</template>
        </template>
      </el-table-column>
      <el-table-column prop="read_iops" label="Read_IOPS" width="120" align="right" sortable="custom">
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-input v-model="editRowData.read_iops" size="small" type="number" />
          </template>
          <template v-else>{{ formatNumber(row.read_iops) }}</template>
        </template>
      </el-table-column>
      <el-table-column prop="read_bw_mbs" label="Read_BW(MB/s)" width="130" align="right" sortable="custom">
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-input v-model="editRowData.read_bw_mbs" size="small" type="number" />
          </template>
          <template v-else>{{ formatNumber(row.read_bw_mbs, 2) }}</template>
        </template>
      </el-table-column>
      <el-table-column prop="write_iops" label="Write_IOPS" width="120" align="right" sortable="custom">
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-input v-model="editRowData.write_iops" size="small" type="number" />
          </template>
          <template v-else>{{ formatNumber(row.write_iops) }}</template>
        </template>
      </el-table-column>
      <el-table-column prop="write_bw_mbs" label="Write_BW(MB/s)" width="130" align="right" sortable="custom">
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-input v-model="editRowData.write_bw_mbs" size="small" type="number" />
          </template>
          <template v-else>{{ formatNumber(row.write_bw_mbs, 2) }}</template>
        </template>
      </el-table-column>
      <el-table-column prop="lat_99_ms" label="Lat_p99(ms)" width="110" align="right" sortable="custom">
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-input v-model="editRowData.lat_99_ms" size="small" type="number" />
          </template>
          <template v-else>{{ formatNumber(row.lat_99_ms, 3) }}</template>
        </template>
      </el-table-column>
      <el-table-column prop="lat_p9999_ms" label="Lat_p9999(ms)" width="120" align="right" sortable="custom">
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-input v-model="editRowData.lat_p9999_ms" size="small" type="number" />
          </template>
          <template v-else>{{ formatNumber(row.lat_p9999_ms, 3) }}</template>
        </template>
      </el-table-column>
      <el-table-column prop="lat_max_ms" label="Lat_max(ms)" width="120" align="right" sortable="custom">
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-input v-model="editRowData.lat_max_ms" size="small" type="number" />
          </template>
          <template v-else>{{ formatNumber(row.lat_max_ms, 3) }}</template>
        </template>
      </el-table-column>
      <!-- 操作列 -->
      <el-table-column label="操作" width="140" fixed="right" align="center">
        <template #default="{ row }">
          <template v-if="editingRowId === row.id">
            <el-button type="success" size="small" @click="savePerfRow" :loading="savingPerf">保存</el-button>
            <el-button size="small" @click="cancelEditRow">取消</el-button>
          </template>
          <template v-else>
            <el-button type="primary" size="small" @click="startEditRow(row)">编辑</el-button>
          </template>
        </template>
      </el-table-column>
    </el-table>

    <!-- 分页 -->
    <div class="pagination-bar" v-if="total > 0">
      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :page-sizes="[50, 100, 200, 500]"
        :total="total"
        layout="total, sizes, prev, pager, next, jumper"
        @size-change="loadPerfData"
        @current-change="loadPerfData"
      />
    </div>

    <!-- 导入数据对话框 -->
    <el-dialog v-model="importDialogVisible" title="导入基线数据" width="520px" :close-on-click-modal="false">
      <el-form label-width="80px">
        <el-form-item label="分类">
          <el-select v-model="importForm.category" placeholder="选择或输入分类" filterable allow-create default-first-option style="width: 100%" @change="onImportCategoryChange">
            <el-option v-for="c in categories" :key="c.id" :label="c.display_name || c.name" :value="c.name" />
          </el-select>
        </el-form-item>
        <el-form-item label="版本">
          <el-select v-model="importForm.version" placeholder="选择或输入版本" filterable allow-create default-first-option style="width: 100%" @change="onImportVersionChange">
            <el-option v-for="v in importVersions" :key="v.id" :label="v.version" :value="v.version" />
          </el-select>
        </el-form-item>
        <el-form-item label="环境">
          <el-select v-model="importForm.env_name" placeholder="选择或输入环境" filterable allow-create default-first-option style="width: 100%">
            <el-option v-for="e in importEnvs" :key="e.id" :label="e.env_name" :value="e.env_name" />
          </el-select>
        </el-form-item>
        <el-form-item label="文件">
          <el-upload
            ref="importUploadRef"
            :auto-upload="false"
            :limit="1"
            accept=".xlsx,.xls"
            :on-change="handleImportFileChange"
            :on-remove="() => { importForm.file = null }"
            drag
          >
            <el-icon style="font-size: 32px; color: #c0c4cc"><Upload /></el-icon>
            <div style="color: #606266">将 xlsx 文件拖到此处，或 <em>点击上传</em></div>
          </el-upload>
        </el-form-item>
      </el-form>

      <!-- 导入结果 -->
      <div v-if="importResult" style="margin-top: 16px; padding: 12px; background: #f0f9eb; border-radius: 4px">
        <div>✅ 导入成功：<strong>{{ importResult.imported }}</strong> 条数据</div>
        <div>环境：{{ importResult.env_name }}</div>
        <div v-if="importResult.has_env_info">📋 已更新环境信息</div>
      </div>

      <template #footer>
        <el-button @click="importDialogVisible = false">关闭</el-button>
        <el-button type="primary" @click="doImport" :loading="importing" :disabled="!importForm.category || !importForm.version || !importForm.file">
          导入
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { Search, Upload } from '@element-plus/icons-vue'

const API_BASE = '/api/baseline-data'

// 字段标签映射
const fieldLabels = {
  compute_hardware: {
    cpu: 'CPU',
    kernel: '内核版本',
    nic_driver: '网卡驱动',
    nic_model: '网卡型号',
    nic_speed: '网卡速率',
    nic_type: '网卡类型',
    cpu_cores: 'CPU核数'
  },
  compute_business: {
    version: '业务版本',
    ip_list: 'IP列表'
  },
  storage_hardware: {
    cpu: 'CPU',
    kernel: '内核版本',
    nic_driver: '网卡驱动',
    nic_model: '网卡型号',
    nic_speed: '网卡速率',
    nic_type: '网卡类型',
    cpu_cores: 'CPU核数',
    disk_type: '磁盘类型',
    node_count: '节点数量'
  },
  storage_business: {
    version: '业务版本',
    ip_list: 'IP列表'
  },
  storage_pool: {
    pool_type: '存储池类型',
    redundancy: '配比',
    network_type: '网络类型',
    dif_format: 'DIF格式',
    baseline: '基线',
    remaining_capacity: '剩余容量',
    node_count: '节点数量',
    disks_per_node: '每节点硬盘数'
  }
}

// 筛选条件
const filters = ref({
  category_id: null,
  version_id: null,
  env_id: null,
  perf_level: '',
  search: '',
})

// 数据
const categories = ref([])
const versions = ref([])
const environments = ref([])
const perfLevels = ref([])
const perfData = ref([])
const envInfo = ref(null)
const envInfoExpanded = ref([])

// cfg 折叠状态
const vbsExpanded = ref([])
const osdExpanded = ref([])
const agentExpanded = ref([])

// 分页
const page = ref(1)
const pageSize = ref(100)
const total = ref(0)

// 状态
const loading = ref(false)
const sortProp = ref('')
const sortOrder = ref('')

// ========== 环境信息编辑 ==========
const editingEnv = ref(false)
const editEnvInfo = ref(null)
const savingEnv = ref(false)

function startEditEnv() {
  // 深拷贝当前 envInfo 作为编辑副本
  editEnvInfo.value = JSON.parse(JSON.stringify(envInfo.value))
  // 确保 ip_list 是数组
  if (editEnvInfo.value.compute_business && !Array.isArray(editEnvInfo.value.compute_business.ip_list)) {
    editEnvInfo.value.compute_business.ip_list = []
  }
  if (editEnvInfo.value.storage_business && !Array.isArray(editEnvInfo.value.storage_business.ip_list)) {
    editEnvInfo.value.storage_business.ip_list = []
  }
  editingEnv.value = true
}

function addComputeIp(event) {
  const ip = event.target.value.trim()
  if (ip && editEnvInfo.value.compute_business.ip_list) {
    editEnvInfo.value.compute_business.ip_list.push(ip)
  }
  event.target.value = ''
}

function addStorageIp(event) {
  const ip = event.target.value.trim()
  if (ip && editEnvInfo.value.storage_business.ip_list) {
    editEnvInfo.value.storage_business.ip_list.push(ip)
  }
  event.target.value = ''
}

function cancelEditEnv() {
  editingEnv.value = false
  editEnvInfo.value = null
}

async function saveEnvInfo() {
  savingEnv.value = true
  try {
    // 构建发送数据：保留 cfg 配置但不在编辑界面修改
    const payload = {
      env_id: filters.value.env_id,
      env_info: JSON.parse(JSON.stringify(editEnvInfo.value))
    }
    const res = await fetch(`${API_BASE}/env-info`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    })
    const data = await res.json()
    if (data.success) {
      envInfo.value = JSON.parse(JSON.stringify(editEnvInfo.value))
      editingEnv.value = false
      editEnvInfo.value = null
      ElMessage.success('环境信息保存成功')
    } else {
      ElMessage.error(data.error || '保存失败')
    }
  } catch (e) {
    console.error('保存环境信息失败', e)
    ElMessage.error('保存环境信息失败')
  } finally {
    savingEnv.value = false
  }
}

// ========== 性能数据编辑 ==========
const editingRowId = ref(null)
const editRowData = ref({})
const savingPerf = ref(false)

function startEditRow(row) {
  editingRowId.value = row.id
  editRowData.value = { ...row }
}

function cancelEditRow() {
  editingRowId.value = null
  editRowData.value = {}
}

async function savePerfRow() {
  savingPerf.value = true
  try {
    const payload = { id: editRowData.value.id }
    // 只发送可编辑的数值字段
    const numericFields = ['iops', 'bw_mbs', 'lat_ms', 'lat_99_ms', 'lat_max_ms', 'read_iops', 'read_bw_mbs', 'write_iops', 'write_bw_mbs', 'lat_p9999_ms']
    for (const f of numericFields) {
      if (editRowData.value[f] !== null && editRowData.value[f] !== undefined && editRowData.value[f] !== '') {
        payload[f] = Number(editRowData.value[f])
      }
    }
    if (editRowData.value.test_case !== undefined) {
      payload.test_case = editRowData.value.test_case
    }

    const res = await fetch(`${API_BASE}/perf`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    })
    const data = await res.json()
    if (data.success) {
      editingRowId.value = null
      editRowData.value = {}
      ElMessage.success('性能数据保存成功')
      loadPerfData()
    } else {
      ElMessage.error(data.error || '保存失败')
    }
  } catch (e) {
    console.error('保存性能数据失败', e)
    ElMessage.error('保存性能数据失败')
  } finally {
    savingPerf.value = false
  }
}

// 表格高度
const tableHeight = computed(() => window.innerHeight - 280)

// 展示用环境数据：编辑模式用 editEnvInfo，非编辑模式用 envInfo
const displayEnv = computed(() => editingEnv.value ? editEnvInfo.value : envInfo.value)

// ========== 工具函数 ==========

function isNestedDict(val) {
  return val !== null && typeof val === 'object' && !Array.isArray(val)
}

// ========== 数据加载 ==========

async function loadCategories() {
  try {
    const res = await fetch(`${API_BASE}/categories`)
    const data = await res.json()
    if (data.success) {
      categories.value = data.categories
    }
  } catch (e) {
    console.error('加载分类失败', e)
  }
}

async function onCategoryChange(categoryId) {
  // 重置下级筛选
  filters.value.version_id = null
  filters.value.env_id = null
  filters.value.perf_level = ''
  versions.value = []
  environments.value = []
  perfLevels.value = []
  perfData.value = []
  envInfo.value = null
  total.value = 0
  editingEnv.value = false
  editEnvInfo.value = null

  if (!categoryId) return

  try {
    const res = await fetch(`${API_BASE}/versions?category_id=${categoryId}`)
    const data = await res.json()
    if (data.success) {
      versions.value = data.versions
    }
  } catch (e) {
    console.error('加载版本失败', e)
  }
}

async function onVersionChange(versionId) {
  filters.value.env_id = null
  filters.value.perf_level = ''
  environments.value = []
  perfLevels.value = []
  perfData.value = []
  envInfo.value = null
  total.value = 0
  editingEnv.value = false
  editEnvInfo.value = null

  if (!versionId) return

  try {
    const res = await fetch(`${API_BASE}/environments?version_id=${versionId}`)
    const data = await res.json()
    if (data.success) {
      environments.value = data.environments
    }
  } catch (e) {
    console.error('加载环境失败', e)
  }
}

async function onEnvChange(envId) {
  filters.value.perf_level = ''
  perfLevels.value = []
  perfData.value = []
  envInfo.value = null
  total.value = 0
  editingEnv.value = false
  editEnvInfo.value = null

  if (!envId) return

  // 加载环境信息
  loadEnvInfo(envId)
  // 自动加载数据
  loadPerfData()
}

async function loadEnvInfo(envId) {
  try {
    const res = await fetch(`${API_BASE}/env-info?env_id=${envId}`)
    const data = await res.json()
    if (data.success && data.environment) {
      let info = data.environment.env_info || null
      // 兼容旧格式：如果不是5大类结构，包装到 storage_hardware
      if (info && !info.compute_hardware && !info.storage_hardware && !info.storage_pool) {
        info = { storage_hardware: info }
      }
      // 兼容旧格式：ip (string) → ip_list (string[])
      if (info) {
        if (info.compute_business && typeof info.compute_business.ip === 'string') {
          info.compute_business.ip_list = info.compute_business.ip ? [info.compute_business.ip] : []
          delete info.compute_business.ip
        }
        if (info.storage_business && typeof info.storage_business.ip === 'string') {
          info.storage_business.ip_list = info.storage_business.ip ? [info.storage_business.ip] : []
          delete info.storage_business.ip
        }
        // 确保 ip_list 存在且是数组
        if (info.compute_business && !Array.isArray(info.compute_business.ip_list)) {
          info.compute_business.ip_list = []
        }
        if (info.storage_business && !Array.isArray(info.storage_business.ip_list)) {
          info.storage_business.ip_list = []
        }
      }
      envInfo.value = info
      if (envInfo.value) {
        envInfoExpanded.value = ['compute_hardware', 'storage_hardware', 'storage_pool']
      }
    }
  } catch (e) {
    console.error('加载环境信息失败', e)
  }
}

async function loadPerfData() {
  const envId = filters.value.env_id
  if (!envId) return

  loading.value = true
  try {
    const params = new URLSearchParams({
      env_id: envId,
      page: page.value,
      page_size: pageSize.value,
    })
    if (filters.value.perf_level) {
      params.set('perf_level', filters.value.perf_level)
    }
    if (filters.value.search) {
      params.set('search', filters.value.search)
    }

    const res = await fetch(`${API_BASE}/perf?${params}`)
    const data = await res.json()
    if (data.success) {
      perfData.value = data.data
      perfLevels.value = data.perf_levels || []
      total.value = data.total
    }
  } catch (e) {
    console.error('加载性能数据失败', e)
  } finally {
    loading.value = false
  }
}

// ========== 工具函数 ==========

function formatNumber(val, decimals = 0) {
  if (val === null || val === undefined) return '-'
  const num = Number(val)
  if (isNaN(num)) return '-'
  if (decimals === 0) {
    return num.toLocaleString()
  }
  return num.toLocaleString(undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
}

function onSortChange({ prop, order }) {
  sortProp.value = prop
  sortOrder.value = order
  if (!prop || !order) return
  const dir = order === 'ascending' ? 1 : -1
  perfData.value = [...perfData.value].sort((a, b) => {
    const va = a[prop], vb = b[prop]
    if (va === null || va === undefined) return 1
    if (vb === null || vb === undefined) return -1
    if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * dir
    return String(va).localeCompare(String(vb)) * dir
  })
}

// ========== 导入数据 ==========
const importDialogVisible = ref(false)
const importForm = ref({
  category: '',
  version: '',
  env_name: '',
  file: null,
})
const importing = ref(false)
const importResult = ref(null)
const importUploadRef = ref(null)
// 导入对话框独立的版本/环境列表（联动加载）
const importVersions = ref([])
const importEnvs = ref([])

async function onImportCategoryChange(val) {
  // 清空下级选择
  importForm.value.version = ''
  importForm.value.env_name = ''
  importEnvs.value = []
  if (!val) { importVersions.value = []; return }
  // 从分类列表找到 category_id
  const cat = categories.value.find(c => c.name === val)
  if (!cat) { importVersions.value = []; return }
  try {
    const res = await fetch(`${API_BASE}/versions?category_id=${cat.id}`)
    const data = await res.json()
    importVersions.value = data.versions || []
  } catch { importVersions.value = [] }
}

async function onImportVersionChange(val) {
  // 清空下级选择
  importForm.value.env_name = ''
  if (!val) { importEnvs.value = []; return }
  // 从导入版本列表找到 version_id
  const ver = importVersions.value.find(v => v.version === val)
  if (!ver) { importEnvs.value = []; return }
  try {
    const res = await fetch(`${API_BASE}/environments?version_id=${ver.id}`)
    const data = await res.json()
    importEnvs.value = data.environments || []
  } catch { importEnvs.value = [] }
}

function openImportDialog() {
  importForm.value = {
    category: '',
    version: '',
    env_name: '',
    file: null,
  }
  importResult.value = null
  importing.value = false
  importVersions.value = []
  importEnvs.value = []
  importDialogVisible.value = true
}

function handleImportFileChange(uploadFile) {
  importForm.value.file = uploadFile.raw
}

async function doImport() {
  if (!importForm.value.category || !importForm.value.version || !importForm.value.file) {
    ElMessage.warning('请填写分类、版本并选择文件')
    return
  }

  importing.value = true
  importResult.value = null
  try {
    const formData = new FormData()
    formData.append('file', importForm.value.file)
    formData.append('category', importForm.value.category)
    formData.append('version', importForm.value.version)
    formData.append('env_name', importForm.value.env_name)

    const res = await fetch(`${API_BASE}/import`, {
      method: 'POST',
      body: formData
    })
    const data = await res.json()
    if (data.success) {
      importResult.value = data
      ElMessage.success(`成功导入 ${data.imported} 条数据`)
      // 刷新分类列表和环境信息
      loadCategories()
      if (filters.value.category_id) {
        onCategoryChange(filters.value.category_id)
      }
    } else {
      ElMessage.error(data.error || '导入失败')
    }
  } catch (e) {
    console.error('导入失败', e)
    ElMessage.error('导入失败: ' + e.message)
  } finally {
    importing.value = false
  }
}

// ========== 初始化 ==========

onMounted(() => {
  loadCategories()
})
</script>

<style scoped>
.baseline-data-page {
  padding: 0;
}

.filter-bar {
  display: flex;
  gap: 12px;
  align-items: center;
  margin-bottom: 16px;
  flex-wrap: wrap;
}

.cfg-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
  gap: 4px 16px;
}

.cfg-item {
  display: flex;
  gap: 8px;
  padding: 2px 0;
  font-size: 12px;
}

.cfg-key {
  color: #666;
  min-width: 200px;
  font-family: monospace;
}

.cfg-val {
  color: #333;
  word-break: break-all;
}

.pagination-bar {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}
</style>

<style>
/* 环境选择下拉面板加宽，显示完整环境名称 */
.env-select-popper {
  min-width: 480px !important;
}
</style>
