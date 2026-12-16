import { defineStore } from 'pinia'
import { getNodes, testNode, healthCheck, deleteNode, batchDeleteNodes } from '@/api/node'

export const useNodeStore = defineStore('node', {
  state: () => ({
    nodes: [],
    loading: false,
  }),

  actions: {
    async fetchNodes(params = {}) {
      this.loading = true
      try {
        const res = await getNodes(params)
        if (Array.isArray(res)) {
          this.nodes = res
        } else if (res.success !== false) {
          this.nodes = res.nodes || res.data || []
        }
      } finally {
        this.loading = false
      }
    },

    async testNode(nodeId) {
      return await testNode(nodeId)
    },

    async healthCheck(nodeId) {
      return await healthCheck(nodeId)
    },

    async deleteNode(nodeId) {
      return await deleteNode(nodeId)
    },

    async batchDeleteNodes(ids) {
      return await batchDeleteNodes(ids)
    },
  },
})
