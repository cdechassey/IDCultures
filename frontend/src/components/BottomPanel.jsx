import React, { useState } from 'react'
import { zonesService } from '../services/api'
import './BottomPanel.css'

const BottomPanel = ({
  zones,
  analyses,
  parcelles,
  selectedAnalyse,
  selectedParcelle,
  selectedZone,
  onAnalyseSelect,
  onParcelleSelect,
  onZoneSelect,
  onMLPrediction,
  onZonesRefresh,
  loading,
  error
}) => {
  const [activeTab, setActiveTab] = useState('zones')
  const [expandedZones, setExpandedZones] = useState({})
  const [analyzingZones, setAnalyzingZones] = useState({})
  const [deletingZones, setDeletingZones] = useState({})
  const [expandedAnalyses, setExpandedAnalyses] = useState({})

  const toggleZone = (zoneId) => {
    setExpandedZones(prev => ({
      ...prev,
      [zoneId]: !prev[zoneId]
    }))
  }

  // Grouper les analyses et parcelles par zone
  const getAnalysesByZone = (zoneId) => {
    return analyses.filter(a => {
      // Les analyses peuvent avoir zone comme ID numérique ou comme objet avec id
      const analysisZoneId = typeof a.zone === 'object' ? a.zone?.id : a.zone
      return analysisZoneId === zoneId || a.zone_id === zoneId
    })
  }

  const getParcellesByZone = (zoneId) => {
    // Les parcelles sont liées aux analyses, donc on les récupère via les analyses
    const zoneAnalyses = getAnalysesByZone(zoneId)
    const parcelleIds = new Set(zoneAnalyses.map(a => a.parcelle?.id).filter(Boolean))
    return parcelles.filter(p => parcelleIds.has(p.id))
  }

  const handleAnalyzeZone = async (zoneId, e) => {
    e.stopPropagation()
    setAnalyzingZones(prev => ({ ...prev, [zoneId]: true }))
    
    try {
      const response = await fetch(`/api/zones/${zoneId}/analyser/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ 
          annees: [],
          force: false,
          async: true
        })
      })
      
      const data = await response.json()
      if (response.ok) {
        alert(`Analyse lancée pour la zone. ${data.message || ''}`)
        // Rafraîchir après un délai pour laisser le temps à l'analyse de démarrer
        setTimeout(() => {
          if (onZonesRefresh) onZonesRefresh()
        }, 2000)
      } else {
        alert('Erreur: ' + (data.error || 'Erreur inconnue'))
      }
    } catch (err) {
      alert('Erreur lors du lancement de l\'analyse: ' + err.message)
    } finally {
      setAnalyzingZones(prev => ({ ...prev, [zoneId]: false }))
    }
  }

  const handleDeleteZone = async (zoneId, e) => {
    e.stopPropagation()
    
    if (!confirm('Êtes-vous sûr de vouloir supprimer cette zone ? Toutes les analyses associées seront également supprimées.')) {
      return
    }
    
    setDeletingZones(prev => ({ ...prev, [zoneId]: true }))
    
    try {
      const response = await fetch(`/api/zones/${zoneId}/`, {
        method: 'DELETE'
      })
      
      if (response.ok) {
        alert('Zone supprimée avec succès')
        if (onZonesRefresh) onZonesRefresh()
      } else {
        const data = await response.json()
        alert('Erreur: ' + (data.error || 'Erreur inconnue'))
      }
    } catch (err) {
      alert('Erreur lors de la suppression: ' + err.message)
    } finally {
      setDeletingZones(prev => ({ ...prev, [zoneId]: false }))
    }
  }

  const toggleAnalyse = (analyseId) => {
    setExpandedAnalyses(prev => ({
      ...prev,
      [analyseId]: !prev[analyseId]
    }))
  }

  return (
    <div className="bottom-panel">
      <div className="bottom-panel-header">
        <div className="tabs">
          <button
            className={activeTab === 'zones' ? 'active' : ''}
            onClick={() => setActiveTab('zones')}
          >
            Zones ({zones.length})
          </button>
          <button
            className={activeTab === 'analyses' ? 'active' : ''}
            onClick={() => setActiveTab('analyses')}
          >
            Analyses ({analyses.length})
          </button>
          <button
            className={activeTab === 'parcelles' ? 'active' : ''}
            onClick={() => setActiveTab('parcelles')}
          >
            Parcelles ({parcelles.length})
          </button>
        </div>
      </div>

      {error && (
        <div className="error-message">
          {error}
        </div>
      )}

      {activeTab === 'zones' && (
        <div className="zones-container">
        {zones.length === 0 ? (
          <div className="empty-message">
            Aucune zone d'analyse. Dessinez une zone sur la carte pour commencer.
          </div>
        ) : (
          zones.map(zone => {
            const zoneAnalyses = getAnalysesByZone(zone.id)
            const zoneParcelles = getParcellesByZone(zone.id)
            const isExpanded = expandedZones[zone.id]
            const isAnalyzing = analyzingZones[zone.id]
            const isDeleting = deletingZones[zone.id]

            return (
              <div
                key={zone.id}
                className={`zone-card ${selectedZone?.id === zone.id ? 'selected' : ''}`}
                onClick={() => onZoneSelect && onZoneSelect(zone)}
              >
                <div className="zone-card-header">
                  <div className="zone-card-title">
                    <button
                      className="expand-btn"
                      onClick={(e) => {
                        e.stopPropagation()
                        toggleZone(zone.id)
                      }}
                    >
                      {isExpanded ? '▼' : '▶'}
                    </button>
                    <h3>{zone.nom || `Zone ${zone.id}`}</h3>
                  </div>
                  <div className="zone-card-stats">
                    <span>{zoneAnalyses.length} analyse(s)</span>
                    <span>{zoneParcelles.length} parcelle(s)</span>
                  </div>
                  <div className="zone-card-actions">
                    <button
                      className="action-btn analyze-btn"
                      onClick={(e) => handleAnalyzeZone(zone.id, e)}
                      disabled={isAnalyzing || loading}
                      title="Lancer l'analyse de la zone"
                    >
                      {isAnalyzing ? '⏳' : '🔍'} Analyser
                    </button>
                    <button
                      className="action-btn delete-btn"
                      onClick={(e) => handleDeleteZone(zone.id, e)}
                      disabled={isDeleting || loading}
                      title="Supprimer la zone"
                    >
                      {isDeleting ? '⏳' : '🗑️'} Supprimer
                    </button>
                  </div>
                </div>

                {isExpanded && (
                  <div className="zone-card-content">
                    {/* Analyses */}
                    <div className="zone-section">
                      <h4>Analyses ({zoneAnalyses.length})</h4>
                      {zoneAnalyses.length === 0 ? (
                        <p className="empty-section">Aucune analyse pour cette zone</p>
                      ) : (
                        <div className="items-list">
                          {zoneAnalyses.map(analyse => (
                            <div
                              key={analyse.id}
                              className={`item-card ${selectedAnalyse?.id === analyse.id ? 'selected' : ''}`}
                              onClick={(e) => {
                                e.stopPropagation()
                                onAnalyseSelect(analyse)
                              }}
                            >
                              <div className="item-header">
                                <strong>
                                  {analyse.parcelle?.code_parcelle || 'N/A'} - {analyse.annee}
                                </strong>
                                {analyse.confiance && (
                                  <span className="confidence-badge">
                                    {(analyse.confiance * 100).toFixed(1)}%
                                  </span>
                                )}
                              </div>
                              <div className="item-info">
                                <span>Culture: {analyse.libelle_culture || 'Non identifié'}</span>
                                <span>Bandes: {analyse.bandes_count || analyse.bandes?.length || 0}</span>
                              </div>
                              {(analyse.bandes_count >= 3 || (analyse.bandes && analyse.bandes.length >= 3)) && (
                                <button
                                  className="ml-btn-small"
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    onMLPrediction(analyse.id)
                                  }}
                                  disabled={loading}
                                >
                                  🧠 ML
                                </button>
                              )}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    {/* Parcelles */}
                    <div className="zone-section">
                      <h4>Parcelles ({zoneParcelles.length})</h4>
                      {zoneParcelles.length === 0 ? (
                        <p className="empty-section">Aucune parcelle pour cette zone</p>
                      ) : (
                        <div className="items-list">
                          {zoneParcelles.map(parcelle => (
                            <div
                              key={parcelle.id}
                              className={`item-card ${selectedParcelle?.id === parcelle.id ? 'selected' : ''}`}
                              onClick={(e) => {
                                e.stopPropagation()
                                onParcelleSelect(parcelle)
                              }}
                            >
                              <div className="item-header">
                                <strong>{parcelle.code_parcelle}</strong>
                              </div>
                              <div className="item-info">
                                <span>Année: {parcelle.annee}</span>
                                <span>Culture: {parcelle.libelle_culture}</span>
                                <span>Surface: {parcelle.surface?.toFixed(2) || 'N/A'} ha</span>
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )
          })
        )}
        </div>
      )}

      {activeTab === 'analyses' && (
        <div className="analyses-container">
          {analyses.length === 0 ? (
            <div className="empty-message">
              Aucune analyse disponible
            </div>
          ) : (
            <div className="items-list">
              {analyses.map(analyse => (
                <div
                  key={analyse.id}
                  className={`item-card ${selectedAnalyse?.id === analyse.id ? 'selected' : ''}`}
                  onClick={() => onAnalyseSelect && onAnalyseSelect(analyse)}
                >
                  <div className="item-header">
                    <div className="item-title">
                      <button
                        className="expand-btn-small"
                        onClick={(e) => {
                          e.stopPropagation()
                          toggleAnalyse(analyse.id)
                        }}
                      >
                        {expandedAnalyses[analyse.id] ? '▼' : '▶'}
                      </button>
                      <strong>
                        {analyse.parcelle?.code_parcelle || 'N/A'} - {analyse.annee}
                      </strong>
                    </div>
                    {analyse.confiance && (
                      <span className="confidence-badge">
                        {(analyse.confiance * 100).toFixed(1)}%
                      </span>
                    )}
                  </div>
                  <div className="item-info">
                    <span>Culture: {analyse.libelle_culture || 'Non identifié'}</span>
                    <span>Bandes: {analyse.bandes_count || analyse.bandes?.length || 0}</span>
                    {analyse.zone && (
                      <span>Zone: {(() => {
                        const zoneId = typeof analyse.zone === 'object' ? analyse.zone.id : analyse.zone
                        const zone = zones.find(z => z.id === zoneId)
                        return zone ? (zone.nom || `Zone ${zone.id}`) : `Zone ${zoneId}`
                      })()}</span>
                    )}
                  </div>
                  {expandedAnalyses[analyse.id] && (
                    <div className="expanded-content">
                      {(analyse.bandes_count >= 3 || (analyse.bandes && analyse.bandes.length >= 3)) && (
                        <button
                          className="ml-btn-small"
                          onClick={(e) => {
                            e.stopPropagation()
                            onMLPrediction && onMLPrediction(analyse.id)
                          }}
                          disabled={loading}
                        >
                          🧠 Lancer prédiction ML
                        </button>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {activeTab === 'parcelles' && (
        <div className="parcelles-container">
          {parcelles.length === 0 ? (
            <div className="empty-message">
              Aucune parcelle disponible
            </div>
          ) : (
            <div className="items-list">
              {parcelles.map(parcelle => (
                <div
                  key={parcelle.id}
                  className={`item-card ${selectedParcelle?.id === parcelle.id ? 'selected' : ''}`}
                  onClick={() => onParcelleSelect && onParcelleSelect(parcelle)}
                >
                  <div className="item-header">
                    <strong>{parcelle.code_parcelle}</strong>
                  </div>
                  <div className="item-info">
                    <span>Année: {parcelle.annee}</span>
                    <span>Culture: {parcelle.libelle_culture}</span>
                    <span>Surface: {parcelle.surface?.toFixed(2) || 'N/A'} ha</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export default BottomPanel

