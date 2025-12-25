import React, { useState, useRef, useEffect } from 'react'
import mapboxgl from 'mapbox-gl'
import './AddressSearch.css'

const AddressSearch = ({ map, mapLoaded }) => {
  const [query, setQuery] = useState('')
  const [results, setResults] = useState([])
  const [showResults, setShowResults] = useState(false)
  const [isSearching, setIsSearching] = useState(false)
  const searchTimeoutRef = useRef(null)
  const markerRef = useRef(null)

  // Fonction pour rechercher une adresse avec l'API Geocoding de Mapbox
  const searchAddress = async (searchQuery) => {
    if (!searchQuery || searchQuery.length < 3) {
      setResults([])
      setShowResults(false)
      return
    }

    setIsSearching(true)
    try {
      const accessToken = mapboxgl.accessToken
      const url = `https://api.mapbox.com/geocoding/v5/mapbox.places/${encodeURIComponent(searchQuery)}.json?access_token=${accessToken}&country=fr&limit=5`
      
      const response = await fetch(url)
      const data = await response.json()
      
      if (data.features && data.features.length > 0) {
        setResults(data.features)
        setShowResults(true)
      } else {
        setResults([])
        setShowResults(false)
      }
    } catch (error) {
      console.error('Erreur lors de la recherche d\'adresse:', error)
      setResults([])
      setShowResults(false)
    } finally {
      setIsSearching(false)
    }
  }

  // Recherche avec debounce
  useEffect(() => {
    if (searchTimeoutRef.current) {
      clearTimeout(searchTimeoutRef.current)
    }

    if (query.length >= 3) {
      searchTimeoutRef.current = setTimeout(() => {
        searchAddress(query)
      }, 300)
    } else {
      setResults([])
      setShowResults(false)
    }

    return () => {
      if (searchTimeoutRef.current) {
        clearTimeout(searchTimeoutRef.current)
      }
    }
  }, [query])

  // Fonction pour centrer la carte sur un résultat
  const goToLocation = (feature) => {
    if (!map || !map.current) return

    const [lng, lat] = feature.center
    const coordinates = feature.geometry.coordinates

    // Supprimer le marqueur précédent s'il existe
    if (markerRef.current) {
      markerRef.current.remove()
      markerRef.current = null
    }

    // Ajouter un marqueur à l'emplacement
    markerRef.current = new mapboxgl.Marker({
      color: '#007bff'
    })
      .setLngLat([lng, lat])
      .setPopup(
        new mapboxgl.Popup({ offset: 25 })
          .setHTML(`<strong>${feature.place_name}</strong>`)
      )
      .addTo(map.current)

    // Centrer et zoomer sur l'emplacement
    if (feature.geometry.type === 'Point') {
      map.current.flyTo({
        center: [lng, lat],
        zoom: 14,
        duration: 1500
      })
    } else if (feature.bbox) {
      // Utiliser la bbox si disponible pour un meilleur cadrage
      map.current.fitBounds(feature.bbox, {
        padding: 50,
        duration: 1500
      })
    } else {
      map.current.flyTo({
        center: [lng, lat],
        zoom: 14,
        duration: 1500
      })
    }

    // Ouvrir le popup
    markerRef.current.togglePopup()

    // Fermer les résultats
    setShowResults(false)
    setQuery(feature.place_name)
  }

  // Nettoyer le marqueur quand le composant est démonté
  useEffect(() => {
    return () => {
      if (markerRef.current) {
        markerRef.current.remove()
        markerRef.current = null
      }
    }
  }, [])

  if (!mapLoaded) {
    return null
  }

  return (
    <div className="address-search">
      <div className="address-search-input-container">
        <input
          type="text"
          className="address-search-input"
          placeholder="Rechercher une adresse..."
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onFocus={() => {
            if (results.length > 0) {
              setShowResults(true)
            }
          }}
          onBlur={() => {
            // Délai pour permettre le clic sur un résultat
            setTimeout(() => setShowResults(false), 200)
          }}
        />
        {isSearching && (
          <span className="address-search-spinner">⏳</span>
        )}
        {query && (
          <button
            className="address-search-clear"
            onClick={() => {
              setQuery('')
              setResults([])
              setShowResults(false)
              if (markerRef.current) {
                markerRef.current.remove()
                markerRef.current = null
              }
            }}
            title="Effacer"
          >
            ✕
          </button>
        )}
      </div>

      {showResults && results.length > 0 && (
        <div className="address-search-results">
          {results.map((feature, index) => (
            <div
              key={feature.id || index}
              className="address-search-result-item"
              onClick={() => goToLocation(feature)}
              onMouseDown={(e) => e.preventDefault()} // Empêcher le onBlur de se déclencher
            >
              <div className="address-search-result-name">
                {feature.place_name}
              </div>
              {feature.properties && feature.properties.category && (
                <div className="address-search-result-category">
                  {feature.properties.category}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {showResults && results.length === 0 && query.length >= 3 && !isSearching && (
        <div className="address-search-results">
          <div className="address-search-no-results">
            Aucun résultat trouvé
          </div>
        </div>
      )}
    </div>
  )
}

export default AddressSearch


