import React, { useEffect, useRef, useState, useMemo } from 'react'
import mapboxgl from 'mapbox-gl'
import MapboxDraw from '@mapbox/mapbox-gl-draw'
import 'mapbox-gl/dist/mapbox-gl.css'
import '@mapbox/mapbox-gl-draw/dist/mapbox-gl-draw.css'
import TileViewer from './TileViewer'
import DateSelector from './DateSelector'
import BandeSelector from './BandeSelector'
import IndiceSelector from './IndiceSelector'
import AddressSearch from './AddressSearch'
import { zonesService, indicesService, bandesService } from '../services/api'
import Histogram from './Histogram'
import './MapView.css'

// Note: Vous devrez définir votre clé API Mapbox dans une variable d'environnement
// Pour Docker: définissez VITE_MAPBOX_TOKEN dans votre .env à la racine du projet
// Pour le développement: créez un fichier .env dans le dossier frontend avec: VITE_MAPBOX_TOKEN=votre_cle
const MAPBOX_TOKEN = import.meta.env.VITE_MAPBOX_TOKEN

if (!MAPBOX_TOKEN) {
  console.error('❌ ERREUR: Clé API Mapbox non configurée!')
  console.error('📝 Pour corriger:')
  console.error('   1. Obtenez une clé sur https://www.mapbox.com/')
  console.error('   2. Ajoutez VITE_MAPBOX_TOKEN=votre_cle dans un fichier .env à la racine du projet')
  console.error('   3. Reconstruisez: docker compose build frontend')
} else {
  mapboxgl.accessToken = MAPBOX_TOKEN
}

