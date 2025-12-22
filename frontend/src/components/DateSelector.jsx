import React, { useState, useMemo } from 'react'
import './DateSelector.css'

const DateSelector = ({ bandes, selectedDate, onDateChange }) => {
  const [showCalendar, setShowCalendar] = useState(false)

  // Extraire toutes les dates uniques des bandes
  const availableDates = useMemo(() => {
    if (!bandes || bandes.length === 0) return []
    
    const datesSet = new Set()
    bandes.forEach(bande => {
      if (bande.date_debut) {
        datesSet.add(bande.date_debut)
      }
    })
    
    // Trier les dates
    return Array.from(datesSet).sort().map(dateStr => new Date(dateStr))
  }, [bandes])

  // Trouver l'index de la date actuelle
  const currentIndex = useMemo(() => {
    if (!selectedDate || availableDates.length === 0) return -1
    const selected = new Date(selectedDate)
    return availableDates.findIndex(d => {
      // Comparer les dates en format YYYY-MM-DD
      const dStr = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
      const selectedStr = selectedDate
      return dStr === selectedStr
    })
  }, [selectedDate, availableDates])

  // Navigation vers la date précédente
  const goToPrevious = () => {
    if (currentIndex > 0) {
      const prevDate = availableDates[currentIndex - 1]
      // Convertir en format YYYY-MM-DD pour correspondre au format des bandes
      const year = prevDate.getFullYear()
      const month = String(prevDate.getMonth() + 1).padStart(2, '0')
      const day = String(prevDate.getDate()).padStart(2, '0')
      onDateChange(`${year}-${month}-${day}`)
    }
  }

  // Navigation vers la date suivante
  const goToNext = () => {
    if (currentIndex < availableDates.length - 1) {
      const nextDate = availableDates[currentIndex + 1]
      // Convertir en format YYYY-MM-DD pour correspondre au format des bandes
      const year = nextDate.getFullYear()
      const month = String(nextDate.getMonth() + 1).padStart(2, '0')
      const day = String(nextDate.getDate()).padStart(2, '0')
      onDateChange(`${year}-${month}-${day}`)
    }
  }

  // Formater la date pour l'affichage
  const formatDate = (dateStr) => {
    if (!dateStr) return 'Aucune date'
    const date = new Date(dateStr)
    return date.toLocaleDateString('fr-FR', { 
      day: '2-digit', 
      month: '2-digit', 
      year: 'numeric' 
    })
  }

  // Utiliser window.console pour forcer l'affichage
  window.console.log('📅 DateSelector render:', {
    bandesLength: bandes?.length || 0,
    availableDatesLength: availableDates.length,
    selectedDate,
    currentIndex,
    bandes: bandes?.slice(0, 2) // Afficher les 2 premières bandes pour debug
  })

  // Toujours afficher le sélecteur, même s'il n'y a pas de dates (pour le débogage)
  if (availableDates.length === 0) {
    return (
      <div className="date-selector" style={{ display: 'flex', visibility: 'visible', opacity: 1, border: '3px solid red' }}>
        <span style={{ color: 'red', fontWeight: 'bold' }}>
          DEBUG: Aucune date disponible (bandes: {bandes?.length || 0})
        </span>
      </div>
    )
  }

  return (
    <div className="date-selector" style={{ display: 'flex', visibility: 'visible', opacity: 1 }}>
      <button
        className="nav-btn prev-btn"
        onClick={goToPrevious}
        disabled={currentIndex <= 0}
        title="Date précédente"
      >
        ◀
      </button>
      
      <div className="date-display" onClick={() => setShowCalendar(!showCalendar)}>
        <span className="date-label">Date:</span>
        <span className="date-value">{formatDate(selectedDate)}</span>
        <span className="date-count">
          ({currentIndex + 1}/{availableDates.length})
        </span>
        <span className="calendar-icon">📅</span>
      </div>

      <button
        className="nav-btn next-btn"
        onClick={goToNext}
        disabled={currentIndex >= availableDates.length - 1}
        title="Date suivante"
      >
        ▶
      </button>

      {showCalendar && (
        <div className="calendar-dropdown">
          <div className="calendar-header">
            <h4>Passages disponibles</h4>
            <button 
              className="close-calendar-btn"
              onClick={() => setShowCalendar(false)}
            >
              ✕
            </button>
          </div>
          <div className="calendar-list">
            {availableDates.map((date, idx) => {
              const dateStr = date.toISOString().split('T')[0]
              const isSelected = selectedDate === dateStr
              
              return (
                <div
                  key={dateStr}
                  className={`calendar-item ${isSelected ? 'selected' : ''}`}
                  onClick={() => {
                    onDateChange(dateStr)
                    setShowCalendar(false)
                  }}
                >
                  <span className="calendar-date">{formatDate(dateStr)}</span>
                  <span className="calendar-index">{idx + 1}</span>
                </div>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}

export default DateSelector

