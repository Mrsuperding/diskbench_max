import api from './index'

export const getNodes = (params) => api.get('/api/nodes', { params })
export const deleteNode = (id) => api.delete(`/api/nodes/${id}`)
export const batchDeleteNodes = (ids) => api.post('/api/nodes/batch_delete', { ids })
export const testNode = (id) => api.post(`/api/nodes/${id}/test`)
export const batchTestNodes = () => api.post('/api/nodes/batch_test')
export const healthCheck = (id) => api.post(`/api/nodes/${id}/health_check`)
