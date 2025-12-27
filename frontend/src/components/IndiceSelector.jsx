import React, { useMemo } from 'react'
import './IndiceSelector.css'

const IndiceSelector = ({ indices, selectedIndice, onIndiceChange, selectedDate }) => {
  // Extraire tous les indices disponibles pour la date sélectionnée
  const availableIndices = useMemo(() => {
    if (!indices || indices.length === 0) {
      console.log('IndiceSelector: Aucun indice fourni', { indices, selectedDate })
      return []
    }
    
    // Note: L'API filtre déjà par date, donc tous les indices sont pour selectedDate
    // Mais on peut quand même vérifier si date_debut existe et correspond
    const indicesForDate = selectedDate 
      ? indices.filter(indice => {
          // Si date_debut existe, vérifier qu'elle correspond
          if (indice.date_debut) {
            // Normaliser les dates pour la comparaison (enlever l'heure si présente)
            const indiceDate = indice.date_debut.split('T')[0]
            const selectedDateOnly = selectedDate.split('T')[0]
            return indiceDate === selectedDateOnly
          }
          // Si pas de date_debut, inclure quand même (pour compatibilité)
          return true
        })
      : indices
    
    console.log('IndiceSelector: indicesForDate', { 
      totalIndices: indices.length, 
      indicesForDate: indicesForDate.length,
      selectedDate 
    })
    
    const indicesSet = new Set()
    indicesForDate.forEach(indice => {
      if (indice.indices_disponibles && Array.isArray(indice.indices_disponibles)) {
        indice.indices_disponibles.forEach(idx => indicesSet.add(idx))
      } else {
        console.warn('IndiceSelector: Indice sans indices_disponibles', indice)
      }
    })
    
    console.log('IndiceSelector: availableIndices', Array.from(indicesSet))
    
    const priorityOrder = ['NDVI', 'EVI', 'SAVI', 'NDRE1', 'NDRE2', 'NDRE3', 'GCI', 'MTCI', 'S2REP']
    return Array.from(indicesSet).sort((a, b) => {
      const indexA = priorityOrder.indexOf(a)
      const indexB = priorityOrder.indexOf(b)
      if (indexA !== -1 && indexB !== -1) return indexA - indexB
      if (indexA !== -1) return -1
      if (indexB !== -1) return 1
      return a.localeCompare(b)
    })
  }, [indices, selectedDate])

  const currentIndex = useMemo(() => {
    if (!selectedIndice || availableIndices.length === 0) return -1
    return availableIndices.indexOf(selectedIndice)
  }, [selectedIndice, availableIndices])

  const goToPrevious = () => {
    if (currentIndex > 0) {
      onIndiceChange(availableIndices[currentIndex - 1])
    }
  }

  const goToNext = () => {
    if (currentIndex < availableIndices.length - 1) {
      onIndiceChange(availableIndices[currentIndex + 1])
    }
  }

  const getIndiceDescription = (nomIndice) => {
    const descriptions = {
      'NDVI': 'Normalized Difference Vegetation Index',
      'EVI': 'Enhanced Vegetation Index',
      'SAVI': 'Soil-Adjusted Vegetation Index',
      'NDRE1': 'Normalized Difference Red Edge 1',
      'NDRE2': 'Normalized Difference Red Edge 2',
      'NDRE3': 'Normalized Difference Red Edge 3',
      'GCI': 'Green Chlorophyll Index',
      'MTCI': 'MERIS Terrestrial Chlorophyll Index',
      'S2REP': 'Sentinel-2 Red Edge Position',
      'BSI': 'Bare Soil Index',
      'NDBI': 'Normalized Difference Built-up Index',
      'NDSI': 'Normalized Difference Snow Index'
    }
    return descriptions[nomIndice] || nomIndice
  }

  if (availableIndices.length === 0) {
    return null
  }

  return (
    <div className="indice-selector">
      <button
        className="nav-btn prev-btn"
        onClick={goToPrevious}
        disabled={currentIndex <= 0}
        title="Indice précédent"
      >
        ◀
      </button>
      
      <div className="indice-display">
        <span className="indice-label">Indice:</span>
        <span className="indice-value">{selectedIndice || availableIndices[0]}</span>
        <span className="indice-description">
          {getIndiceDescription(selectedIndice || availableIndices[0])}
        </span>
        <span className="indice-count">
          ({currentIndex + 1}/{availableIndices.length})
        </span>
      </div>

      <button
        className="nav-btn next-btn"
        onClick={goToNext}
        disabled={currentIndex >= availableIndices.length - 1}
        title="Indice suivant"
      >
        ▶
      </button>
    </div>
  )
}

export default IndiceSelector
