import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/', redirect: '/tasks' },
  {
    path: '/nodes',
    name: 'NodeList',
    component: () => import('@/views/NodeList.vue'),
    meta: { title: '节点管理', icon: 'Monitor' },
  },
  {
    path: '/jump-hosts',
    name: 'JumpHostList',
    component: () => import('@/views/JumpHostList.vue'),
    meta: { title: '跳板机', icon: 'Connection' },
  },
  {
    path: '/scenarios',
    name: 'ScenarioList',
    component: () => import('@/views/ScenarioList.vue'),
    meta: { title: '场景管理', icon: 'Setting' },
  },
  {
    path: '/workspaces',
    name: 'WorkspaceList',
    component: () => import('@/views/WorkspaceList.vue'),
    meta: { title: '任务空间', icon: 'FolderOpened' },
  },
  {
    path: '/workspaces/:id',
    name: 'WorkspaceDetail',
    component: () => import('@/views/WorkspaceDetail.vue'),
    meta: { title: '空间详情', icon: 'FolderOpened', hideInNav: true },
  },
  {
    path: '/tasks',
    name: 'TaskList',
    component: () => import('@/views/TaskList.vue'),
    meta: { title: '任务列表', icon: 'List' },
  },
  {
    path: '/tasks/:id',
    name: 'TaskDetail',
    component: () => import('@/views/TaskDetail.vue'),
    meta: { title: '任务详情', icon: 'Document', hideInNav: true },
  },
  {
    path: '/tasks/:id/compare/:baselineId',
    name: 'ComparePage',
    component: () => import('@/views/ComparePage.vue'),
    meta: { title: '性能对比', icon: 'DataAnalysis', hideInNav: true },
  },
  {
    path: '/baseline-data',
    name: 'BaselineData',
    component: () => import('@/views/BaselineData.vue'),
    meta: { title: '基线管理', icon: 'DataLine' },
  },
  {
    path: '/pipelines',
    name: 'PipelineList',
    component: () => import('@/views/PipelineList.vue'),
    meta: { title: '流水线', icon: 'SetUp' },
  },
  {
    path: '/pipelines/:id',
    name: 'PipelineDetail',
    component: () => import('@/views/PipelineDetail.vue'),
    meta: { title: '流水线详情', icon: 'SetUp', hideInNav: true },
  },
  {
    path: '/custom-scripts',
    name: 'ScriptList',
    component: () => import('@/views/ScriptList.vue'),
    meta: { title: '自定义脚本', icon: 'Document' },
  },
  {
    path: '/custom-scripts/:id',
    name: 'ScriptDetail',
    component: () => import('@/views/ScriptDetail.vue'),
    meta: { title: '脚本详情', icon: 'Document', hideInNav: true },
  },
  {
    path: '/script-executions',
    name: 'ExecutionList',
    component: () => import('@/views/ExecutionList.vue'),
    meta: { title: '脚本执行', icon: 'VideoPlay', hideInNav: true },
  },
  {
    path: '/script-executions/:id',
    name: 'ExecutionDetail',
    component: () => import('@/views/ExecutionDetail.vue'),
    meta: { title: '执行详情', icon: 'VideoPlay', hideInNav: true },
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach((to) => {
  document.title = `${to.meta.title || 'FIO'} - 性能测试平台`
})

export default router
