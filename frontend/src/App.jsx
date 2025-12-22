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

  // Rafraîchir automatiquement les zones toutes les 5 secondes si une analyse est en cours
  useEffect(() => {
    // Vérifier si une analyse est en cours (zone avec analyses_parcelles mais peu ou pas de bandes)
    const hasActiveAnalysis = zones.some(zone => {
      if (!zone.analyses_parcelles || zone.analyses_parcelles.length === 0) return false
      // Si une analyse a moins de 3 bandes, l'analyse est probablement en cours
      return zone.analyses_parcelles.some(a => !a.bandes || a.bandes.length < 3)
    })

    if (hasActiveAnalysis) {
      const interval = setInterval(() => {
        loadData()
      }, 5000) // Rafraîchir toutes les 5 secondes

      return () => clearInterval(interval)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [zones])

  const loadData = async () => {
    setLoading(true)
    setError(null)
    try {
      const [analysesRes, parcellesRes, zonesRes] = await Promise.all([
        fetch('/api/analyses/').then(r => r.json()),
        fetch('/api/telepac/').then(r => r.json()),
        fetch('/api/zones/').then(r => r.json())
      ])
      const newAnalyses = analysesRes.results || analysesRes
      const newParcelles = parcellesRes.results || parcellesRes
      const newZones = zonesRes.results || zonesRes
      
      setAnalyses(newAnalyses)
      setParcelles(newParcelles)
      setZones(newZones)
      
      // Mettre à jour selectedZone si elle existe pour avoir les nouvelles données (notamment les bandes)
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

