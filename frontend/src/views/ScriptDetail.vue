<script setup>
import { ref, onMounted, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getScript, getVersions, executeScript, updateScript, getFioBinaryInfo, getScriptsList, cloneScript } from '@/api/custom_script'
import { getWorkspaces } from '@/api/workspace'
import { getNodes } from '@/api/node'

const route = useRoute()
const router = useRouter()
const scriptId = computed(() => route.params.id)
const script = ref({})
const versions = ref([])
const loading = ref(false)
const activeRightTab = ref('params')
const nodes = ref([])

const executeVisible = ref(false)
const execForm = ref({ name: '', timeout: 300, executionMode: 'parallel', selectedNodeIds: [], params: [], uploadFio: false })
const fioInfo = ref({ fio_version: '', available_archs: [], fio_remote_path: '' })
const allScripts = ref([])
const nodeConfigs = ref({})

const editVisible = ref(false)
const editForm = ref({ name: '', description: '', content: '', params: [{ key: '', value: '' }], workspace_id: null })
const workspaces = ref([])

async function loadData() {
  loading.value = true
  try {
    const res = await getScript(scriptId.value)
    if (res.success !== false) {
      const d = res.data || res
      script.value = d
      editForm.value.name = d.name || ''
      editForm.value.description = d.description || ''
      editForm.value.content = d.content || ''
      editForm.value.workspace_id = d.workspace_id || null
      if (d.latest_version?.input_params?.length) {
        editForm.value.params = d.latest_version.input_params.map(p => ({ key: p.name, value: p.default || '' }))
      } else {
        editForm.value.params = [{ key: '', value: '' }]
      }
    }
  } catch { /* */ }
  try {
    const res = await getVersions(scriptId.value)
    if (res.success !== false) versions.value = (res.data?.versions || res.versions || [])
  } catch { /* */ }
  finally { loading.value = false }
}

function openExecuteModal() {
  const name = script.value.name || 'script'
  execForm.value.name = name + '_run_' + Date.now()
  execForm.value.selectedNodeIds = []
  execForm.value.executionMode = 'parallel'
  execForm.value.uploadFio = false
  execForm.value.params = script.value.latest_version?.input_params?.map(p => ({ key: p.name, value: p.default || '' })) || []
  nodeConfigs.value = {}
  executeVisible.value = true
}

async function loadFioInfo() {
  try {
    const res = await getFioBinaryInfo()
    if (res.success !== false) {
      const d = res.data || res
      fioInfo.value = { fio_version: d.fio_version || '未知', available_archs: d.available_archs || [], fio_remote_path: d.fio_remote_path || '' }
    }
  } catch { /* */ }
}

async function loadAllScripts() {
  try {
    const res = await getScriptsList({ per_page: 200 })
    if (res.success !== false) allScripts.value = (res.data?.scripts || res.scripts || [])
  } catch { /* */ }
}

function nodeConfigForm(nid) {
  if (!nodeConfigs.value[nid]) {
    nodeConfigs.value[nid] = { scriptId: null, uploadFio: null, expanded: false }
  }
  return nodeConfigs.value[nid]
}

function hasNodeConfig(nid) {
  const c = nodeConfigs.value[nid]
  return c && (c.scriptId || c.uploadFio !== null)
}

function toggleNodeConfig(nid) {
  const c = nodeConfigForm(nid)
  c.expanded = !c.expanded
}

function getNodeName(nid) {
  const n = nodes.value.find(n => n.id === nid)
  return n ? (n.name || n.host) : `Node#${nid}`
}

async function loadNodes() {
  try {
    const res = await getNodes()
    if (res.success !== false) nodes.value = res.nodes || res.data || []
  } catch { /* */ }
}

function addEditParam() { editForm.value.params.push({ key: '', value: '' }) }
function removeEditParam(i) { editForm.value.params.splice(i, 1) }

