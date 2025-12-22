import React, { useEffect, useState } from 'react'
import './Histogram.css'

const Histogram = ({ bandeId, indiceId, indiceName, displayMode, onFilterChange, selectedDate }) => {
  const [histogramData, setHistogramData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [minFilter, setMinFilter] = useState(null)
  const [maxFilter, setMaxFilter] = useState(null)
  // États temporaires pour les sliders (affichage immédiat, mais pas de callback)
  const [tempMinFilter, setTempMinFilter] = useState(null)
  const [tempMaxFilter, setTempMaxFilter] = useState(null)
  const [isDragging, setIsDragging] = useState(false)
  // Stocker l'identifiant de la bande/indice pour détecter les changements
  const [lastBandeId, setLastBandeId] = useState(null)
  const [lastIndiceId, setLastIndiceId] = useState(null)
  const [lastIndiceName, setLastIndiceName] = useState(null)

  useEffect(() => {
    const loadHistogram = async () => {
      if (!bandeId && !indiceId) {
        setHistogramData(null)
        return
      }

      setLoading(true)
      setError(null)

      try {
        let response
        if (displayMode === 'bandes' && bandeId) {
          const { bandesService } = await import('../services/api')
          response = await bandesService.getHistogram(bandeId)
        } else if (displayMode === 'indices' && indiceId && indiceName) {
          const { indicesService } = await import('../services/api')
          response = await indicesService.getHistogram(indiceId, indiceName)
        } else {
          setHistogramData(null)
          setLoading(false)
          return
        }

        if (response && response.data) {
          setHistogramData(response.data)
          
          // Vérifier si on a changé de bande ou d'indice (pas juste de date)
          const bandeChanged = lastBandeId !== null && lastBandeId !== bandeId
          const indiceChanged = (lastIndiceId !== null && lastIndiceId !== indiceId) || 
                                (lastIndiceName !== null && lastIndiceName !== indiceName)
          
          // Réinitialiser les filtres seulement si on change de bande ou d'indice
          if (bandeChanged || indiceChanged || (lastBandeId === null && lastIndiceId === null)) {
            setMinFilter(null)
            setMaxFilter(null)
            setTempMinFilter(null)
            setTempMaxFilter(null)
            setIsDragging(false)
          } else {
            // Sinon, on garde les filtres (changement de date uniquement)
            // Mais on doit ajuster les filtres si les nouvelles valeurs min/max sont différentes
            const { min: newMin, max: newMax } = response.data
            if (minFilter !== null && (minFilter < newMin || minFilter > newMax)) {
              setMinFilter(null)
            }
            if (maxFilter !== null && (maxFilter < newMin || maxFilter > newMax)) {
              setMaxFilter(null)
            }
          }
          
          // Mettre à jour les identifiants
          setLastBandeId(bandeId)
          setLastIndiceId(indiceId)
          setLastIndiceName(indiceName)
        } else {
          setHistogramData(null)
        }
      } catch (err) {
        console.error('Erreur lors du chargement de l\'histogramme:', err)
        setError('Impossible de charger l\'histogramme')
        setHistogramData(null)
      } finally {
        setLoading(false)
      }
    }

    loadHistogram()
  }, [bandeId, indiceId, indiceName, displayMode, lastBandeId, lastIndiceId, lastIndiceName])

  // Notifier le parent des changements de filtre (doit être avant les retours conditionnels)
  useEffect(() => {
    if (onFilterChange && histogramData && histogramData.histogram && histogramData.histogram.length > 0) {
      const { min, max } = histogramData
      const filterValues = {
        min: minFilter !== null ? minFilter : min,
        max: maxFilter !== null ? maxFilter : max,
        hasFilter: minFilter !== null || maxFilter !== null
      }
      onFilterChange(filterValues)
    }
  }, [minFilter, maxFilter, histogramData, onFilterChange])

  if (loading) {
    return (
      <div className="histogram-container">
        <div className="histogram-loading">Chargement de l'histogramme...</div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="histogram-container">
        <div className="histogram-error">{error}</div>
      </div>
    )
  }

  if (!histogramData || !histogramData.histogram || histogramData.histogram.length === 0) {
    return null
  }

  const { histogram, bins, min, max, mean, std, count } = histogramData

  // Utiliser les valeurs temporaires si on est en train de glisser, sinon les valeurs réelles
  const currentMinFilter = isDragging && tempMinFilter !== null 
    ? tempMinFilter 
    : (minFilter !== null ? minFilter : min)
  const currentMaxFilter = isDragging && tempMaxFilter !== null 
    ? tempMaxFilter 
    : (maxFilter !== null ? maxFilter : max)
  
  // Fonction pour appliquer les filtres (appelée quand on lâche le slider)
  const applyFilters = (newMin, newMax) => {
    setMinFilter(newMin)
    setMaxFilter(newMax)
    setIsDragging(false)
    setTempMinFilter(null)
    setTempMaxFilter(null)
  }

  // Calculer les positions des barres (centres des bins)
  const barPositions = []
  for (let i = 0; i < bins.length - 1; i++) {
    barPositions.push((bins[i] + bins[i + 1]) / 2)
  }

  // Filtrer les barres selon les valeurs min/max
  const filteredHistogram = histogram.map((count, index) => {
    const value = barPositions[index]
    if (value < currentMinFilter || value > currentMaxFilter) {
      return 0 // Masquer les barres hors de la plage
    }
    return count
  })

  // Calculer les statistiques filtrées directement depuis l'histogramme
  let filteredCount = 0
  let filteredSum = 0
  let filteredMin = currentMaxFilter
  let filteredMax = currentMinFilter
  
  histogram.forEach((count, index) => {
    const value = barPositions[index]
    if (value >= currentMinFilter && value <= currentMaxFilter && count > 0) {
      filteredCount += count
      filteredSum += value * count
      if (value < filteredMin) filteredMin = value
      if (value > filteredMax) filteredMax = value
    }
  })

  const filteredMean = filteredCount > 0 ? filteredSum / filteredCount : mean
  
  // Calculer l'écart-type filtré
  let filteredVariance = 0
  if (filteredCount > 0) {
    histogram.forEach((count, index) => {
      const value = barPositions[index]
      if (value >= currentMinFilter && value <= currentMaxFilter && count > 0) {
        filteredVariance += count * Math.pow(value - filteredMean, 2)
      }
    })
    filteredVariance = filteredVariance / filteredCount
  }
  const filteredStd = Math.sqrt(filteredVariance)
  
  // Si aucune donnée filtrée, utiliser les valeurs par défaut
  if (filteredCount === 0) {
    filteredMin = currentMinFilter
    filteredMax = currentMaxFilter
  }

  // Calculer la hauteur maximale pour la normalisation (sur les données filtrées)
  const maxCount = Math.max(...filteredHistogram.filter(c => c > 0), 1)
  const normalizedHistogram = filteredHistogram.map(count => (count / maxCount) * 100)

  // Debug: vérifier que les valeurs sont valides
  if (isNaN(min) || isNaN(max) || min === max) {
    console.warn('Histogram: valeurs min/max invalides', { min, max, histogramData })
  }

  return (
    <div className="histogram-container">
      <div className="histogram-header">
        <h4>Histogramme des valeurs</h4>
        {!isNaN(min) && !isNaN(max) && min !== max && (
          <div className="histogram-filters">
            <div className="histogram-filter-info">
              <div className="histogram-filter-info-item">
                <span className="histogram-filter-label" style={{ color: '#007bff' }}>Min:</span>
                <span className="histogram-filter-value">{currentMinFilter.toFixed(3)}</span>
              </div>
              <div className="histogram-filter-info-item">
                <span className="histogram-filter-label" style={{ color: '#dc3545' }}>Max:</span>
                <span className="histogram-filter-value">{currentMaxFilter.toFixed(3)}</span>
              </div>
              <button
                className="histogram-reset-btn"
                onClick={() => {
                  setMinFilter(null)
                  setMaxFilter(null)
                  setTempMinFilter(null)
                  setTempMaxFilter(null)
                  setIsDragging(false)
                }}
                title="Réinitialiser les filtres"
              >
                Réinitialiser
              </button>
            </div>
            <div className="histogram-filter-hint">
              💡 Glissez les barres bleue (min) et rouge (max) dans l'histogramme pour filtrer
            </div>
          </div>
        )}
        <div className="histogram-stats">
          <span>Min: {filteredMin.toFixed(3)}</span>
          <span>Max: {filteredMax.toFixed(3)}</span>
          <span>Moyenne: {filteredMean.toFixed(3)}</span>
          <span>Écart-type: {filteredStd.toFixed(3)}</span>
          <span>Pixels: {filteredCount.toLocaleString()}</span>
        </div>
      </div>
      <div className="histogram-chart">
        {normalizedHistogram.map((height, index) => {
          const value = barPositions[index]
          const isFiltered = value < currentMinFilter || value > currentMaxFilter
          
          // Appliquer le même dégradé vert-jaune-rouge
          const normalizedValue = (value - min) / (max - min)
          let color
          if (normalizedValue <= 0.5) {
            // Vert → Jaune
            const ratio = normalizedValue / 0.5
            const red = Math.round(ratio * 255)
            const green = 255
            const blue = 0
            color = `rgb(${red}, ${green}, ${blue})`
          } else {
            // Jaune → Rouge
            const ratio = (normalizedValue - 0.5) / 0.5
            const red = 255
            const green = Math.round((1 - ratio) * 255)
            const blue = 0
            color = `rgb(${red}, ${green}, ${blue})`
          }

          return (
            <div
              key={index}
              className={`histogram-bar ${isFiltered ? 'filtered' : ''}`}
              style={{
                height: `${height}%`,
                backgroundColor: color,
                width: `${100 / normalizedHistogram.length}%`,
                opacity: isFiltered ? 0.2 : 1,
              }}
              title={`Valeur: ${value.toFixed(3)}, Fréquence: ${histogram[index]}`}
            />
          )
        })}
        
        {/* Barres de filtre flottantes pour un meilleur contrôle */}
        <div
          className="histogram-filter-handle histogram-filter-handle-min"
          style={{
            position: 'absolute',
            left: `${((currentMinFilter - min) / (max - min)) * 100}%`,
            top: '0',
            bottom: '0',
            width: '4px',
            backgroundColor: '#007bff',
            cursor: 'ew-resize',
            zIndex: 20,
            transform: 'translateX(-50%)',
          }}
          onMouseDown={(e) => {
            e.stopPropagation()
            e.preventDefault()
            setIsDragging(true)
            const chartContainer = e.currentTarget.closest('.histogram-chart')
            if (!chartContainer) return
            
            const handleMouseMove = (moveEvent) => {
              const chartRect = chartContainer.getBoundingClientRect()
              const x = moveEvent.clientX - chartRect.left
              const percentage = Math.max(0, Math.min(100, (x / chartRect.width) * 100))
              const newValue = min + (percentage / 100) * (max - min)
              setTempMinFilter(newValue)
              const currentMax = tempMaxFilter !== null ? tempMaxFilter : (maxFilter !== null ? maxFilter : max)
              if (newValue >= currentMax) {
                setTempMaxFilter(newValue)
              }
            }
            const handleMouseUp = (upEvent) => {
              const chartRect = chartContainer.getBoundingClientRect()
              const x = upEvent.clientX - chartRect.left
              const percentage = Math.max(0, Math.min(100, (x / chartRect.width) * 100))
              const newValue = min + (percentage / 100) * (max - min)
              const currentMax = tempMaxFilter !== null ? tempMaxFilter : (maxFilter !== null ? maxFilter : max)
              const newMax = newValue >= currentMax ? newValue : currentMax
              applyFilters(newValue, newMax)
              document.removeEventListener('mousemove', handleMouseMove)
              document.removeEventListener('mouseup', handleMouseUp)
            }
            document.addEventListener('mousemove', handleMouseMove)
            document.addEventListener('mouseup', handleMouseUp)
          }}
        />
        <div
          className="histogram-filter-handle histogram-filter-handle-max"
          style={{
            position: 'absolute',
            left: `${((currentMaxFilter - min) / (max - min)) * 100}%`,
            top: '0',
            bottom: '0',
            width: '4px',
            backgroundColor: '#dc3545',
            cursor: 'ew-resize',
            zIndex: 20,
            transform: 'translateX(-50%)',
          }}
          onMouseDown={(e) => {
            e.stopPropagation()
            e.preventDefault()
            setIsDragging(true)
            const chartContainer = e.currentTarget.closest('.histogram-chart')
            if (!chartContainer) return
            
            const handleMouseMove = (moveEvent) => {
              const chartRect = chartContainer.getBoundingClientRect()
              const x = moveEvent.clientX - chartRect.left
              const percentage = Math.max(0, Math.min(100, (x / chartRect.width) * 100))
              const newValue = min + (percentage / 100) * (max - min)
              setTempMaxFilter(newValue)
              const currentMin = tempMinFilter !== null ? tempMinFilter : (minFilter !== null ? minFilter : min)
              if (newValue <= currentMin) {
                setTempMinFilter(newValue)
              }
            }
            const handleMouseUp = (upEvent) => {
              const chartRect = chartContainer.getBoundingClientRect()
              const x = upEvent.clientX - chartRect.left
              const percentage = Math.max(0, Math.min(100, (x / chartRect.width) * 100))
              const newValue = min + (percentage / 100) * (max - min)
              const currentMin = tempMinFilter !== null ? tempMinFilter : (minFilter !== null ? minFilter : min)
              const newMin = newValue <= currentMin ? newValue : currentMin
              applyFilters(newMin, newValue)
              document.removeEventListener('mousemove', handleMouseMove)
              document.removeEventListener('mouseup', handleMouseUp)
            }
            document.addEventListener('mousemove', handleMouseMove)
            document.addEventListener('mouseup', handleMouseUp)
          }}
        />
      </div>
      <div className="histogram-axis">
        <span>{currentMinFilter.toFixed(2)}</span>
        <span>{filteredMean.toFixed(2)}</span>
        <span>{currentMaxFilter.toFixed(2)}</span>
      </div>
    </div>
  )
}

export default Histogram

