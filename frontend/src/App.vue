<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import router from './router'

const route = useRoute()

const navItems = computed(() =>
  router.getRoutes()
    .filter(r => r.meta?.title && !r.meta?.hideInNav)
    .sort((a, b) => {
      const order = ['NodeList', 'JumpHostList', 'ScenarioList', 'WorkspaceList', 'TaskList', 'PipelineList', 'BaselineData']
      return order.indexOf(a.name) - order.indexOf(b.name)
    })
)

const pageTitle = computed(() => route.meta?.title || 'FIO 性能测试平台')
</script>

<template>
  <div class="layout-container">
    <aside class="layout-sidebar">
      <div class="sidebar-logo">FIO 性能测试平台</div>
      <nav class="sidebar-nav">
        <router-link
          v-for="item in navItems"
          :key="item.name"
          :to="item.path"
          class="nav-item"
          :class="{ active: route.name === item.name }"
        >
          <el-icon><component :is="item.meta.icon" /></el-icon>
          <span>{{ item.meta.title }}</span>
        </router-link>
      </nav>
    </aside>
    <div class="layout-main">
      <header class="layout-header">
        <span class="page-title">{{ pageTitle }}</span>
        <el-button size="small" @click="window.open('/legacy/', '_blank')">旧版入口</el-button>
      </header>
      <main class="layout-content">
        <router-view />
      </main>
    </div>
  </div>
</template>
