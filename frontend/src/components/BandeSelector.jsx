import React, { useMemo } from 'react'
import './BandeSelector.css'

const BandeSelector = ({ bandes, selectedBande, onBandeChange, selectedDate }) => {
  // Extraire toutes les bandes disponibles pour la date sélectionnée
  const availableBandes = useMemo(() => {
    if (!bandes || bandes.length === 0 || !selectedDate) return []
    
    // Filtrer les bandes pour la date sélectionnée
    const bandesForDate = bandes.filter(bande => {
      return bande.date_debut === selectedDate
    })
    
    // Extraire les noms de bandes uniques
    const bandesSet = new Set()
    bandesForDate.forEach(bande => {
      if (bande.nom_bande) {
        bandesSet.add(bande.nom_bande)
      }
    })
    
    // Trier les bandes par ordre spectral (B02, B03, B04, B08, B08A, B11, B12)
    const bandOrder = ['B02', 'B03', 'B04', 'B08', 'B08A', 'B11', 'B12']
    return Array.from(bandesSet).sort((a, b) => {
      const indexA = bandOrder.indexOf(a)
      const indexB = bandOrder.indexOf(b)
      if (indexA !== -1 && indexB !== -1) return indexA - indexB
      if (indexA !== -1) return -1
      if (indexB !== -1) return 1
      return a.localeCompare(b)
    })
  }, [bandes, selectedDate])

  // Trouver l'index de la bande actuelle
  const currentIndex = useMemo(() => {
    if (!selectedBande || availableBandes.length === 0) return -1
    return availableBandes.indexOf(selectedBande)
  }, [selectedBande, availableBandes])

  // Navigation vers la bande précédente
  const goToPrevious = () => {
    if (currentIndex > 0) {
      onBandeChange(availableBandes[currentIndex - 1])
    }
  }

  // Navigation vers la bande suivante
  const goToNext = () => {
    if (currentIndex < availableBandes.length - 1) {
      onBandeChange(availableBandes[currentIndex + 1])
    }
  }

  // Obtenir la description de la bande
  const getBandeDescription = (nomBande) => {
    const descriptions = {
      'B02': 'Bleu (490nm)',
      'B03': 'Vert (560nm)',
      'B04': 'Rouge (665nm)',
      'B08': 'NIR (842nm)',
      'B08A': 'NIR étroit (865nm)',
      'B11': 'SWIR1 (1610nm)',
      'B12': 'SWIR2 (2190nm)'
    }
    return descriptions[nomBande] || nomBande
  }

  if (availableBandes.length === 0) {
    return null
  }

  // Initialiser la bande sélectionnée si aucune n'est sélectionnée
  React.useEffect(() => {
    if (availableBandes.length > 0 && !selectedBande) {
      onBandeChange(availableBandes[0])
    }
  }, [availableBandes, selectedBande, onBandeChange])

  return (
    <div className="bande-selector">
      <button
        className="nav-btn prev-btn"
        onClick={goToPrevious}
        disabled={currentIndex <= 0}
        title="Bande précédente"
      >
        ◀
      </button>
      
      <div className="bande-display">
        <span className="bande-label">Bande:</span>
        <span className="bande-value">{selectedBande || availableBandes[0]}</span>
        <span className="bande-description">
          {getBandeDescription(selectedBande || availableBandes[0])}
        </span>
        <span className="bande-count">
          ({currentIndex + 1}/{availableBandes.length})
        </span>
      </div>

      <button
        className="nav-btn next-btn"
        onClick={goToNext}
        disabled={currentIndex >= availableBandes.length - 1}
        title="Bande suivante"
      >
        ▶
      </button>
    </div>
  )
}

export default BandeSelector


