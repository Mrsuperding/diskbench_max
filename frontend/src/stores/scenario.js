import { defineStore } from 'pinia'
import { getScenarios, deleteScenario, batchDeleteScenarios } from '@/api/scenario'

export const useScenarioStore = defineStore('scenario', {
  state: () => ({
    scenarios: [],
    loading: false,
  }),

  actions: {
    async fetchScenarios(params = {}) {
      this.loading = true
      try {
        const res = await getScenarios(params)
        if (Array.isArray(res)) {
          this.scenarios = res
        } else if (res.success !== false) {
          this.scenarios = res.scenarios || res.data || []
        }
      } finally {
        this.loading = false
      }
    },

    async deleteScenario(id) {
      return await deleteScenario(id)
    },

    async batchDeleteScenarios(ids) {
      return await batchDeleteScenarios(ids)
    },
  },
})
