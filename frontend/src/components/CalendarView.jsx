import React, { useState, useMemo } from 'react'
import './CalendarView.css'

// Fonction utilitaire pour formater une date
const formatDate = (dateStr) => {
  if (!dateStr) return ''
  const date = new Date(dateStr)
  return date.toLocaleDateString('fr-FR', { 
    day: '2-digit', 
    month: '2-digit', 
    year: 'numeric' 
  })
}

const CalendarView = ({ availableDates, selectedDate, onDateSelect, onClose }) => {
  const [currentMonth, setCurrentMonth] = useState(() => {
    // Commencer au mois de la date sélectionnée ou du premier jour disponible
    const dateToUse = selectedDate ? new Date(selectedDate) : (availableDates[0] || new Date())
    return new Date(dateToUse.getFullYear(), dateToUse.getMonth(), 1)
  })

  // Convertir les dates disponibles en Set pour recherche rapide
  const availableDatesSet = useMemo(() => {
    const set = new Set()
    availableDates.forEach(date => {
      const dateStr = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
      set.add(dateStr)
    })
    return set
  }, [availableDates])

  // Obtenir les jours du mois
  const daysInMonth = useMemo(() => {
    const year = currentMonth.getFullYear()
    const month = currentMonth.getMonth()
    const firstDay = new Date(year, month, 1)
    const lastDay = new Date(year, month + 1, 0)
    const daysInMonth = lastDay.getDate()
    const startingDayOfWeek = firstDay.getDay() // 0 = Dimanche, 1 = Lundi, etc.

    const days = []
    
    // Ajouter les jours du mois précédent pour compléter la première semaine
    // En France, la semaine commence le lundi
    // startingDayOfWeek est maintenant 0 = Lundi, 1 = Mardi, etc.
    const prevMonth = new Date(year, month, 0) // Dernier jour du mois précédent
    const daysInPrevMonth = prevMonth.getDate()
    const prevMonthNum = month === 0 ? 12 : month
    const prevYear = month === 0 ? year - 1 : year
    
    for (let i = startingDayOfWeek - 1; i >= 0; i--) {
      const dayNum = daysInPrevMonth - i
      const dayDate = new Date(prevYear, prevMonthNum - 1, dayNum)
      const dateStr = `${prevYear}-${String(prevMonthNum).padStart(2, '0')}-${String(dayNum).padStart(2, '0')}`
      days.push({
        date: dayDate,
        isCurrentMonth: false,
        isAvailable: availableDatesSet.has(dateStr),
        dateStr: availableDatesSet.has(dateStr) ? dateStr : null
      })
    }

    // Ajouter les jours du mois actuel
    for (let day = 1; day <= daysInMonth; day++) {
      const date = new Date(year, month, day)
      const dateStr = `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`
      days.push({
        date,
        isCurrentMonth: true,
        isAvailable: availableDatesSet.has(dateStr),
        dateStr
      })
    }

    // Ajouter les jours du mois suivant pour compléter la dernière semaine
    const remainingDays = 42 - days.length // 6 semaines * 7 jours
    const nextMonthNum = month + 2 > 12 ? 1 : month + 2
    const nextYear = month + 2 > 12 ? year + 1 : year
    
    for (let day = 1; day <= remainingDays; day++) {
      const dayDate = new Date(nextYear, nextMonthNum - 1, day)
      const dateStr = `${nextYear}-${String(nextMonthNum).padStart(2, '0')}-${String(day).padStart(2, '0')}`
      days.push({
        date: dayDate,
        isCurrentMonth: false,
        isAvailable: availableDatesSet.has(dateStr),
        dateStr: availableDatesSet.has(dateStr) ? dateStr : null
      })
    }

    return days
  }, [currentMonth, availableDatesSet])

  const monthNames = ['Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin', 
                      'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre']
  // Semaine commence le lundi en France
  const dayNames = ['Lun', 'Mar', 'Mer', 'Jeu', 'Ven', 'Sam', 'Dim']

  const goToPreviousMonth = () => {
    setCurrentMonth(new Date(currentMonth.getFullYear(), currentMonth.getMonth() - 1, 1))
  }

  const goToNextMonth = () => {
    setCurrentMonth(new Date(currentMonth.getFullYear(), currentMonth.getMonth() + 1, 1))
  }

  const goToToday = () => {
    const today = new Date()
    setCurrentMonth(new Date(today.getFullYear(), today.getMonth(), 1))
  }

  // Trouver le mois de la date sélectionnée
  const goToSelectedDate = () => {
    if (selectedDate) {
      const date = new Date(selectedDate)
      setCurrentMonth(new Date(date.getFullYear(), date.getMonth(), 1))
    }
  }

  const handleDayClick = (day) => {
    if (day.isAvailable && day.dateStr) {
      onDateSelect(day.dateStr)
    }
  }

  const isSelected = (day) => {
    if (!day.dateStr || !selectedDate) return false
    return day.dateStr === selectedDate
  }

  return (
    <div className="calendar-view">
      <div className="calendar-header">
        <div className="calendar-nav">
          <button onClick={goToPreviousMonth} className="month-nav-btn" title="Mois précédent">
            ◀
          </button>
          <div className="calendar-month-year">
            <span className="calendar-month">{monthNames[currentMonth.getMonth()]}</span>
            <span className="calendar-year">{currentMonth.getFullYear()}</span>
          </div>
          <button onClick={goToNextMonth} className="month-nav-btn" title="Mois suivant">
            ▶
          </button>
        </div>
        <div className="calendar-actions">
          <button onClick={goToToday} className="today-btn" title="Aujourd'hui">
            Aujourd'hui
          </button>
          {selectedDate && (
            <button onClick={goToSelectedDate} className="selected-btn" title="Aller à la date sélectionnée">
              Date sélectionnée
            </button>
          )}
          <button onClick={onClose} className="close-calendar-btn" title="Fermer">
            ✕
          </button>
        </div>
      </div>

      <div className="calendar-grid">
        {/* En-têtes des jours */}
        {dayNames.map(dayName => (
          <div key={dayName} className="calendar-day-header">
            {dayName}
          </div>
        ))}

        {/* Jours du calendrier */}
        {daysInMonth.map((day, index) => {
          const dayNumber = day.date.getDate()
          const isSelectedDay = isSelected(day)
          
          return (
            <div
              key={`${day.date.getTime()}-${index}`}
              className={`calendar-day ${day.isCurrentMonth ? 'current-month' : 'other-month'} ${day.isAvailable ? 'available' : ''} ${isSelectedDay ? 'selected' : ''}`}
              onClick={() => handleDayClick(day)}
              title={day.isAvailable ? formatDate(day.dateStr) : 'Date non disponible'}
            >
              <span className="day-number">{dayNumber}</span>
              {day.isAvailable && (
                <span className="available-indicator">●</span>
              )}
            </div>
          )
        })}
      </div>

      <div className="calendar-legend">
        <div className="legend-item">
          <span className="legend-dot available"></span>
          <span>Date disponible</span>
        </div>
        <div className="legend-item">
          <span className="legend-dot selected"></span>
          <span>Date sélectionnée</span>
        </div>
      </div>
    </div>
  )
}

export default CalendarView