async function submitExecution() {
  if (!execForm.value.name) return ElMessage.warning('请输入执行名称')
  if (!execForm.value.selectedNodeIds.length) return ElMessage.warning('请至少选择一个目标节点')
  const inputValues = {}
  execForm.value.params.forEach(p => { if (p.key.trim()) inputValues[p.key.trim()] = p.value })
  const node_configs = {}
  for (const nid of execForm.value.selectedNodeIds) {
    const c = nodeConfigs.value[nid]
    if (c && (c.scriptId || c.uploadFio !== null)) {
      const cfg = {}
      if (c.scriptId) cfg.script_id = c.scriptId
      if (c.uploadFio !== null) cfg.upload_fio = c.uploadFio
      if (Object.keys(cfg).length) node_configs[nid] = cfg
    }
  }
  try {
    const res = await executeScript(scriptId.value, {
      name: execForm.value.name, script_version: script.value.current_version,
      node_ids: execForm.value.selectedNodeIds, input_values: inputValues, timeout: execForm.value.timeout,
      execution_mode: execForm.value.executionMode,
      auto_start: false, upload_fio: execForm.value.uploadFio,
      node_configs: Object.keys(node_configs).length ? node_configs : undefined,
    })
    if (res.success !== false) {
      ElMessage.success('执行已创建'); executeVisible.value = false
      const eid = res.data?.execution_id || res.execution_id
      if (eid) router.push(`/script-executions/${eid}`)
    } else ElMessage.error(res.error || '创建失败')
  } catch (e) { ElMessage.error(e.message || '创建失败') }
}

async function submitEdit() {
  if (!editForm.value.name) return ElMessage.warning('请输入脚本名称')
  if (!editForm.value.content) return ElMessage.warning('请输入脚本内容')
  const inputParams = editForm.value.params.filter(p => p.key.trim()).map(p => ({ name: p.key.trim(), type: 'string', default: p.value, description: '' }))
  try {
    const res = await updateScript(scriptId.value, {
      name: editForm.value.name, description: editForm.value.description,
      content: editForm.value.content, input_params: inputParams, output_params: [],
      workspace_id: editForm.value.workspace_id,
    })
    if (res.success !== false) { ElMessage.success('保存成功'); editVisible.value = false; loadData() }
    else ElMessage.error(res.error || '保存失败')
  } catch (e) { ElMessage.error(e.message || '保存失败') }
}

function goExecList() { router.push('/script-executions') }
function goBack() { router.push('/custom-scripts') }

async function handleCloneScript() {
  try {
    const res = await cloneScript(scriptId.value)
    if (res.success !== false) {
      ElMessage.success('克隆成功')
      const newId = res.data?.script_id
      if (newId) router.push(`/custom-scripts/${newId}`)
    } else {
      ElMessage.error(res.error || '克隆失败')
    }
  } catch (e) { ElMessage.error(e.message || '克隆失败') }
}

onMounted(() => { loadData(); loadWorkspaces(); loadNodes(); loadFioInfo(); loadAllScripts() })

async function loadWorkspaces() {
  try {
    const res = await getWorkspaces()
    if (res.success !== false) workspaces.value = res.workspaces || res.data || []
  } catch { /* */ }
}
</script>

