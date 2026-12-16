import api from './index'

export const getScenarios = (params) => api.get('/api/scenarios', { params })
export const deleteScenario = (id) => api.delete(`/api/scenarios/${id}`)
export const batchDeleteScenarios = (ids) => api.post('/api/scenarios/batch_delete', { ids })