const MapView = ({
  analyses,
  parcelles,
  zones = [],
  selectedAnalyse,
  selectedParcelle,
  selectedZone,
  onAnalyseSelect,
  onParcelleSelect,
  onZoneSelect,
  onZonesRefresh
}) => {
  const mapContainer = useRef(null)
  const map = useRef(null)
  const draw = useRef(null)
  const [mapLoaded, setMapLoaded] = useState(false)
  const [styleLoaded, setStyleLoaded] = useState(false)
  const [showTileViewer, setShowTileViewer] = useState(false)
  const [zoneDrawing, setZoneDrawing] = useState(false)
  const [draftZone, setDraftZone] = useState(null)
  const [zoneName, setZoneName] = useState('')
  const [savingZone, setSavingZone] = useState(false)
  const [zoneError, setZoneError] = useState(null)
  const [selectedDate, setSelectedDate] = useState(null)
  const [selectedBande, setSelectedBande] = useState(null)
  const [selectedIndice, setSelectedIndice] = useState(null)
  const [displayMode, setDisplayMode] = useState('bandes') // 'bandes' ou 'indices'
  const [indicesData, setIndicesData] = useState([])
  const [histogramFilters, setHistogramFilters] = useState({ min: null, max: null, hasFilter: false })

  // Fonction utilitaire pour déplacer les couches de parcelles au-dessus de toutes les tuiles
  const moveParcellesAboveTiles = () => {
    if (!map.current) return
    
    // Trouver toutes les couches de tuiles (bandes et indices)
    const allLayers = map.current.getStyle().layers || []
    const tileLayerIds = allLayers
      .filter(layer => layer.id.startsWith('tile-layer-') || layer.id.startsWith('indice-layer-'))
      .map(layer => layer.id)
    
    // Si des tuiles existent, déplacer les parcelles au-dessus de la dernière tuile
    if (tileLayerIds.length > 0) {
      const lastTileLayerId = tileLayerIds[tileLayerIds.length - 1]
      try {
        if (map.current.getLayer('parcelles-outline')) {
          map.current.moveLayer('parcelles-outline', lastTileLayerId)
        }
        if (map.current.getLayer('parcelles-layer')) {
          map.current.moveLayer('parcelles-layer', 'parcelles-outline')
        }
      } catch (err) {
        // Ignorer les erreurs si les couches n'existent pas encore
      }
    }
  }

  // Récupérer toutes les analyses de la zone sélectionnée
  // Priorité: utiliser les analyses depuis selectedZone.analyses_parcelles si disponible
  // Sinon, fallback sur la liste globale analyses filtrée par zone
  const zoneAnalyses = useMemo(() => {
    if (!selectedZone) return []
    
    // Si la zone a des analyses_parcelles (depuis /api/zones/), les utiliser
    if (selectedZone.analyses_parcelles && Array.isArray(selectedZone.analyses_parcelles)) {
      return selectedZone.analyses_parcelles
    }
    
    // Sinon, utiliser la liste globale analyses filtrée par zone
    if (!analyses || analyses.length === 0) return []
    
    const zoneId = typeof selectedZone === 'object' ? selectedZone.id : selectedZone
    return analyses.filter(a => {
      const analysisZoneId = typeof a.zone === 'object' ? a.zone?.id : a.zone
      return analysisZoneId === zoneId || a.zone_id === zoneId
    })
  }, [selectedZone, analyses])

  // Extraire les dates disponibles des bandes (uniquement pour les zones sélectionnées)
  const availableDates = useMemo(() => {
    // Utiliser uniquement les analyses de la zone sélectionnée
    if (!selectedZone || zoneAnalyses.length === 0) return []
    
    const datesSet = new Set()
    zoneAnalyses.forEach(analyse => {
      if (analyse.bandes && analyse.bandes.length > 0) {
        analyse.bandes.forEach(bande => {
          if (bande.date_debut) {
            datesSet.add(bande.date_debut)
          }
        })
      }
    })
    
    return Array.from(datesSet).sort()
  }, [selectedZone, zoneAnalyses])

  // Charger les indices disponibles pour les analyses de la zone
  useEffect(() => {
    const loadIndices = async () => {
      if (!selectedZone || zoneAnalyses.length === 0) {
        setIndicesData([])
        return
      }
      
      // Si pas de date sélectionnée, charger pour toutes les dates disponibles
      if (!selectedDate) {
        setIndicesData([])
        return
      }
      
      try {
        window.console.log(`🔍 Chargement des indices pour ${zoneAnalyses.length} analyse(s), date: ${selectedDate}`)
        
        // Récupérer les indices pour toutes les analyses de la zone
        const indicesPromises = zoneAnalyses.map(async (analyse) => {
          try {
            const response = await indicesService.getDisponibles(analyse.id, selectedDate)
            if (response.data && response.data.indices) {
              window.console.log(`✅ Indices trouvés pour analyse ${analyse.id}:`, response.data.indices.length)
              return response.data.indices.map(indice => ({
                ...indice,
                analyse_id: analyse.id,
                parcelle_code: analyse.parcelle?.code_parcelle || 'N/A'
              }))
            } else {
              window.console.log(`⚠️ Aucun indice dans la réponse pour analyse ${analyse.id}`)
            }
            return []
          } catch (err) {
            window.console.warn(`⚠️ Erreur lors du chargement des indices pour l'analyse ${analyse.id}:`, err)
            return []
          }
        })
        
        const allIndices = await Promise.all(indicesPromises)
        const flattenedIndices = allIndices.flat()
        setIndicesData(flattenedIndices)
        
        // Initialiser l'indice sélectionné si aucun n'est sélectionné et qu'il y a des indices disponibles
        if (flattenedIndices.length > 0 && !selectedIndice) {
          const indicesForDate = flattenedIndices.filter(indice => {
            return indice.date_debut === selectedDate
          })
          
          if (indicesForDate.length > 0) {
            const indicesSet = new Set()
            indicesForDate.forEach(indice => {
              if (indice.indices_disponibles && Array.isArray(indice.indices_disponibles)) {
                indice.indices_disponibles.forEach(idx => indicesSet.add(idx))
              }
            })
            
            const priorityOrder = ['NDVI', 'EVI', 'SAVI', 'NDRE1', 'NDRE2', 'NDRE3', 'GCI', 'MTCI', 'S2REP']
            const sortedIndices = Array.from(indicesSet).sort((a, b) => {
              const indexA = priorityOrder.indexOf(a)
              const indexB = priorityOrder.indexOf(b)
              if (indexA !== -1 && indexB !== -1) return indexA - indexB
              if (indexA !== -1) return -1
              if (indexB !== -1) return 1
              return a.localeCompare(b)
            })
            
            if (sortedIndices.length > 0) {
              setSelectedIndice(sortedIndices[0])
            }
          }
        }
        
        window.console.log(`📊 ${flattenedIndices.length} indice(s) chargé(s) pour la date ${selectedDate}`, flattenedIndices)
      } catch (err) {
        window.console.error('❌ Erreur lors du chargement des indices:', err)
        setIndicesData([])
      }
    }
    
    loadIndices()
  }, [selectedZone, selectedDate, zoneAnalyses])

  // Initialiser la date sélectionnée à la première date disponible
  useEffect(() => {
    if (availableDates.length > 0) {
      // Si la date actuelle n'est pas dans les dates disponibles, réinitialiser
      if (!selectedDate || !availableDates.includes(selectedDate)) {
        setSelectedDate(availableDates[0])
      }
    } else {
      setSelectedDate(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [availableDates])

  // Fonction pour initialiser la carte sur Fresnoy le Luat
  const initializeMapToFresnoyLeLuat = async () => {
    if (!MAPBOX_TOKEN) return { center: [2.0, 49.2], zoom: 13 }

    try {
      // Rechercher les coordonnées de Fresnoy le Luat via l'API Geocoding
      const url = `https://api.mapbox.com/geocoding/v5/mapbox.places/Fresnoy le Luat.json?access_token=${MAPBOX_TOKEN}&country=fr&limit=1`
      const response = await fetch(url)
      const data = await response.json()
      
      if (data.features && data.features.length > 0) {
        const [lng, lat] = data.features[0].center
        return { center: [lng, lat], zoom: 13 }
      }
    } catch (error) {
      console.warn('Erreur lors de la recherche de Fresnoy le Luat, utilisation des coordonnées par défaut:', error)
    }
    
    // Coordonnées par défaut pour Fresnoy le Luat (Oise, France)
    return { center: [2.0, 49.2], zoom: 13 }
  }

  // Initialiser la carte
  useEffect(() => {
    if (map.current || !MAPBOX_TOKEN) return // La carte est déjà initialisée ou pas de token

    const initMap = async () => {
      try {
        const initialLocation = await initializeMapToFresnoyLeLuat()
        
        map.current = new mapboxgl.Map({
          container: mapContainer.current,
          style: 'mapbox://styles/mapbox/satellite-v9',
          center: initialLocation.center,
          zoom: initialLocation.zoom
        })

        map.current.on('load', () => {
          setMapLoaded(true)
          // Vérifier si le style est déjà chargé
          if (map.current.isStyleLoaded()) {
            setStyleLoaded(true)
          }
        })
        
        // Écouter aussi l'événement style.load pour s'assurer que le style est chargé
        map.current.on('style.load', () => {
          setStyleLoaded(true)
        })

        map.current.on('error', (e) => {
          console.error('Erreur Mapbox:', e)
          setMapLoaded(false)
        })
      } catch (error) {
        console.error('Erreur lors de l\'initialisation de la carte:', error)
      }
    }

    initMap()

    return () => {
      if (map.current) {
        map.current.remove()
        map.current = null
        setMapLoaded(false)
        setStyleLoaded(false)
      }
    }
  }, [])

  // Initialiser Mapbox Draw
  useEffect(() => {
    if (!map.current || !mapLoaded || draw.current) return

    draw.current = new MapboxDraw({
      displayControlsDefault: false,
      controls: {
        polygon: true,
        trash: true
      }
    })
    map.current.addControl(draw.current, 'top-left')

    const handleDrawCreate = (e) => {
      const features = draw.current.getAll()
      if (features?.features?.length) {
        const lastFeature = features.features[features.features.length - 1]
        setDraftZone(lastFeature.geometry)
        setZoneError(null)
      }
    }

    const handleDrawUpdate = handleDrawCreate

    const handleDrawDelete = () => {
      setDraftZone(null)
    }

    map.current.on('draw.create', handleDrawCreate)
    map.current.on('draw.update', handleDrawUpdate)
    map.current.on('draw.delete', handleDrawDelete)

    return () => {
      if (map.current && draw.current) {
        map.current.off('draw.create', handleDrawCreate)
        map.current.off('draw.update', handleDrawUpdate)
        map.current.off('draw.delete', handleDrawDelete)
        map.current.removeControl(draw.current)
        draw.current = null
      }
    }
  }, [mapLoaded])

  // Ajouter les parcelles sur la carte
  useEffect(() => {
    if (!map.current || !mapLoaded || !styleLoaded) return
    
    // Vérifier une dernière fois que le style est vraiment chargé
    if (!map.current.isStyleLoaded()) {
      return
    }

    // Supprimer les sources et layers existants
    if (map.current.getLayer('parcelles-layer')) {
      map.current.removeLayer('parcelles-layer')
    }
    if (map.current.getLayer('parcelles-outline')) {
      map.current.removeLayer('parcelles-outline')
    }
    if (map.current.getSource('parcelles-source')) {
      map.current.removeSource('parcelles-source')
    }

    if (parcelles.length > 0) {
      const features = parcelles
        .filter(p => p.geometry)
        .map(parcelle => ({
          type: 'Feature',
          geometry: parcelle.geometry,
          properties: {
            id: parcelle.id,
            code_parcelle: parcelle.code_parcelle,
            annee: parcelle.annee,
            libelle_culture: parcelle.libelle_culture,
            surface: parcelle.surface
          }
        }))

      map.current.addSource('parcelles-source', {
        type: 'geojson',
        data: {
          type: 'FeatureCollection',
          features
        }
      })

      // Préparer l'ID de la parcelle sélectionnée (null si aucune sélection)
      const selectedParcelleId = selectedParcelle?.id ?? null
      
      // Si des tuiles sont affichées (selectedDate défini), rendre le fond transparent
      // Sinon, garder l'opacité normale pour voir les parcelles
      const fillOpacity = selectedDate ? 0 : 0.5

      map.current.addLayer({
        id: 'parcelles-layer',
        type: 'fill',
        source: 'parcelles-source',
        paint: {
          'fill-color': [
            'case',
            ['==', ['get', 'id'], selectedParcelleId],
            '#ff0000',
            '#00ff00'
          ],
          'fill-opacity': fillOpacity,
          'fill-outline-color': '#000000'
        }
      })

      // Ajouter une couche de bordure séparée pour être toujours au-dessus des tuiles
      if (map.current.getLayer('parcelles-outline')) {
        map.current.removeLayer('parcelles-outline')
      }
      
      map.current.addLayer({
        id: 'parcelles-outline',
        type: 'line',
        source: 'parcelles-source',
        paint: {
          'line-color': [
            'case',
            ['==', ['get', 'id'], selectedParcelleId],
            '#ff0000',
            '#000000'
          ],
          'line-width': 2,
          'line-opacity': 1
        }
      })

      const handleParcelleClick = (e) => {
        const props = e.features[0].properties
        const parcelle = parcelles.find(p => p.id === props.id)
        if (parcelle) {
          onParcelleSelect(parcelle)
          
          // Zoomer sur la parcelle
          const geometry = parcelle.geometry
          if (geometry && geometry.type === 'Polygon' && geometry.coordinates) {
            const coords = geometry.coordinates[0]
            const bounds = coords.reduce((bounds, coord) => {
              return bounds.extend(coord)
            }, new mapboxgl.LngLatBounds(coords[0], coords[0]))
            
            map.current.fitBounds(bounds, {
              padding: 50,
              duration: 1000
            })
          }
          
          new mapboxgl.Popup()
            .setLngLat(e.lngLat)
            .setHTML(`
              <h3>${props.code_parcelle}</h3>
              <p><strong>Année:</strong> ${props.annee}</p>
              <p><strong>Culture:</strong> ${props.libelle_culture}</p>
              <p><strong>Surface:</strong> ${props.surface?.toFixed(2) || 'N/A'} ha</p>
            `)
            .addTo(map.current)
        }
      }

      const handleMouseEnter = () => {
        map.current.getCanvas().style.cursor = 'pointer'
      }

      const handleMouseLeave = () => {
        map.current.getCanvas().style.cursor = ''
      }

      // Déplacer les parcelles au-dessus des tuiles après ajout
      moveParcellesAboveTiles()

      // Ajouter les popups (sur les deux couches)
      map.current.on('click', 'parcelles-layer', handleParcelleClick)
      map.current.on('click', 'parcelles-outline', handleParcelleClick)

      // Changer le curseur au survol (sur les deux couches)
      map.current.on('mouseenter', 'parcelles-layer', handleMouseEnter)
      map.current.on('mouseleave', 'parcelles-layer', handleMouseLeave)
      map.current.on('mouseenter', 'parcelles-outline', handleMouseEnter)
      map.current.on('mouseleave', 'parcelles-outline', handleMouseLeave)

      return () => {
        if (map.current) {
          map.current.off('click', 'parcelles-layer', handleParcelleClick)
          map.current.off('click', 'parcelles-outline', handleParcelleClick)
          map.current.off('mouseenter', 'parcelles-layer', handleMouseEnter)
          map.current.off('mouseleave', 'parcelles-layer', handleMouseLeave)
          map.current.off('mouseenter', 'parcelles-outline', handleMouseEnter)
          map.current.off('mouseleave', 'parcelles-outline', handleMouseLeave)
        }
      }
    }

    return () => {
      if (map.current) {
        if (map.current.getLayer('parcelles-layer')) {
          map.current.removeLayer('parcelles-layer')
        }
        if (map.current.getLayer('parcelles-outline')) {
          map.current.removeLayer('parcelles-outline')
        }
        if (map.current.getSource('parcelles-source')) {
          map.current.removeSource('parcelles-source')
        }
      }
    }
  }, [parcelles, mapLoaded, styleLoaded, selectedParcelle, selectedDate, onParcelleSelect])

  // Mettre à jour l'opacité des parcelles quand selectedDate change (sans recréer la couche)
  useEffect(() => {
    if (!map.current || !mapLoaded || !styleLoaded) return
    if (!map.current.getLayer('parcelles-layer')) return
    
    // Si des tuiles sont affichées (selectedDate défini), rendre le fond transparent
    // Sinon, garder l'opacité normale pour voir les parcelles
    const fillOpacity = selectedDate ? 0 : 0.5
    map.current.setPaintProperty('parcelles-layer', 'fill-opacity', fillOpacity)
  }, [selectedDate, mapLoaded, styleLoaded])

  // Afficher les zones d'analyse
  useEffect(() => {
    if (!map.current || !mapLoaded || !styleLoaded) return
    
    // Vérifier une dernière fois que le style est vraiment chargé
    if (!map.current.isStyleLoaded()) {
      return
    }

    // Nettoyage précédent
    if (map.current.getLayer('zones-fill')) {
      map.current.removeLayer('zones-fill')
    }
    if (map.current.getLayer('zones-outline')) {
      map.current.removeLayer('zones-outline')
    }
    if (map.current.getSource('zones-source')) {
      map.current.removeSource('zones-source')
    }

    if (zones.length > 0) {
      const features = zones
        .filter(z => z.geometry)
        .map(zone => ({
          type: 'Feature',
          geometry: zone.geometry,
          properties: {
            id: zone.id,
            nom: zone.nom || `Zone ${zone.id}`,
            analyses: zone.analyses_parcelles?.length || 0
          }
        }))

      map.current.addSource('zones-source', {
        type: 'geojson',
        data: {
          type: 'FeatureCollection',
          features
        }
      })

      map.current.addLayer({
        id: 'zones-fill',
        type: 'fill',
        source: 'zones-source',
        paint: {
          'fill-color': '#1d4ed8',
          'fill-opacity': 0.25
        }
      })

      map.current.addLayer({
        id: 'zones-outline',
        type: 'line',
        source: 'zones-source',
        paint: {
          'line-color': '#1e40af',
          'line-width': 2
        }
      })

      const handleZoneClick = (e) => {
        const props = e.features[0].properties
        const coords = e.lngLat
        const zoneId = props.id
        
        // Trouver la zone complète
        const zone = zones.find(z => z.id === zoneId)
        
        // Zoomer sur la zone si elle a une géométrie
        if (zone && zone.geometry) {
          if (zone.geometry.type === 'Polygon' && zone.geometry.coordinates) {
            const geometryCoords = zone.geometry.coordinates[0]
            const bounds = geometryCoords.reduce((bounds, coord) => {
              return bounds.extend(coord)
            }, new mapboxgl.LngLatBounds(geometryCoords[0], geometryCoords[0]))
            
            map.current.fitBounds(bounds, {
              padding: 50,
              duration: 1000
            })
          }
        }
        
        new mapboxgl.Popup()
          .setLngLat(coords)
          .setHTML(`
            <h3>${props.nom}</h3>
            <p><strong>Analyses:</strong> ${props.analyses}</p>
          `)
          .addTo(map.current)
      }

      map.current.on('click', 'zones-fill', handleZoneClick)

      return () => {
        if (map.current) {
          map.current.off('click', 'zones-fill', handleZoneClick)
        }
      }
    }

    return undefined
  }, [zones, mapLoaded, styleLoaded])

  // Centrer la carte sur la parcelle sélectionnée
  useEffect(() => {
    if (!map.current || !mapLoaded || !selectedParcelle?.geometry) return

    const geometry = selectedParcelle.geometry
    if (geometry.type === 'Polygon' && geometry.coordinates) {
      const coords = geometry.coordinates[0]
      const bounds = coords.reduce((bounds, coord) => {
        return bounds.extend(coord)
      }, new mapboxgl.LngLatBounds(coords[0], coords[0]))

      map.current.fitBounds(bounds, {
        padding: 50,
        duration: 1000
      })
    }
  }, [selectedParcelle, mapLoaded])

  // Centrer la carte sur la zone sélectionnée
  useEffect(() => {
    if (!map.current || !mapLoaded || !selectedZone?.geometry) return

    const geometry = selectedZone.geometry
    if (geometry.type === 'Polygon' && geometry.coordinates) {
      const coords = geometry.coordinates[0]
      const bounds = coords.reduce((bounds, coord) => {
        return bounds.extend(coord)
      }, new mapboxgl.LngLatBounds(coords[0], coords[0]))

      map.current.fitBounds(bounds, {
        padding: 50,
        duration: 1000
      })
    }
  }, [selectedZone, mapLoaded])

  // Centrer la carte et afficher les tuiles (uniquement pour la zone sélectionnée)
  useEffect(() => {
    if (!map.current || !mapLoaded || !styleLoaded) return

    // Utiliser uniquement les analyses de la zone sélectionnée
    const analysesToUse = selectedZone ? zoneAnalyses : []
    
    // Si une date, une bande ou un indice est sélectionné, zoomer sur la bbox des parcelles de la zone
    if (selectedDate || selectedBande || selectedIndice) {
      // Filtrer les parcelles de la zone sélectionnée
      const zoneParcelles = parcelles.filter(parcelle => {
        // Vérifier si la parcelle appartient à une analyse de la zone
        return analysesToUse.some(analyse => 
          analyse.parcelle?.id === parcelle.id || 
          analyse.parcelle?.code_parcelle === parcelle.code_parcelle
        )
      })
      
      if (zoneParcelles.length > 0) {
        // Calculer la bbox de toutes les parcelles de la zone
        const bounds = new mapboxgl.LngLatBounds()
        let hasValidGeometry = false
        
        zoneParcelles.forEach(parcelle => {
          if (parcelle.geometry && parcelle.geometry.type === 'Polygon' && parcelle.geometry.coordinates) {
            const coords = parcelle.geometry.coordinates[0]
            coords.forEach(coord => {
              bounds.extend(coord)
              hasValidGeometry = true
            })
          }
        })
        
        if (hasValidGeometry) {
          map.current.fitBounds(bounds, {
            padding: 50,
            duration: 1000
          })
        }
      }
    } else {
      // Sinon, centrer sur la zone sélectionnée si elle existe
      if (selectedZone?.geometry) {
        const geometry = selectedZone.geometry
        if (geometry.type === 'Polygon' && geometry.coordinates) {
          const coords = geometry.coordinates[0]
          const bounds = coords.reduce((bounds, coord) => {
            return bounds.extend(coord)
          }, new mapboxgl.LngLatBounds(coords[0], coords[0]))

          map.current.fitBounds(bounds, {
            padding: 50
          })
        }
      }
    }
    
    // Charger et afficher les tuiles (bandes ou indices) uniquement si une zone est sélectionnée
    if (selectedZone && analysesToUse.length > 0 && selectedDate && styleLoaded) {
      
      // Supprimer les tuiles du mode opposé selon le mode actuel
      const removeOppositeModeTiles = () => {
        const allSourcesToRemove = []
        
        if (displayMode === 'indices') {
          // Mode indices : supprimer toutes les sources de bandes
          analysesToUse.forEach(analyse => {
            if (analyse.bandes && analyse.bandes.length > 0) {
              analyse.bandes.forEach(bande => {
                allSourcesToRemove.push({
                  sourceId: `tile-source-${bande.id}`,
                  layerId: `tile-layer-${bande.id}`
                })
              })
            }
          })
        } else if (displayMode === 'bandes') {
          // Mode bandes : supprimer toutes les sources d'indices
          indicesData.forEach(indice => {
            if (indice.id && indice.indices_disponibles) {
              // Supprimer toutes les sources pour tous les indices disponibles de cet indice
              indice.indices_disponibles.forEach(nomIndice => {
                allSourcesToRemove.push({
                  sourceId: `indice-source-${indice.id}-${nomIndice}`,
                  layerId: `indice-layer-${indice.id}-${nomIndice}`
                })
              })
            }
          })
        }
        
        // Supprimer toutes les sources du mode opposé
        allSourcesToRemove.forEach(({ sourceId, layerId }) => {
          if (!map.current) return
          try {
            if (map.current.getLayer(layerId)) {
              map.current.removeLayer(layerId)
            }
            if (map.current.getSource(sourceId)) {
              map.current.removeSource(sourceId)
            }
          } catch (err) {
            // Ignorer les erreurs de suppression
          }
        })
      }
      
      // Supprimer les tuiles du mode opposé
      removeOppositeModeTiles()

      // Charger soit les bandes soit les indices selon le mode
      if (displayMode === 'indices' && selectedDate && selectedIndice) {
        // Mode indices : charger les indices (logique similaire aux bandes)
        // Filtrer les indices par date
        let indicesForDate = indicesData.filter(indice => {
          return indice.date_debut === selectedDate
        })
        
        // Filtrer aussi par indice sélectionné
        indicesForDate = indicesForDate.filter(indice => {
          return indice.indices_disponibles && indice.indices_disponibles.includes(selectedIndice)
        })
        
        window.console.log('📊 Chargement des indices:', {
          totalIndices: indicesData.length,
          indicesForDate: indicesForDate.length,
          selectedIndice,
          selectedDate
        })
        
        // Charger les indices (logique similaire aux bandes)
        const loadIndices = async () => {
          // D'abord, supprimer TOUTES les sources d'indices existantes pour éviter les superpositions
          if (map.current) {
            // Parcourir toutes les sources existantes et supprimer celles qui sont des indices
            const sourcesToRemove = []
            indicesData.forEach(indice => {
              if (indice.id && indice.indices_disponibles) {
                indice.indices_disponibles.forEach(nomIndice => {
                  const sourceId = `indice-source-${indice.id}-${nomIndice}`
                  const layerId = `indice-layer-${indice.id}-${nomIndice}`
                  if (map.current.getLayer(layerId) || map.current.getSource(sourceId)) {
                    sourcesToRemove.push({ sourceId, layerId })
                  }
                })
              }
            })
            
            sourcesToRemove.forEach(({ sourceId, layerId }) => {
              try {
                if (map.current && map.current.getLayer(layerId)) {
                  map.current.removeLayer(layerId)
                }
                if (map.current && map.current.getSource(sourceId)) {
                  map.current.removeSource(sourceId)
                }
              } catch (err) {
                // Ignorer les erreurs de suppression
              }
            })
            
            // Attendre un peu pour que les suppressions soient effectives
            await new Promise(resolve => setTimeout(resolve, 100))
          }
          // Attendre que le style soit chargé
          const waitForStyle = () => {
            return new Promise((resolve) => {
              // Vérifier que map.current existe
              if (!map.current) {
                resolve()
                return
              }
              
              if (map.current.isStyleLoaded()) {
                resolve()
                return
              }
              let attempts = 0
              const maxAttempts = 20
              const checkInterval = setInterval(() => {
                attempts++
                if (!map.current) {
                  clearInterval(checkInterval)
                  resolve()
                  return
                }
                if (map.current.isStyleLoaded()) {
                  clearInterval(checkInterval)
                  resolve()
                } else if (attempts >= maxAttempts) {
                  clearInterval(checkInterval)
                  resolve() // Continuer quand même
                }
              }, 100)
              const timeout = setTimeout(() => {
                clearInterval(checkInterval)
                if (map.current) {
                  map.current.off('style.load', onStyleLoad)
                }
                resolve()
              }, 5000)
              const onStyleLoad = () => {
                clearInterval(checkInterval)
                clearTimeout(timeout)
                if (map.current) {
                  map.current.off('style.load', onStyleLoad)
                }
                resolve()
              }
              if (map.current) {
                map.current.once('style.load', onStyleLoad)
              }
            })
          }
          
          await waitForStyle()
          
          if (!map.current.isStyleLoaded()) {
            window.console.warn('Style non chargé après attente, arrêt du chargement des indices')
            return
          }
          
          // Récupérer les métadonnées pour les indices
          const metadataPromises = indicesForDate.map(async (indice) => {
            if (!indice.id) {
              return { success: false, indice, error: 'Pas d\'ID', bbox: null }
            }
            
            try {
              const response = await indicesService.getMetadata(indice.id)
              if (response.status === 200) {
                const bbox = response.data.bbox || []
                if (bbox.length === 4) {
                  return { success: true, indice, bbox, error: null }
                } else {
                  return { success: false, indice, error: `Pas de bbox valide`, bbox: null }
                }
              } else {
                return { success: false, indice, error: `HTTP ${response.status}`, bbox: null }
              }
            } catch (err) {
              return { success: false, indice, error: err.message, bbox: null }
            }
          })
          
          const metadataResults = await Promise.all(metadataPromises)
          const validIndices = metadataResults.filter(r => r.success)
          
          window.console.log(`✅ ${validIndices.length} indice(s) avec métadonnées valides`)
          
          if (validIndices.length === 0) {
            return
          }
          
          // Fonction helper pour vérifier si l'image existe
          const checkImageExists = async (imageUrl) => {
            try {
              const controller = new AbortController()
              const timeoutId = setTimeout(() => controller.abort(), 2000)
              
              try {
                const response = await fetch(imageUrl, { 
                  method: 'HEAD',
                  signal: controller.signal
                })
                clearTimeout(timeoutId)
                return response.ok
              } catch (headErr) {
                clearTimeout(timeoutId)
                const getController = new AbortController()
                const getTimeoutId = setTimeout(() => getController.abort(), 2000)
                
                try {
                  const response = await fetch(imageUrl, { 
                    method: 'GET',
                    signal: getController.signal
                  })
                  clearTimeout(getTimeoutId)
                  return response.ok
                } catch (getErr) {
                  clearTimeout(getTimeoutId)
                  return false
                }
              }
            } catch (err) {
              return false
            }
          }
          
          const removeSourceAndLayer = (sourceId, layerId) => {
            try {
              if (!map.current) return
              if (map.current.getLayer(layerId)) {
                map.current.removeLayer(layerId)
              }
              if (map.current.getSource(sourceId)) {
                map.current.removeSource(sourceId)
              }
            } catch (err) {
              window.console.warn(`⚠️ Erreur lors de la suppression de ${sourceId}/${layerId}:`, err.message)
            }
          }
          
          let loadedCount = 0
          let errorCount = 0
          let skippedCount = 0
          
          for (const { indice, bbox } of validIndices) {
            const sourceId = `indice-source-${indice.id}-${selectedIndice}`
            const layerId = `indice-layer-${indice.id}-${selectedIndice}`
            
            try {
              await waitForStyle()
              
              if (!map.current || !map.current.isStyleLoaded()) {
                errorCount++
                continue
              }
              
              removeSourceAndLayer(sourceId, layerId)
              await new Promise(resolve => setTimeout(resolve, 50))
              
              if (map.current && map.current.getSource(sourceId)) {
                removeSourceAndLayer(sourceId, layerId)
                await new Promise(resolve => setTimeout(resolve, 100))
                if (map.current && map.current.getSource(sourceId)) {
                  errorCount++
                  continue
                }
              }
              
              if (!map.current) {
                errorCount++
                continue
              }
              
              const [indMinLng, indMinLat, indMaxLng, indMaxLat] = bbox
              // Construire l'URL avec les paramètres de filtre si disponibles
              let imageUrl = indicesService.getImage(indice.id, selectedIndice)
              const params = new URLSearchParams()
              if (histogramFilters.hasFilter && histogramFilters.min !== null) {
                params.append('min', histogramFilters.min.toString())
              }
              if (histogramFilters.hasFilter && histogramFilters.max !== null) {
                params.append('max', histogramFilters.max.toString())
              }
              if (params.toString()) {
                // Ajouter les paramètres à l'URL existante
                imageUrl += (imageUrl.includes('?') ? '&' : '?') + params.toString()
              }
              
              // Vérifier si l'image existe avant de l'ajouter
              const imageExists = await checkImageExists(imageUrl)
              if (!imageExists) {
                skippedCount++
                window.console.warn(`⚠️ Tuile inexistante, ignorée: ${indice.id} (${selectedIndice}) - Parcelle: ${indice.parcelle_code || 'N/A'} - URL: ${imageUrl}`)
                continue
              }
              
              // Ajouter la source d'image
              map.current.addSource(sourceId, {
                type: 'image',
                url: imageUrl,
                coordinates: [
                  [indMinLng, indMaxLat],
                  [indMaxLng, indMaxLat],
                  [indMaxLng, indMinLat],
                  [indMinLng, indMinLat]
                ]
              })
              
              // Ajouter la couche raster avec opacité réduite si plusieurs tuiles
              const opacity = validIndices.length > 1 ? 0.3 : 0.6
              
              map.current.addLayer({
                id: layerId,
                type: 'raster',
                source: sourceId,
                paint: {
                  'raster-opacity': opacity
                }
              })
              
              // Déplacer les parcelles au-dessus de cette tuile
              moveParcellesAboveTiles()
              
              loadedCount++
              const [indMinLng2, indMinLat2, indMaxLng2, indMaxLat2] = bbox
              window.console.log(`✅ Indice chargé: ${indice.id} (${selectedIndice}) - Parcelle: ${indice.parcelle_code || 'N/A'}`, {
                bbox: [indMinLng2, indMinLat2, indMaxLng2, indMaxLat2],
                sourceId,
                layerId,
                opacity
              })
              
              // Vérifier que la couche est bien ajoutée
              if (map.current.getLayer(layerId)) {
                window.console.log(`  ✓ Couche ${layerId} confirmée sur la carte`)
              } else {
                window.console.error(`  ✗ Couche ${layerId} NON trouvée sur la carte!`)
              }
            } catch (err) {
              errorCount++
              if (err.message && err.message.includes('already a source')) {
                window.console.warn(`⚠️ Source ${sourceId} existe déjà, suppression et nouvelle tentative...`)
                try {
                  removeSourceAndLayer(sourceId, layerId)
                  await new Promise(resolve => setTimeout(resolve, 100))
                } catch (retryErr) {
                  window.console.error(`❌ Erreur lors de la suppression de ${sourceId}:`, retryErr)
                }
              } else {
                window.console.error(`❌ Erreur lors de l'ajout de l'indice ${indice.id}:`, err)
              }
            }
          }
          
          const metadataErrors = metadataResults.filter(r => !r.success).length
          
          window.console.log(`📊 Résumé du chargement des indices: ${loadedCount} tuiles chargées, ${skippedCount} tuiles inexistantes ignorées, ${errorCount} erreurs d'ajout, ${metadataErrors} erreurs de métadonnées sur ${indicesForDate.length} total`)
          
          // Vérifier combien de couches sont réellement sur la carte
          if (map.current) {
            const allLayers = map.current.getStyle().layers || []
            const indiceLayers = allLayers.filter(layer => layer.id.startsWith('indice-layer-'))
            window.console.log(`🗺️ Couches d'indices sur la carte: ${indiceLayers.length}`, indiceLayers.map(l => l.id))
          }
          
          if (metadataErrors > 0) {
            window.console.group('❌ Erreurs de métadonnées:')
            metadataResults.filter(r => !r.success).forEach(r => {
              window.console.error(`Indice ${r.indice.id} (${selectedIndice}):`, r.error)
            })
            window.console.groupEnd()
          }
        }
        
        loadIndices()
      } else if (displayMode === 'bandes' && selectedDate && selectedBande) {
        // Mode bandes : charger les bandes (code existant)
        const allBandes = []
        analysesToUse.forEach(analyse => {
          if (analyse.bandes && analyse.bandes.length > 0) {
            analyse.bandes.forEach(bande => {
              allBandes.push({
                ...bande,
                analyse_id: analyse.id,
                parcelle_code: analyse.parcelle?.code_parcelle || 'N/A'
              })
            })
          }
        })
        
        window.console.log('🔍 Analyses de la zone:', {
          zoneId: selectedZone.id,
          analysesCount: analysesToUse.length,
          totalBandes: allBandes.length,
          analyses: analysesToUse.map(a => ({
            id: a.id,
            parcelle: a.parcelle?.code_parcelle,
            bandesCount: a.bandes?.length || 0
          }))
        })

        // Filtrer les bandes par date et bande sélectionnées
        let bandesForDate = allBandes.filter(bande => {
          return bande.date_debut === selectedDate
        })
        
        // Si une bande est sélectionnée, filtrer aussi par bande
        if (selectedBande) {
          bandesForDate = bandesForDate.filter(bande => {
            return bande.nom_bande === selectedBande
          })
        }

      window.console.log('📊 Chargement des tuiles:', {
        totalBandes: allBandes.length,
        bandesForDate: bandesForDate.length,
        analysesCount: analysesToUse.length,
        selectedDate,
        selectedBande
      })

      // Vérifier une dernière fois que le style est vraiment chargé
      if (!map.current.isStyleLoaded()) {
        return
      }
      
      // Charger les métadonnées et afficher les tuiles
      const loadTiles = async () => {
        if (!map.current.isStyleLoaded()) {
          window.console.warn('Style non chargé, arrêt du chargement des tuiles')
          return
        }
        
        // Étape 1: Récupérer toutes les métadonnées en parallèle
        window.console.log(`📡 Récupération des métadonnées pour ${bandesForDate.length} bandes...`)
        const metadataPromises = bandesForDate.map(async (bande) => {
          if (!bande.id) {
            return { success: false, bande, error: 'Pas d\'ID', bbox: null }
          }
          
          try {
            const metadata = bande.metadata || {}
            let bbox = metadata.bbox || []
            
            // Si pas de bbox dans les métadonnées, récupérer depuis l'API
            if (bbox.length !== 4) {
              const response = await fetch(`/api/bandes/${bande.id}/metadata/`)
              if (response.ok) {
                const data = await response.json()
                bbox = data.bbox || []
              } else {
                return { success: false, bande, error: `HTTP ${response.status}`, bbox: null }
              }
            }
            
            if (bbox.length === 4) {
              return { success: true, bande, bbox, error: null }
            } else {
              return { success: false, bande, error: `Pas de bbox valide (longueur: ${bbox.length})`, bbox: null }
            }
          } catch (err) {
            return { success: false, bande, error: err.message, bbox: null, errorDetails: err }
          }
        })
        
        const metadataResults = await Promise.all(metadataPromises)
        const validBandes = metadataResults.filter(r => r.success)
        
        window.console.log(`✅ ${validBandes.length} bandes avec métadonnées valides sur ${bandesForDate.length} total`)
        
        // Afficher les détails des bbox pour vérifier qu'elles sont différentes
        window.console.group('📦 Détails des bbox des bandes:')
        validBandes.forEach(({ bande, bbox }, index) => {
          const [bboxMinLng, bboxMinLat, bboxMaxLng, bboxMaxLat] = bbox
          window.console.log(`${index + 1}. Bande ${bande.id} (${bande.nom_bande}) - Parcelle: ${bande.parcelle_code || 'N/A'}:`, {
            bbox: [bboxMinLng, bboxMinLat, bboxMaxLng, bboxMaxLat],
            center: [(bboxMinLng + bboxMaxLng) / 2, (bboxMinLat + bboxMaxLat) / 2],
            width: bboxMaxLng - bboxMinLng,
            height: bboxMaxLat - bboxMinLat
          })
        })
        window.console.groupEnd()
        
        // Vérifier s'il y a des bbox identiques (ce qui expliquerait pourquoi on ne voit qu'une tuile)
        const bboxStrings = validBandes.map(({ bbox }) => JSON.stringify(bbox))
        const uniqueBboxes = new Set(bboxStrings)
        if (uniqueBboxes.size < validBandes.length) {
          window.console.warn(`⚠️ ATTENTION: ${validBandes.length - uniqueBboxes.size} bande(s) ont la même bbox! Cela peut expliquer pourquoi on ne voit qu'une tuile.`)
        }
        
        // Étape 2: Ajouter les sources et couches séquentiellement pour éviter les conflits
        if (validBandes.length === 0) {
          window.console.warn('⚠️ Aucune bande valide à charger')
          return
        }
        
        // Vérifier que le style est toujours chargé
        if (!map.current.isStyleLoaded()) {
          window.console.warn('⚠️ Style non chargé avant l\'ajout des sources')
          return
        }
        
        // Fonction helper pour attendre que le style soit chargé
        const waitForStyle = () => {
          return new Promise((resolve, reject) => {
            // Vérifier que map.current existe
            if (!map.current) {
              resolve()
              return
            }
            
            // Vérifier plusieurs fois si le style est déjà chargé
            if (map.current.isStyleLoaded()) {
              resolve()
              return
            }
            
            // Attendre un peu et réessayer (le style peut être en cours de chargement)
            let attempts = 0
            const maxAttempts = 10
            const checkInterval = setInterval(() => {
              attempts++
              if (!map.current) {
                clearInterval(checkInterval)
                resolve()
                return
              }
              if (map.current.isStyleLoaded()) {
                clearInterval(checkInterval)
                resolve()
              } else if (attempts >= maxAttempts) {
                clearInterval(checkInterval)
                // Au lieu de rejeter, on accepte quand même (le style peut être chargé mais pas encore signalé)
                resolve()
              }
            }, 100)
            
            const timeout = setTimeout(() => {
              clearInterval(checkInterval)
              if (map.current) {
                map.current.off('style.load', onStyleLoad)
              }
              // Au lieu de rejeter, on accepte (le style est probablement chargé)
              resolve()
            }, 3000) // Timeout réduit à 3 secondes
            
            const onStyleLoad = () => {
              clearInterval(checkInterval)
              clearTimeout(timeout)
              if (map.current) {
                map.current.off('style.load', onStyleLoad)
              }
              resolve()
            }
            
            if (map.current) {
              map.current.once('style.load', onStyleLoad)
            }
          })
        }
        
        // Fonction helper pour supprimer proprement une source et sa couche
        const removeSourceAndLayer = (sourceId, layerId) => {
          try {
            if (!map.current) return
            // Supprimer la couche d'abord si elle existe
            if (map.current.getLayer(layerId)) {
              map.current.removeLayer(layerId)
            }
            
            // Attendre un peu pour que la suppression soit effective
            // Puis supprimer la source
            if (map.current.getSource(sourceId)) {
              map.current.removeSource(sourceId)
            }
          } catch (err) {
            // Ignorer les erreurs de suppression (la source/couche peut ne pas exister)
            window.console.warn(`⚠️ Erreur lors de la suppression de ${sourceId}/${layerId}:`, err.message)
          }
        }
        
        let loadedCount = 0
        let errorCount = 0
        let skippedCount = 0
        
        // Fonction helper pour vérifier si l'image existe
        const checkImageExists = async (imageUrl) => {
          try {
            // Essayer d'abord avec HEAD (plus rapide)
            const controller = new AbortController()
            const timeoutId = setTimeout(() => controller.abort(), 2000)
            
            try {
              const response = await fetch(imageUrl, { 
                method: 'HEAD',
                signal: controller.signal
              })
              clearTimeout(timeoutId)
              return response.ok
            } catch (headErr) {
              clearTimeout(timeoutId)
              // Si HEAD échoue, essayer avec GET mais limiter la taille
              const getController = new AbortController()
              const getTimeoutId = setTimeout(() => getController.abort(), 2000)
              
              try {
                const response = await fetch(imageUrl, { 
                  method: 'GET',
                  signal: getController.signal
                })
                clearTimeout(getTimeoutId)
                return response.ok
              } catch (getErr) {
                clearTimeout(getTimeoutId)
                return false
              }
            }
          } catch (err) {
            return false
          }
        }
        
        for (const { bande, bbox } of validBandes) {
          const sourceId = `tile-source-${bande.id}`
          const layerId = `tile-layer-${bande.id}`
          
          try {
            // Attendre que le style soit chargé avant chaque ajout
            await waitForStyle()
            
            // Vérifier que map.current existe et que le style est chargé
            if (!map.current || !map.current.isStyleLoaded()) {
              window.console.warn(`⚠️ Style non chargé pour ${bande.id}, ignoré`)
              errorCount++
              continue
            }
            
            // Supprimer proprement la source et la couche si elles existent déjà
            removeSourceAndLayer(sourceId, layerId)
            
            // Attendre un peu pour que la suppression soit effective
            await new Promise(resolve => setTimeout(resolve, 50))
            
            // Vérifier à nouveau que la source n'existe plus
            if (map.current && map.current.getSource(sourceId)) {
              window.console.warn(`⚠️ La source ${sourceId} existe encore après suppression, nouvelle tentative...`)
              removeSourceAndLayer(sourceId, layerId)
              await new Promise(resolve => setTimeout(resolve, 100))
              
              // Si elle existe toujours, passer à la suivante
              if (map.current && map.current.getSource(sourceId)) {
                window.console.warn(`⚠️ Impossible de supprimer ${sourceId}, ignoré`)
                errorCount++
                continue
              }
            }
            
            // Vérifier une dernière fois que map.current existe avant d'ajouter
            if (!map.current) {
              errorCount++
              continue
            }
            
            const [bandeMinLng, bandeMinLat, bandeMaxLng, bandeMaxLat] = bbox
            // Construire l'URL avec les paramètres de filtre si disponibles
            let imageUrl = `/api/bandes/${bande.id}/image/`
            const params = new URLSearchParams()
            if (histogramFilters.hasFilter && histogramFilters.min !== null) {
              params.append('min', histogramFilters.min.toString())
            }
            if (histogramFilters.hasFilter && histogramFilters.max !== null) {
              params.append('max', histogramFilters.max.toString())
            }
            if (params.toString()) {
              imageUrl += `?${params.toString()}`
            }
            
            // Vérifier si l'image existe avant de l'ajouter
            const imageExists = await checkImageExists(imageUrl)
            if (!imageExists) {
              skippedCount++
              window.console.warn(`⚠️ Tuile inexistante, ignorée: ${bande.id} (${bande.nom_bande}) - Parcelle: ${bande.parcelle_code || 'N/A'} - URL: ${imageUrl}`)
              continue
            }
            
            // Ajouter la source d'image avec les coordonnées géographiques
            map.current.addSource(sourceId, {
              type: 'image',
              url: imageUrl,
              coordinates: [
                [bandeMinLng, bandeMaxLat], // top-left (SW)
                [bandeMaxLng, bandeMaxLat], // top-right (SE)
                [bandeMaxLng, bandeMinLat], // bottom-right (NE)
                [bandeMinLng, bandeMinLat]  // bottom-left (NW)
              ]
            })
            
              // Ajouter la couche raster avec une opacité réduite pour voir toutes les tuiles superposées
              // Opacité encore plus faible si plusieurs tuiles (pour voir les superpositions)
              const opacity = validBandes.length > 1 ? 0.3 : 0.4
              
              map.current.addLayer({
                id: layerId,
                type: 'raster',
                source: sourceId,
                paint: {
                  'raster-opacity': opacity
                }
              })
              
              // Déplacer les parcelles au-dessus de cette tuile
              moveParcellesAboveTiles()
              
              loadedCount++
              const [bandeMinLng2, bandeMinLat2, bandeMaxLng2, bandeMaxLat2] = bbox
              window.console.log(`✅ Tuile chargée: ${bande.id} (${bande.nom_bande}) - Parcelle: ${bande.parcelle_code || 'N/A'}`, {
                bbox: [bandeMinLng2, bandeMinLat2, bandeMaxLng2, bandeMaxLat2],
                sourceId,
                layerId,
                opacity
              })
              
              // Vérifier que la couche est bien ajoutée
              if (map.current.getLayer(layerId)) {
                window.console.log(`  ✓ Couche ${layerId} confirmée sur la carte`)
              } else {
                window.console.error(`  ✗ Couche ${layerId} NON trouvée sur la carte!`)
              }
          } catch (err) {
            errorCount++
            // Vérifier si c'est l'erreur "source already exists"
            if (err.message && err.message.includes('already a source')) {
              window.console.warn(`⚠️ Source ${sourceId} existe déjà, suppression et nouvelle tentative...`)
              try {
                removeSourceAndLayer(sourceId, layerId)
                await new Promise(resolve => setTimeout(resolve, 100))
                // Ne pas réessayer automatiquement, passer à la suivante
              } catch (retryErr) {
                window.console.error(`❌ Erreur lors de la suppression de ${sourceId}:`, retryErr)
              }
            } else {
              window.console.error(`❌ Erreur lors de l'ajout de la bande ${bande.id}:`, err)
            }
          }
        }
        
        // Compter les erreurs de métadonnées
        const metadataErrors = metadataResults.filter(r => !r.success).length
        
        window.console.log(`📊 Résumé du chargement: ${loadedCount} tuiles chargées, ${skippedCount} tuiles inexistantes ignorées, ${errorCount} erreurs d'ajout, ${metadataErrors} erreurs de métadonnées sur ${bandesForDate.length} total`)
        
        if (metadataErrors > 0) {
          window.console.group('❌ Erreurs de métadonnées:')
          metadataResults.filter(r => !r.success).forEach(r => {
            window.console.error(`Bande ${r.bande.id} (${r.bande.nom_bande}):`, r.error)
          })
          window.console.groupEnd()
        }
      }
      
      loadTiles()
      }
    }

    // Cleanup: supprimer les couches de tuiles (bandes et indices) quand la zone, la date, la bande ou l'indice change
    return () => {
      if (map.current && selectedZone) {
        // Supprimer toutes les couches de tuiles existantes de la zone (bandes)
        zoneAnalyses.forEach(analyse => {
          if (!map.current) return
          if (analyse.bandes && analyse.bandes.length > 0) {
            analyse.bandes.forEach((bande) => {
              if (!map.current) return
              const layerId = `tile-layer-${bande.id}`
              const sourceId = `tile-source-${bande.id}`
              
              if (map.current.getLayer(layerId)) {
                map.current.removeLayer(layerId)
              }
              if (map.current.getSource(sourceId)) {
                map.current.removeSource(sourceId)
              }
            })
          }
        })
        
        // Supprimer toutes les couches d'indices existantes
        indicesData.forEach(indice => {
          if (!map.current) return
          if (indice.id) {
            // Supprimer toutes les sources d'indices possibles (pour tous les indices disponibles)
            const indicesDisponibles = indice.indices_disponibles || []
            indicesDisponibles.forEach(nomIndice => {
              if (!map.current) return
              const layerId = `indice-layer-${indice.id}-${nomIndice}`
              const sourceId = `indice-source-${indice.id}-${nomIndice}`
              
              if (map.current.getLayer(layerId)) {
                map.current.removeLayer(layerId)
              }
              if (map.current.getSource(sourceId)) {
                map.current.removeSource(sourceId)
              }
            })
          }
        })
      }
    }
  }, [selectedZone, zoneAnalyses, selectedDate, selectedBande, selectedIndice, displayMode, indicesData, mapLoaded, styleLoaded, parcelles, histogramFilters])

  const demarrerDessinZone = () => {
    if (!draw.current) return
    setZoneDrawing(true)
    setDraftZone(null)
    setZoneName('')
    setZoneError(null)
    draw.current.deleteAll()
    draw.current.changeMode('draw_polygon')
  }

  const annulerZone = () => {
    setZoneDrawing(false)
    setDraftZone(null)
    setZoneName('')
    setZoneError(null)
    if (draw.current) {
      draw.current.deleteAll()
    }
  }

  const enregistrerZone = async () => {
    if (!draftZone) {
      setZoneError('Dessinez un polygone avant d\'enregistrer la zone.')
      return
    }
    setSavingZone(true)
    setZoneError(null)
    try {
      await zonesService.create({
        nom: zoneName,
        geometry: draftZone
      })
      setZoneDrawing(false)
      setDraftZone(null)
      setZoneName('')
      if (draw.current) {
        draw.current.deleteAll()
      }
      if (onZonesRefresh) {
        onZonesRefresh()
      }
    } catch (err) {
      setZoneError(`Erreur lors de l'enregistrement: ${err?.response?.data?.error || err.message}`)
    } finally {
      setSavingZone(false)
    }
  }

  return (
    <div className="map-view">
      <div ref={mapContainer} className="map-container" />
      
      <AddressSearch map={map} mapLoaded={mapLoaded} />

      <div className="map-controls">
        <button
          onClick={demarrerDessinZone}
          className="zone-btn"
          disabled={!mapLoaded}
        >
          ➕ Dessiner une zone
        </button>

        {selectedAnalyse && (
          <button
            onClick={() => setShowTileViewer(true)}
            className="tile-viewer-btn"
          >
            📊 Voir les tuiles
          </button>
        )}
      </div>

      {showTileViewer && selectedAnalyse && (
        <TileViewer
          analyse={selectedAnalyse}
          onClose={() => setShowTileViewer(false)}
        />
      )}

      {/* Sélecteurs en haut de la carte */}
      {(() => {
        // Afficher les sélecteurs uniquement si une zone est sélectionnée
        if (!selectedZone) {
          return null
        }
        
        // Récupérer toutes les bandes de toutes les analyses de la zone
        const allBandes = zoneAnalyses.flatMap(a => a.bandes || [])
        
        // Ne pas afficher si pas de bandes ET pas d'indices
        if (allBandes.length === 0 && indicesData.length === 0) {
          return null
        }
        
        return (
          <div className="map-selectors">
            <div className="display-mode-selector">
              <label>Mode d'affichage:</label>
              <button
                onClick={() => {
                  setDisplayMode('bandes')
                  setSelectedIndice(null)
                }}
                className={displayMode === 'bandes' ? 'active' : ''}
              >
                Bandes
              </button>
              <button
                onClick={() => {
                  setDisplayMode('indices')
                  setSelectedBande(null)
                }}
                className={displayMode === 'indices' ? 'active' : ''}
              >
                Indices
              </button>
            </div>
            <DateSelector
              key={`date-selector-zone-${selectedZone.id || 'none'}`}
              bandes={allBandes}
              selectedDate={selectedDate}
              onDateChange={(date) => {
                window.console.log('DateSelector: onDateChange appelé avec', date)
                setSelectedDate(date)
                // Réinitialiser la bande/indice quand la date change
                setSelectedBande(null)
                setSelectedIndice(null)
              }}
            />
            {selectedDate && displayMode === 'bandes' && allBandes.length > 0 && (
              <BandeSelector
                key={`bande-selector-zone-${selectedZone.id || 'none'}-${selectedDate}`}
                bandes={allBandes}
                selectedBande={selectedBande}
                onBandeChange={(bande) => {
                  window.console.log('BandeSelector: onBandeChange appelé avec', bande)
                  setSelectedBande(bande)
                }}
                selectedDate={selectedDate}
              />
            )}
            {displayMode === 'indices' && (
              <IndiceSelector
                key={`indice-selector-zone-${selectedZone.id || 'none'}`}
                indices={indicesData}
                selectedIndice={selectedIndice}
                onIndiceChange={(indice) => {
                  window.console.log('IndiceSelector: onIndiceChange appelé avec', indice)
                  setSelectedIndice(indice)
                }}
                selectedDate={selectedDate}
              />
            )}
            {/* Histogramme */}
            {selectedDate && (
              <Histogram
                bandeId={
                  displayMode === 'bandes' && selectedBande
                    ? (() => {
                        const allBandes = zoneAnalyses.flatMap(a => a.bandes || [])
                        const bande = allBandes.find(
                          b => b.date_debut === selectedDate && b.nom_bande === selectedBande
                        )
                        return bande?.id || null
                      })()
                    : null
                }
                indiceId={
                  displayMode === 'indices' && selectedIndice
                    ? (() => {
                        const indice = indicesData.find(
                          i => i.date_debut === selectedDate && i.indices_disponibles?.includes(selectedIndice)
                        )
                        return indice?.id || null
                      })()
                    : null
                }
                indiceName={displayMode === 'indices' ? selectedIndice : null}
                displayMode={displayMode}
                selectedDate={selectedDate}
                onFilterChange={setHistogramFilters}
              />
            )}
          </div>
        )
      })()}

      {zoneDrawing && (
        <div className="zone-panel">
          <div className="zone-panel-header">
            <h3>Nouvelle zone d'analyse</h3>
            <button onClick={annulerZone} className="close-btn">✕</button>
          </div>
          <div className="zone-panel-body">
            <p className="zone-hint">Tracez un polygone sur la carte, puis enregistrez.</p>
            <label className="zone-label">Nom de la zone (optionnel)</label>
            <input
              type="text"
              value={zoneName}
              onChange={(e) => setZoneName(e.target.value)}
              placeholder="Ex: Zone nord parcelle 1"
              className="zone-input"
            />
            {zoneError && <div className="zone-error">{zoneError}</div>}
            <button
              onClick={enregistrerZone}
              className="save-zone-btn"
              disabled={savingZone}
            >
              {savingZone ? 'Enregistrement...' : 'Enregistrer la zone'}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

export default MapView

