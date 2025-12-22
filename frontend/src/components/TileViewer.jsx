import React, { useState, useEffect, useMemo } from 'react'
import { getBandeUrl } from '../services/api'
import './TileViewer.css'

const TileViewer = ({ analyse, onClose }) => {
  const [selectedDate, setSelectedDate] = useState(null)
  const [selectedBande, setSelectedBande] = useState(null)
  const [imageUrl, setImageUrl] = useState(null)
  const [loading, setLoading] = useState(false)

  // Extraire les dates uniques et les bandes disponibles
  const datesAndBandes = useMemo(() => {
    if (!analyse.bandes || analyse.bandes.length === 0) {
      return { dates: [], bandes: [] }
    }

    // Grouper par période (date_debut, date_fin)
    const periods = new Map()
    const bandesSet = new Set()

    analyse.bandes.forEach(bande => {
      const key = `${bande.date_debut}_${bande.date_fin}`
      if (!periods.has(key)) {
        periods.set(key, {
          date_debut: bande.date_debut,
          date_fin: bande.date_fin,
          bandes: []
        })
      }
      periods.get(key).bandes.push(bande)
      bandesSet.add(bande.nom_bande)
    })

    const dates = Array.from(periods.values()).sort((a, b) => 
      new Date(a.date_debut) - new Date(b.date_debut)
    )

    return {
      dates,
      bandes: Array.from(bandesSet).sort()
    }
  }, [analyse.bandes])

  // Sélectionner automatiquement la première date et la première bande
  useEffect(() => {
    if (datesAndBandes.dates.length > 0 && !selectedDate) {
      setSelectedDate(datesAndBandes.dates[0])
    }
  }, [datesAndBandes.dates, selectedDate])

  useEffect(() => {
    if (datesAndBandes.bandes.length > 0 && !selectedBande) {
      setSelectedBande(datesAndBandes.bandes[0])
    }
  }, [datesAndBandes.bandes, selectedBande])

  // Charger l'image de la bande sélectionnée
  useEffect(() => {
    if (!selectedDate || !selectedBande) {
      setImageUrl(null)
      return
    }

    const bande = selectedDate.bandes.find(b => b.nom_bande === selectedBande)
    if (!bande) {
      setImageUrl(null)
      return
    }

    setLoading(true)
    
    // Utiliser l'endpoint API pour servir l'image (convertit TIFF en PNG)
    if (bande.id) {
      // Utiliser l'endpoint API que j'ai créé
      const url = `/api/bandes/${bande.id}/image/`
      setImageUrl(url)
      setLoading(false)
    } else {
      // Si pas d'ID, essayer de récupérer depuis l'API
      fetch(`/api/analyses/${analyse.id}/`)
        .then(res => res.json())
        .then(data => {
          const bandeData = data.bandes?.find(b => 
            b.nom_bande === selectedBande && 
            b.date_debut === selectedDate.date_debut &&
            b.date_fin === selectedDate.date_fin
          )
          
          if (bandeData?.id) {
            // Utiliser l'endpoint API
            setImageUrl(`/api/bandes/${bandeData.id}/image/`)
          } else {
            setImageUrl(null)
          }
        })
        .catch(err => {
          console.error('Erreur lors du chargement de la bande:', err)
          setImageUrl(null)
        })
        .finally(() => {
          setLoading(false)
        })
    }
  }, [selectedDate, selectedBande, analyse])

  if (!analyse.bandes || analyse.bandes.length === 0) {
    return (
      <div className="tile-viewer-overlay">
        <div className="tile-viewer">
          <div className="tile-viewer-header">
            <h2>Tuiles Sentinel - {analyse.parcelle?.code_parcelle || 'N/A'}</h2>
            <button onClick={onClose} className="close-btn">✕</button>
          </div>
          <div className="tile-viewer-content">
            <p>Aucune bande disponible pour cette analyse.</p>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="tile-viewer-overlay">
      <div className="tile-viewer">
        <div className="tile-viewer-header">
          <h2>Tuiles Sentinel - {analyse.parcelle?.code_parcelle || 'N/A'}</h2>
          <button onClick={onClose} className="close-btn">✕</button>
        </div>

        <div className="tile-viewer-content">
          <div className="tile-controls">
            <div className="control-group">
              <label>Période:</label>
              <select
                value={datesAndBandes.dates.indexOf(selectedDate)}
                onChange={(e) => {
                  const idx = parseInt(e.target.value)
                  setSelectedDate(datesAndBandes.dates[idx])
                }}
                className="control-select"
              >
                {datesAndBandes.dates.map((date, idx) => (
                  <option key={idx} value={idx}>
                    {new Date(date.date_debut).toLocaleDateString()} - {new Date(date.date_fin).toLocaleDateString()}
                  </option>
                ))}
              </select>
            </div>

            <div className="control-group">
              <label>Bande spectrale:</label>
              <select
                value={selectedBande || ''}
                onChange={(e) => setSelectedBande(e.target.value)}
                className="control-select"
              >
                {datesAndBandes.bandes.map(bande => (
                  <option key={bande} value={bande}>
                    {bande}
                  </option>
                ))}
              </select>
            </div>

            {selectedDate && (
              <div className="bandes-info">
                <p>
                  <strong>Bandes disponibles pour cette période:</strong>
                </p>
                <div className="bandes-badges">
                  {selectedDate.bandes.map((bande, idx) => (
                    <span
                      key={idx}
                      className={`bande-badge ${bande.nom_bande === selectedBande ? 'active' : ''}`}
                      onClick={() => setSelectedBande(bande.nom_bande)}
                    >
                      {bande.nom_bande}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>

          <div className="tile-image-container">
            {loading && (
              <div className="loading-overlay">
                <p>Chargement de l'image...</p>
              </div>
            )}
            {imageUrl ? (
              <img
                src={imageUrl}
                alt={`Bande ${selectedBande} - ${selectedDate?.date_debut} à ${selectedDate?.date_fin}`}
                className="tile-image"
                onError={(e) => {
                  console.error('Erreur de chargement de l\'image:', imageUrl)
                  if (e.target) {
                    e.target.style.display = 'none'
                  }
                  // Afficher le message d'erreur
                  setImageUrl(null)
                }}
              />
            ) : null}
            {!imageUrl && !loading && (
              <div className="no-image">
                <p>Image non disponible</p>
                <p className="no-image-hint">
                  Le fichier de la bande {selectedBande} pour la période sélectionnée n'est pas accessible.
                  {selectedDate?.bandes.find(b => b.nom_bande === selectedBande)?.id && (
                    <span> ID: {selectedDate.bandes.find(b => b.nom_bande === selectedBande).id}</span>
                  )}
                </p>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

export default TileViewer