<template>
  <div v-loading="loading" style="padding:0 4px">
    <!-- 顶部操作栏 -->
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:24px">
      <div style="display:flex;align-items:center;gap:12px">
        <el-button text @click="goBack" style="padding:0"><el-icon size="18"><svg viewBox="0 0 1024 1024" xmlns="http://www.w3.org/2000/svg"><path fill="currentColor" d="M609.408 149.376 277.76 489.6a32 32 0 0 0 0 44.672l331.648 340.352a29.12 29.12 0 0 0 41.728 0 30.592 30.592 0 0 0 0-42.752L339.264 511.936l311.872-319.872a30.592 30.592 0 0 0 0-42.688 29.12 29.12 0 0 0-41.728 0z"/></svg></el-icon></el-button>
        <div>
          <div style="font-size:20px;font-weight:700;color:#303133">{{ script.name }}</div>
          <div style="font-size:13px;color:#909399;margin-top:2px">{{ script.description || '暂无描述' }}</div>
        </div>
        <el-tag size="small" style="margin-left:8px">v{{ script.current_version }}</el-tag>
      </div>
      <div style="display:flex;gap:10px">
        <el-button size="default" @click="goExecList">执行记录</el-button>
        <el-button size="default" @click="editVisible = true">
          <el-icon style="margin-right:4px"><svg viewBox="0 0 1024 1024" xmlns="http://www.w3.org/2000/svg"><path fill="currentColor" d="M600.704 64a32 32 0 0 1 30.464 22.208l35.2 109.376c13.888 5.952 27.264 12.8 40.064 20.48l111.68-26.624a32 32 0 0 1 34.432 14.912l65.536 113.472a32 32 0 0 1-4.032 37.12l-74.944 84.608c1.344 14.976 2.048 30.144 2.048 45.44s-.704 30.464-2.048 45.44l74.944 84.608a32 32 0 0 1 4.032 37.12l-65.536 113.472a32 32 0 0 1-34.432 14.912l-111.68-26.624c-12.8 7.68-26.176 14.528-40.064 20.48l-35.2 109.376A32 32 0 0 1 600.704 960H469.248a32 32 0 0 1-30.464-22.208l-35.2-109.376a337.792 337.792 0 0 1-40.064-20.48l-111.68 26.624a32 32 0 0 1-34.432-14.912L182.272 706.24a32 32 0 0 1 4.032-37.12l74.944-84.608A380.48 380.48 0 0 1 259.2 539.2c0-15.296.704-30.464 2.048-45.44l-74.944-84.608a32 32 0 0 1-4.032-37.12l65.536-113.472a32 32 0 0 1 34.432-14.912l111.68 26.624c12.8-7.68 26.176-14.528 40.064-20.48l35.2-109.376A32 32 0 0 1 469.248 64h131.456zM535.04 448a96 96 0 1 0 0 192 96 96 0 0 0 0-192z"/></svg></el-icon>
          编辑
        </el-button>
        <el-button size="default" type="warning" @click="handleCloneScript">克隆脚本</el-button>
        <el-button size="default" type="primary" @click="openExecuteModal">
          <el-icon style="margin-right:4px"><svg viewBox="0 0 1024 1024" xmlns="http://www.w3.org/2000/svg"><path fill="currentColor" d="M896 160H128v-32a32 32 0 0 1 32-32h704a32 32 0 0 1 32 32v32zM512 320l288 224H608v352H416V544H224l288-224z"/></svg></el-icon>
           创建执行
        </el-button>
      </div>
    </div>

    <!-- 统计卡片 -->
    <div style="display:flex;gap:16px;margin-bottom:24px">
      <div style="flex:1;background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);border-radius:10px;padding:20px 24px;color:#fff">
        <div style="font-size:13px;opacity:0.85">当前版本</div>
        <div style="font-size:28px;font-weight:700;margin-top:4px">v{{ script.current_version || 1 }}</div>
      </div>
      <div style="flex:1;background:linear-gradient(135deg,#f093fb 0%,#f5576c 100%);border-radius:10px;padding:20px 24px;color:#fff">
        <div style="font-size:13px;opacity:0.85">执行次数</div>
        <div style="font-size:28px;font-weight:700;margin-top:4px">{{ script.execution_count || 0 }}</div>
      </div>
      <div style="flex:1;background:linear-gradient(135deg,#4facfe 0%,#00f2fe 100%);border-radius:10px;padding:20px 24px;color:#fff">
        <div style="font-size:13px;opacity:0.85">输入参数</div>
        <div style="font-size:28px;font-weight:700;margin-top:4px">{{ script.latest_version?.input_params?.length || 0 }}</div>
      </div>
      <div style="flex:1;background:linear-gradient(135deg,#43e97b 0%,#38f9d7 100%);border-radius:10px;padding:20px 24px;color:#fff">
        <div style="font-size:13px;opacity:0.85">版本总数</div>
        <div style="font-size:28px;font-weight:700;margin-top:4px">{{ versions.length }}</div>
      </div>
    </div>

    <!-- 主体左右布局 -->
    <div style="display:flex;gap:20px">
      <!-- 左侧：脚本内容 -->
      <div style="flex:1;min-width:0">
        <el-card shadow="hover" style="border-radius:10px">
          <template #header>
            <div style="display:flex;justify-content:space-between;align-items:center">
              <span style="font-weight:600;font-size:15px">脚本内容</span>
              <el-tag size="small" type="info">Shell</el-tag>
            </div>
          </template>
          <div style="background:#1e1e1e;border-radius:8px;padding:16px;max-height:520px;overflow:auto">
            <pre style="color:#d4d4d4;font-family:'Consolas','Monaco','Courier New',monospace;font-size:13px;line-height:1.6;margin:0;white-space:pre-wrap;word-break:break-all">{{ script.content || '# 暂无脚本内容' }}</pre>
          </div>
        </el-card>
      </div>

      <!-- 右侧 -->
      <div style="flex:0 0 360px">
        <el-card shadow="hover" style="border-radius:10px;margin-bottom:16px">
          <el-tabs v-model="activeRightTab" style="--el-tabs-header-height:44px">
            <el-tab-pane label="参数定义" name="params">
              <div v-if="script.latest_version?.input_params?.length" style="padding:4px 0">
                <div v-for="p in script.latest_version.input_params" :key="p.name" style="display:flex;align-items:center;padding:10px 12px;background:#f8f9fb;border-radius:8px;margin-bottom:8px">
                  <div style="flex:1">
                    <div style="font-weight:600;font-size:14px;color:#303133">{{ p.name }}</div>
                    <div style="font-size:12px;color:#909399;margin-top:2px">{{ p.type }}{{ p.description ? ' · ' + p.description : '' }}</div>
                  </div>
                  <el-tag v-if="p.default" size="small" type="info" style="max-width:120px;overflow:hidden;text-overflow:ellipsis">{{ p.default }}</el-tag>
                  <span v-else style="font-size:12px;color:#f56c6c">必填</span>
                </div>
              </div>
              <el-empty v-else description="无输入参数" :image-size="60" />
            </el-tab-pane>

            <el-tab-pane label="版本历史" name="versions">
              <div v-if="versions.length" style="padding:4px 0">
                <div v-for="v in versions" :key="v.id" style="display:flex;align-items:center;justify-content:space-between;padding:10px 12px;background:#f8f9fb;border-radius:8px;margin-bottom:8px">
                  <div style="display:flex;align-items:center;gap:10px">
                    <div style="width:32px;height:32px;border-radius:50%;background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:600">{{ v.version }}</div>
                    <div>
                      <div style="font-size:13px;font-weight:500;color:#303133">版本 {{ v.version }}</div>
                      <div style="font-size:11px;color:#909399">{{ v.created_at }}</div>
                    </div>
                  </div>
                  <el-tag v-if="v.version === script.current_version" size="small" type="success">当前</el-tag>
                </div>
              </div>
              <el-empty v-else description="无版本记录" :image-size="60" />
            </el-tab-pane>
          </el-tabs>
        </el-card>

        <el-card shadow="hover" style="border-radius:10px">
          <template #header><span style="font-weight:600;font-size:15px">基本信息</span></template>
          <div style="font-size:13px;color:#606266">
            <div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid #f2f3f5">
              <span style="color:#909399">创建时间</span><span>{{ script.created_at || '-' }}</span>
            </div>
            <div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid #f2f3f5">
              <span style="color:#909399">更新时间</span><span>{{ script.updated_at || '-' }}</span>
            </div>
            <div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid #f2f3f5">
              <span style="color:#909399">工作空间</span>
              <el-tag v-if="script.workspace_id" size="small" type="info">{{ workspaces.find(w => w.id === script.workspace_id)?.name || '#' + script.workspace_id }}</el-tag>
              <span v-else style="color:#c0c4cc;font-size:12px">未归属</span>
            </div>
            <div style="display:flex;justify-content:space-between;padding:8px 0">
              <span style="color:#909399">脚本ID</span><span>{{ script.id }}</span>
            </div>
          </div>
        </el-card>
      </div>
    </div>

    <!-- 运行对话框 -->
    <el-dialog v-model="executeVisible" title="创建执行" width="580px" :close-on-click-modal="false">
      <el-form label-width="100px" style="max-height:60vh;overflow-y:auto;padding-right:8px">
        <el-form-item label="执行名称" required>
          <el-input v-model="execForm.name" placeholder="名称" />
        </el-form-item>
        <el-form-item label="执行模式">
          <el-radio-group v-model="execForm.executionMode">
            <el-radio-button value="parallel">
              <span>并行</span>
              <div style="font-size:11px;color:#909399">所有节点同时执行</div>
            </el-radio-button>
            <el-radio-button value="serial">
              <span>串行</span>
              <div style="font-size:11px;color:#909399">逐节点顺序执行</div>
            </el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="超时(秒)">
          <el-input-number v-model="execForm.timeout" :min="10" :max="86400" style="width:200px" />
        </el-form-item>
        <el-form-item label="上传FIO">
          <el-checkbox v-model="execForm.uploadFio">部署 FIO 工具到目标节点</el-checkbox>
          <div v-if="execForm.uploadFio && fioInfo.fio_version" style="font-size:12px;color:#909399;margin-top:4px">
            FIO 版本: {{ fioInfo.fio_version }}，支持架构: {{ fioInfo.available_archs.join(', ') || '无' }}
          </div>
          <div v-if="execForm.uploadFio && fioInfo.fio_version" style="font-size:12px;color:#67c23a;margin-top:4px">
            FIO 将上传到远端节点固定路径 {{ fioInfo.fio_remote_path || '/tmp/fio_platform/fio' }}，脚本可直接使用该路径或 $FIO_BIN 环境变量调用
          </div>
          <div v-if="execForm.uploadFio && !fioInfo.fio_version" style="font-size:12px;color:#e6a23c;margin-top:4px">
            未检测到本地 FIO 二进制文件，执行时将跳过上传
          </div>
        </el-form-item>
        <el-form-item label="目标节点" required>
          <el-select v-model="execForm.selectedNodeIds" multiple placeholder="选择目标节点" style="width:100%" filterable>
            <el-option v-for="n in nodes" :key="n.id" :label="`${n.name || n.host} (${n.host})`" :value="n.id">
              <div style="display:flex;justify-content:space-between;align-items:center">
                <span>{{ n.name || n.host }}</span>
                <span style="color:#909399;font-size:12px">{{ n.host }}</span>
              </div>
            </el-option>
          </el-select>
          <div v-if="!nodes.length" style="color:#f56c6c;font-size:12px;margin-top:4px">暂无可用节点，请先添加节点</div>
          <!-- 节点级配置覆盖 -->
          <div v-if="execForm.selectedNodeIds.length" style="margin-top:12px">
            <div style="font-size:12px;color:#909399;margin-bottom:6px">节点差异化配置（可选）</div>
            <div v-for="nid in execForm.selectedNodeIds" :key="nid" style="margin-bottom:8px;border:1px solid #ebeef5;border-radius:6px;overflow:hidden">
              <div style="display:flex;align-items:center;justify-content:space-between;padding:8px 12px;background:#fafafa;cursor:pointer" @click="toggleNodeConfig(nid)">
                <span style="font-size:13px;font-weight:500">{{ getNodeName(nid) }}</span>
                <div style="display:flex;align-items:center;gap:6px">
                  <el-tag v-if="hasNodeConfig(nid)" size="small" type="warning">已自定义</el-tag>
                  <el-tag v-else size="small" type="info">使用默认</el-tag>
                  <el-icon size="12"><svg viewBox="0 0 1024 1024" xmlns="http://www.w3.org/2000/svg"><path fill="currentColor" d="M340.864 149.312a32 32 0 0 1 0 45.248L531.008 384.64 340.864 574.72a32 32 0 0 0 45.248 45.248l213.888-213.952a32 32 0 0 0 0-45.248L386.112 149.312a32 32 0 0 0-45.248 0z"/></svg></el-icon>
                </div>
              </div>
              <div v-if="nodeConfigForm(nid).expanded" style="padding:12px;background:#fff">
                <el-form-item label="指定脚本" label-width="80px" style="margin-bottom:8px">
                  <el-select v-model="nodeConfigForm(nid).scriptId" placeholder="使用默认脚本" clearable style="width:100%" size="small">
                    <el-option v-for="s in allScripts" :key="s.id" :label="s.name" :value="s.id" />
                  </el-select>
                </el-form-item>
                <el-form-item label="FIO上传" label-width="80px" style="margin-bottom:0">
                  <el-select v-model="nodeConfigForm(nid).uploadFio" placeholder="跟随执行级" clearable style="width:100%" size="small">
                    <el-option :value="true" label="上传" />
                    <el-option :value="false" label="不上传" />
                  </el-select>
                </el-form-item>
              </div>
            </div>
          </div>
        </el-form-item>
        <el-form-item v-if="execForm.params.length" label="输入参数">
          <div v-for="p in execForm.params" :key="p.key" style="margin-bottom:8px;width:100%">
            <el-input v-model="p.value" :placeholder="p.key" style="width:100%">
              <template #prepend>{{ p.key }}</template>
            </el-input>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="executeVisible = false">取消</el-button>
        <el-button type="primary" @click="submitExecution">创建</el-button>
      </template>
    </el-dialog>

    <!-- 编辑对话框 -->
    <el-dialog v-model="editVisible" title="编辑脚本" width="720px" :close-on-click-modal="false">
      <el-form label-width="90px" style="max-height:65vh;overflow-y:auto;padding-right:8px">
        <el-form-item label="脚本名称" required>
          <el-input v-model="editForm.name" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="editForm.description" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="工作空间">
          <el-select v-model="editForm.workspace_id" placeholder="选择归属空间（可选）" clearable style="width:100%">
            <el-option v-for="ws in workspaces" :key="ws.id" :label="ws.name" :value="ws.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="脚本内容" required>
          <el-input v-model="editForm.content" type="textarea" :rows="14" style="font-family:Consolas,Monaco,monospace;font-size:13px" />
        </el-form-item>
        <el-form-item label="输入参数">
          <div style="width:100%">
            <div v-for="(p, idx) in editForm.params" :key="idx" style="display:flex;gap:8px;align-items:center;margin-bottom:8px">
              <el-input v-model="p.key" placeholder="参数名 (Key)" style="flex:1" />
              <el-input v-model="p.value" placeholder="默认值 (Value)" style="flex:1" />
              <el-button v-if="editForm.params.length > 1" type="danger" text size="small" @click="removeEditParam(idx)">删除</el-button>
            </div>
            <el-button type="primary" text size="small" @click="addEditParam">+ 添加参数</el-button>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" @click="submitEdit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>
