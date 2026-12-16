import api from './index'

export const getBaselines = () => api.get('/api/baselines')
export const deleteBaseline = (id) => api.delete(`/api/baselines/${id}`)
export const batchDeleteBaselines = (ids) => api.post('/api/baselines/batch_delete', { ids })
export const setActiveBaseline = (id, data) => api.post(`/api/baselines/${id}/set_active`, data)
export const getBaselineCompareVersions = (category) => api.get('/api/baseline-compare/versions', { params: category ? { category } : {} })
export const getBaselineCompareResult = (taskId, baselineEnvId, perfLevel) => api.get('/api/baseline-compare', { params: { task_id: taskId, baseline_env_id: baselineEnvId, perf_level: perfLevel } })
