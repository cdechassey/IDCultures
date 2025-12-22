import React, { useState } from 'react'
import './Sidebar.css'

const Sidebar = ({
  analyses,
  parcelles,
  selectedAnalyse,
  selectedParcelle,
  onAnalyseSelect,
  onParcelleSelect,
  onMLPrediction,
  loading,
  error,
  onRefresh
}) => {
  const [activeTab, setActiveTab] = useState('analyses')
  const [expandedItems, setExpandedItems] = useState({})

  const toggleExpand = (id) => {
    setExpandedItems(prev => ({
      ...prev,
      [id]: !prev[id]
    }))
  }

  return (
    <div className="sidebar">
      <div className="sidebar-header">
        <h1>IDCultures</h1>
        <button onClick={onRefresh} disabled={loading} className="refresh-btn">
          {loading ? '⏳' : '🔄'} Actualiser
        </button>
      </div>

      {error && (
        <div className="error-message">
          {error}
        </div>
      )}

      <div className="tabs">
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

      <div className="sidebar-content">
        {activeTab === 'analyses' && (
          <div className="list-container">
            {analyses.length === 0 ? (
              <p className="empty-message">Aucune analyse disponible</p>
            ) : (
              analyses.map(analyse => (
                <div
                  key={analyse.id}
                  className={`list-item ${selectedAnalyse?.id === analyse.id ? 'selected' : ''}`}
                  onClick={() => onAnalyseSelect(analyse)}
                >
                  <div className="list-item-header">
                    <h3>
                      {analyse.parcelle?.code_parcelle || 'N/A'} - {analyse.annee}
                    </h3>
                    <button
                      onClick={(e) => {
                        e.stopPropagation()
                        toggleExpand(analyse.id)
                      }}
                      className="expand-btn"
                    >
                      {expandedItems[analyse.id] ? '▼' : '▶'}
                    </button>
                  </div>
                  
                  <div className="list-item-info">
                    <p><strong>Culture:</strong> {analyse.libelle_culture || 'Non identifié'}</p>
                    {analyse.confiance && (
                      <p><strong>Confiance:</strong> {(analyse.confiance * 100).toFixed(1)}%</p>
                    )}
                    <p><strong>Bandes:</strong> {analyse.bandes?.length || 0}</p>
                  </div>

                  {expandedItems[analyse.id] && (
                    <div className="expanded-content">
                      {analyse.bandes && analyse.bandes.length > 0 && (
                        <div className="bandes-list">
                          <h4>Bandes disponibles:</h4>
                          {analyse.bandes.map((bande, idx) => (
                            <div key={idx} className="bande-item">
                              <span>{bande.nom_bande}</span>
                              <span className="bande-date">
                                {new Date(bande.date_debut).toLocaleDateString()} - {new Date(bande.date_fin).toLocaleDateString()}
                              </span>
                            </div>
                          ))}
                        </div>
                      )}
                      
                      {analyse.bandes && analyse.bandes.length >= 3 && (
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            onMLPrediction(analyse.id)
                          }}
                          className="ml-btn"
                          disabled={loading}
                        >
                          🧠 Lancer prédiction ML
                        </button>
                      )}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        )}

        {activeTab === 'parcelles' && (
          <div className="list-container">
            {parcelles.length === 0 ? (
              <p className="empty-message">Aucune parcelle disponible</p>
            ) : (
              parcelles.map(parcelle => (
                <div
                  key={parcelle.id}
                  className={`list-item ${selectedParcelle?.id === parcelle.id ? 'selected' : ''}`}
                  onClick={() => onParcelleSelect(parcelle)}
                >
                  <div className="list-item-header">
                    <h3>{parcelle.code_parcelle}</h3>
                  </div>
                  <div className="list-item-info">
                    <p><strong>Année:</strong> {parcelle.annee}</p>
                    <p><strong>Culture:</strong> {parcelle.libelle_culture}</p>
                    <p><strong>Surface:</strong> {parcelle.surface?.toFixed(2) || 'N/A'} ha</p>
                  </div>
                </div>
              ))
            )}
          </div>
        )}
      </div>

      {selectedAnalyse && (
        <div className="selected-details">
          <h3>Analyse sélectionnée</h3>
          <p><strong>Parcelle:</strong> {selectedAnalyse.parcelle?.code_parcelle || 'N/A'}</p>
          <p><strong>Année:</strong> {selectedAnalyse.annee}</p>
          <p><strong>Culture:</strong> {selectedAnalyse.libelle_culture || 'Non identifié'}</p>
          {selectedAnalyse.confiance && (
            <p><strong>Confiance:</strong> {(selectedAnalyse.confiance * 100).toFixed(1)}%</p>
          )}
        </div>
      )}
    </div>
  )
}

export default Sidebar

