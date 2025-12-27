import React, { useState, useMemo } from 'react'
import CalendarView from './CalendarView'
import './DateSelector.css'

const DateSelector = ({ bandes, selectedDate, onDateChange, availableDatesList }) => {
  const [showCalendar, setShowCalendar] = useState(false)

  // Extraire toutes les dates uniques des bandes ou utiliser availableDatesList
  const availableDates = useMemo(() => {
    // Priorité: utiliser availableDatesList si fourni (depuis l'API optimisée)
    if (availableDatesList && availableDatesList.length > 0) {
      return availableDatesList.map(dateStr => new Date(dateStr))
    }
    
    // Fallback: extraire depuis les bandes (pour compatibilité)
    if (!bandes || bandes.length === 0) return []
    
    const datesSet = new Set()
    bandes.forEach(bande => {
      if (bande.date_debut) {
        datesSet.add(bande.date_debut)
      }
    })
    
    // Trier les dates
    return Array.from(datesSet).sort().map(dateStr => new Date(dateStr))
  }, [bandes, availableDatesList])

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

  // Navigation vers la date précédente (cyclique)
  const goToPrevious = () => {
    if (availableDates.length === 0) return
    
    let newIndex
    if (currentIndex <= 0) {
      // Si on est à la première date, aller à la dernière
      newIndex = availableDates.length - 1
    } else {
      newIndex = currentIndex - 1
    }
    
    const prevDate = availableDates[newIndex]
    const year = prevDate.getFullYear()
    const month = String(prevDate.getMonth() + 1).padStart(2, '0')
    const day = String(prevDate.getDate()).padStart(2, '0')
    onDateChange(`${year}-${month}-${day}`)
  }

  // Navigation vers la date suivante (cyclique)
  const goToNext = () => {
    if (availableDates.length === 0) return
    
    let newIndex
    if (currentIndex >= availableDates.length - 1) {
      // Si on est à la dernière date, aller à la première
      newIndex = 0
    } else {
      newIndex = currentIndex + 1
    }
    
    const nextDate = availableDates[newIndex]
    const year = nextDate.getFullYear()
    const month = String(nextDate.getMonth() + 1).padStart(2, '0')
    const day = String(nextDate.getDate()).padStart(2, '0')
    onDateChange(`${year}-${month}-${day}`)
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

  // Logs désactivés pour la performance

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
        title={currentIndex <= 0 ? "Aller à la dernière date" : "Date précédente"}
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
        title={currentIndex >= availableDates.length - 1 ? "Aller à la première date" : "Date suivante"}
      >
        ▶
      </button>

      {showCalendar && (
        <CalendarView
          availableDates={availableDates}
          selectedDate={selectedDate}
          onDateSelect={(dateStr) => {
            onDateChange(dateStr)
            setShowCalendar(false)
          }}
          onClose={() => setShowCalendar(false)}
        />
      )}
    </div>
  )
}

export default DateSelector

