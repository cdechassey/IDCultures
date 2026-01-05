import React, { useState, useEffect } from 'react'
import MapView from './components/MapView'
import BottomPanel from './components/BottomPanel'
import './App.css'

function App() {
  const [analyses, setAnalyses] = useState([])
  const [parcelles, setParcelles] = useState([])
  const [zones, setZones] = useState([])
  const [selectedAnalyse, setSelectedAnalyse] = useState(null)
  const [selectedParcelle, setSelectedParcelle] = useState(null)
  const [selectedZone, setSelectedZone] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  // Charger les analyses et parcelles au démarrage
  useEffect(() => {
    loadData()
  }, [])

  // Sélectionner la dernière zone par défaut
  useEffect(() => {
    if (zones.length > 0 && !selectedZone) {
      const lastZone = zones[zones.length - 1]
      setSelectedZone(lastZone)
    }
  }, [zones, selectedZone])

  // OPTIMISATION: Désactiver le rafraîchissement automatique pour éviter les boucles infinies
  // Le rafraîchissement se fait maintenant manuellement ou via les endpoints optimisés
  // useEffect(() => {
  //   // Vérifier si une analyse est en cours (zone avec analyses_parcelles mais peu ou pas de bandes)
  //   const hasActiveAnalysis = zones.some(zone => {
  //     if (!zone.analyses_parcelles || zone.analyses_parcelles.length === 0) return false
  //     // Utiliser bandes_count au lieu de bandes.length (les bandes ne sont plus chargées)
  //     return zone.analyses_parcelles.some(a => !a.bandes_count || a.bandes_count < 3)
  //   })
  //
  //   if (hasActiveAnalysis) {
  //     const interval = setInterval(() => {
  //       loadData()
  //     }, 10000) // Rafraîchir toutes les 10 secondes (augmenté pour réduire la charge)
  //
  //     return () => clearInterval(interval)
  //   }
  // }, [zones])

  const loadData = async () => {
    setLoading(true)
    setError(null)
    try {
      // OPTIMISATION: Ne charger que les zones (les analyses et parcelles ne sont plus nécessaires ici)
      // Les analyses et parcelles sont chargées à la demande via les endpoints optimisés
      const [parcellesRes, zonesRes] = await Promise.all([
        fetch('/api/telepac/?limit=1000').then(r => r.json()).catch(() => ({ results: [], data: [] })),
        fetch('/api/zones/?include_bandes=false').then(r => r.json()).catch(() => ({ results: [], data: [] })) // Ne pas charger les bandes
      ])
      
      // Ne plus charger /api/analyses/ (57 Mo !) - les analyses sont dans les zones
      const newParcelles = parcellesRes.results || parcellesRes
      const newZones = zonesRes.results || zonesRes
      
      // Extraire les analyses depuis les zones (plus léger) et ajouter l'ID de zone
      const newAnalyses = newZones.flatMap(zone => 
        (zone.analyses_parcelles || []).map(analyse => ({
          ...analyse,
          zone: zone.id,
          zone_id: zone.id
        }))
      )
      
      setAnalyses(newAnalyses)
      setParcelles(newParcelles)
      setZones(newZones)
      
      // Mettre à jour selectedZone si elle existe (sans les bandes, elles seront chargées à la demande)
      if (selectedZone) {
        const updatedZone = newZones.find(z => z.id === selectedZone.id)
        if (updatedZone) {
          setSelectedZone(updatedZone)
        }
      }
    } catch (err) {
      setError('Erreur lors du chargement des données: ' + err.message)
      console.error(err)
    } finally {
      setLoading(false)
    }
  }

  const handleAnalyseSelect = (analyse) => {
    setSelectedAnalyse(analyse)
    setSelectedParcelle(null)
  }

  const handleParcelleSelect = (parcelle) => {
    setSelectedParcelle(parcelle)
    setSelectedAnalyse(null)
    setSelectedZone(null)
  }

  const handleZoneSelect = (zone) => {
    setSelectedZone(zone)
    setSelectedAnalyse(null)
    setSelectedParcelle(null)
  }

  const handleMLPrediction = async (analyseId) => {
    try {
      setLoading(true)
      const response = await fetch(`/api/analyses/${analyseId}/predire_ml/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ force: false })
      })
      const data = await response.json()
      if (response.ok) {
        // Mettre à jour l'analyse dans la liste
        setAnalyses(prev => prev.map(a => 
          a.id === analyseId ? data.analyse : a
        ))
        if (selectedAnalyse?.id === analyseId) {
          setSelectedAnalyse(data.analyse)
        }
        alert(`Prédiction ML effectuée: ${data.analyse.libelle_culture} (confiance: ${data.analyse.confiance?.toFixed(2) || 'N/A'})`)
      } else {
        alert('Erreur: ' + (data.error || 'Erreur inconnue'))
      }
    } catch (err) {
      alert('Erreur lors de la prédiction ML: ' + err.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="app">
      <MapView
        analyses={analyses}
        parcelles={parcelles}
        zones={zones}
        selectedAnalyse={selectedAnalyse}
        selectedParcelle={selectedParcelle}
        selectedZone={selectedZone}
        onAnalyseSelect={handleAnalyseSelect}
        onParcelleSelect={handleParcelleSelect}
        onZoneSelect={handleZoneSelect}
        onZonesRefresh={loadData}
      />
      <BottomPanel
        zones={zones}
        analyses={analyses}
        parcelles={parcelles}
        selectedAnalyse={selectedAnalyse}
        selectedParcelle={selectedParcelle}
        selectedZone={selectedZone}
        onAnalyseSelect={handleAnalyseSelect}
        onParcelleSelect={handleParcelleSelect}
        onZoneSelect={handleZoneSelect}
        onMLPrediction={handleMLPrediction}
        onZonesRefresh={loadData}
        loading={loading}
        error={error}
      />
    </div>
  )
}

export default App

