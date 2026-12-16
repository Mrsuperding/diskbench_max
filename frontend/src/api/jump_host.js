import api from './index'

export const getJumpHosts = () => api.get('/api/jump_hosts')
export const createJumpHost = (data) => api.post('/legacy/jump_hosts/create', data)
export const updateJumpHost = (id, data) => api.post(`/legacy/jump_hosts/${id}/update`, data)
export const deleteJumpHost = (id) => api.post(`/legacy/jump_hosts/${id}/delete`)
export const testJumpHost = (id) => api.post(`/legacy/jump_hosts/${id}/test`)
