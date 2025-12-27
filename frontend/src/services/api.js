import axios from 'axios'

const API_BASE_URL = '/api'

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
})

// Service pour les analyses
export const analysesService = {
  getAll: (params = {}) => api.get('/analyses/', { params }),
  getById: (id) => api.get(`/analyses/${id}/`),
  predireML: (id, force = false) => 
    api.post(`/analyses/${id}/predire_ml/`, { force }),
  telechargerBandes: (id, resolution = 10) =>
    api.post(`/analyses/${id}/telecharger_bandes/`, { resolution }),
  // Nouveaux endpoints optimisés
  getDatesDisponibles: (params = {}) => 
    api.get('/analyses/dates_disponibles/', { params }),
  getBandesEtIndicesParDate: (params = {}) =>
    api.get('/analyses/bandes_et_indices_par_date/', { params }),
}

// Service pour les parcelles
export const parcellesService = {
  getAll: (params = {}) => api.get('/telepac/', { params }),
  getById: (id) => api.get(`/telepac/${id}/`),
  predireCulture: (id, annee, force = false) =>
    api.post(`/telepac/${id}/predire_culture/`, { annee, force }),
}

// Service pour les zones
export const zonesService = {
  getAll: () => api.get('/zones/'),
  getById: (id) => api.get(`/zones/${id}/`),
  create: (data) => api.post('/zones/', data),
  delete: (id) => api.delete(`/zones/${id}/`),
  analyser: (id, annees, force = false) =>
    api.post(`/zones/${id}/analyser/`, { annees, force }),
}

// Service pour les tâches
export const tasksService = {
  getStatus: (taskId) => api.get('/tasks/status/', { params: { task_id: taskId } }),
}

// Service pour les bandes
export const bandesService = {
  getImage: (id) => `/api/bandes/${id}/image/`,
  getHistogram: (id) => api.get(`/bandes/${id}/histogram/`),
}

// Service pour les indices
export const indicesService = {
  getDisponibles: (analyseId, dateDebut) => 
    api.get('/indices/disponibles/', { 
      params: { analyse_id: analyseId, date_debut: dateDebut } 
    }),
  getMetadata: (id) => api.get(`/indices/${id}/metadata/`),
  getImage: (id, indice) => `/api/indices/${id}/image/?indice=${indice}`,
  getHistogram: (id, indice) => api.get(`/indices/${id}/histogram/`, { params: { indice } }),
}

// Fonction utilitaire pour obtenir l'URL d'une bande
export const getBandeUrl = (fichierPath) => {
  if (!fichierPath) return null
  // Le chemin commence par 'bandes_sentinel/', on ajoute /media/ devant
  if (fichierPath.startsWith('/media/')) {
    return fichierPath
  }
  return `/media/${fichierPath}`
}

export default api

