import { defineStore } from 'pinia'
import { getTasks, getTaskStatus, cancelTask, deleteTask, batchDeleteTasks } from '@/api/task'

export const useTaskStore = defineStore('task', {
  state: () => ({
    tasks: [],
    total: 0,
    page: 1,
    perPage: 20,
    search: '',
    statusFilter: '',
    loading: false,
    pollingTimers: {},
  }),

  actions: {
    async fetchTasks() {
      this.loading = true
      try {
        const res = await getTasks({
          page: this.page,
          per_page: this.perPage,
          search: this.search,
          status: this.statusFilter,
        })
        if (res.success !== false) {
          this.tasks = res.tasks || []
          this.total = res.total || 0
        }
      } finally {
        this.loading = false
      }
    },

    async cancelTask(taskId) {
      return await cancelTask(taskId)
    },

    async deleteTask(taskId) {
      return await deleteTask(taskId)
    },

    async batchDeleteTasks(ids) {
      return await batchDeleteTasks(ids)
    },

    async pollTaskStatus(taskId) {
      return await getTaskStatus(taskId, true) // lite mode for polling
    },

    startPolling(taskId, callback, interval = 10000) {
      if (this.pollingTimers[taskId]) return
      this.pollingTimers[taskId] = setInterval(async () => {
        try {
          const data = await this.pollTaskStatus(taskId)
          callback(data)
          if (data.status && ['completed', 'failed', 'cancelled', 'timeout', 'partial_failed'].includes(data.status)) {
            this.stopPolling(taskId)
          }
        } catch {
          this.stopPolling(taskId)
        }
      }, interval)
    },

    stopPolling(taskId) {
      if (this.pollingTimers[taskId]) {
        clearInterval(this.pollingTimers[taskId])
        delete this.pollingTimers[taskId]
      }
    },
  },
})
