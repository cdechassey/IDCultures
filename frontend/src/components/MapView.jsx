import React, { useEffect, useRef, useState, useMemo, useCallback } from 'react'
import mapboxgl from 'mapbox-gl'
import MapboxDraw from '@mapbox/mapbox-gl-draw'
import 'mapbox-gl/dist/mapbox-gl.css'
import '@mapbox/mapbox-gl-draw/dist/mapbox-gl-draw.css'
import TileViewer from './TileViewer'
import DateSelector from './DateSelector'
import BandeSelector from './BandeSelector'
import IndiceSelector from './IndiceSelector'
import AddressSearch from './AddressSearch'
import { zonesService, indicesService, bandesService, analysesService } from '../services/api'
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
  const datesLoadingRef = useRef(false)
  const bandesLoadingRef = useRef(false)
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
  const [bandesData, setBandesData] = useState([]) // Nouvelles données de bandes chargées par date
  const [availableDatesList, setAvailableDatesList] = useState([]) // Dates disponibles depuis l'API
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
  // OPTIMISATION: Les analyses sont maintenant chargées sans bandes depuis l'API
  // Les bandes seront chargées via les endpoints optimisés par date
  const zoneAnalyses = useMemo(() => {
    if (!selectedZone) return []
    
    // Si la zone a des analyses_parcelles (depuis /api/zones/), les utiliser
    // Note: ces analyses n'ont plus de bandes chargées (optimisation)
    if (selectedZone.analyses_parcelles && Array.isArray(selectedZone.analyses_parcelles)) {
      return selectedZone.analyses_parcelles.map(a => ({
        ...a,
        bandes: [] // Les bandes seront chargées via l'endpoint optimisé
      }))
    }
    
    // Sinon, utiliser la liste globale analyses filtrée par zone
    if (!analyses || analyses.length === 0) return []
    
    const zoneId = typeof selectedZone === 'object' ? selectedZone.id : selectedZone
    return analyses.filter(a => {
      const analysisZoneId = typeof a.zone === 'object' ? a.zone?.id : a.zone
      return analysisZoneId === zoneId || a.zone_id === zoneId
    })
  }, [selectedZone, analyses])

  // Charger les dates disponibles depuis l'API (optimisé)
  // OPTIMISATION: Utiliser un ref pour éviter les appels multiples
  useEffect(() => {
    const loadDates = async () => {
      if (!selectedZone) {
        setAvailableDatesList([])
        return
      }
      
      // Éviter les appels multiples simultanés
      if (datesLoadingRef.current) return
      datesLoadingRef.current = true
      
      try {
        const response = await analysesService.getDatesDisponibles({
          zone_id: selectedZone.id
        })
        
        if (response.data && response.data.dates) {
          const dates = response.data.dates.map(d => d.date).sort()
          setAvailableDatesList(dates)
        } else {
          setAvailableDatesList([])
        }
      } catch (err) {
        window.console.error('❌ Erreur lors du chargement des dates:', err)
        setAvailableDatesList([])
      } finally {
        datesLoadingRef.current = false
      }
    }
    
    loadDates()
  }, [selectedZone?.id]) // Utiliser seulement l'ID pour éviter les re-renders

  // Extraire les dates disponibles (fallback sur les dates de l'API ou des bandes existantes)
  const availableDates = useMemo(() => {
    // Priorité: utiliser les dates depuis l'API
    if (availableDatesList.length > 0) {
      return availableDatesList
    }
    
    // Fallback: extraire depuis les bandes existantes (pour compatibilité)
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
  }, [selectedZone, zoneAnalyses, availableDatesList])

  // Charger les bandes et indices pour une date donnée (optimisé - un seul appel)
  // OPTIMISATION: Utiliser un ref pour éviter les appels multiples
  useEffect(() => {
    const loadBandesEtIndices = async () => {
      if (!selectedZone || !selectedDate) {
        setBandesData([])
        setIndicesData([])
        return
      }
      
      // Éviter les appels multiples simultanés
      if (bandesLoadingRef.current) return
      bandesLoadingRef.current = true
      
      try {
        // Un seul appel API pour récupérer toutes les bandes et indices
        const response = await analysesService.getBandesEtIndicesParDate({
          date_debut: selectedDate,
          zone_id: selectedZone.id
        })
        
        if (response.data) {
          // Mettre à jour les bandes
          setBandesData(response.data.bandes || [])
          
          // Mettre à jour les indices
          const indices = response.data.indices || []
          setIndicesData(indices)
          
          console.log('MapView: Indices chargés', {
            total: indices.length,
            indices: indices.map(i => ({
              id: i.id,
              indices_disponibles: i.indices_disponibles,
              date_debut: i.date_debut
            }))
          })
          
          // Initialiser la bande sélectionnée si aucune n'est sélectionnée
          if (displayMode === 'bandes' && response.data.bandes && response.data.bandes.length > 0 && !selectedBande) {
            const bandesSet = new Set(response.data.bandes.map(b => b.nom_bande))
            const bandOrder = ['B02', 'B03', 'B04', 'B08', 'B08A', 'B11', 'B12']
            const sortedBandes = Array.from(bandesSet).sort((a, b) => {
              const indexA = bandOrder.indexOf(a)
              const indexB = bandOrder.indexOf(b)
              if (indexA !== -1 && indexB !== -1) return indexA - indexB
              if (indexA !== -1) return -1
              if (indexB !== -1) return 1
              return a.localeCompare(b)
            })
            if (sortedBandes.length > 0) {
              setSelectedBande(sortedBandes[0])
            }
          }
          
          // Initialiser l'indice sélectionné si aucun n'est sélectionné
          if (displayMode === 'indices' && response.data.indices && response.data.indices.length > 0 && !selectedIndice) {
            const indicesSet = new Set()
            response.data.indices.forEach(indice => {
              if (indice.indices_disponibles && Array.isArray(indice.indices_disponibles)) {
                indice.indices_disponibles.forEach(idx => indicesSet.add(idx))
              }
            })
            
            const priorityOrder = ['NDVI', 'EVI', 'SAVI', 'NDRE', 'NDRE1', 'NDRE2', 'NDRE3', 'GNDVI', 'NDWI', 'NDMI', 'GCI', 'MTCI', 'S2REP']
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
        } else {
          setBandesData([])
          setIndicesData([])
        }
      } catch (err) {
        window.console.error('❌ Erreur lors du chargement des bandes et indices:', err)
        setBandesData([])
        setIndicesData([])
      } finally {
        bandesLoadingRef.current = false
      }
    }
    
    loadBandesEtIndices()
  }, [selectedZone?.id, selectedDate, displayMode]) // Utiliser seulement l'ID pour éviter les re-renders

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

      // OPTIMISATION: Supprimer TOUTES les tuiles du mode actuel avant de charger les nouvelles
      // Cela évite l'accumulation de tuiles de différentes dates
      const removeCurrentModeTiles = () => {
        if (!map.current) return
        
        // Supprimer toutes les tuiles du mode actuel
        const allLayers = map.current.getStyle().layers || []
        const sourcesToRemove = new Set()
        
        allLayers.forEach(layer => {
          if (displayMode === 'bandes' && layer.id.startsWith('tile-layer-')) {
            const sourceId = layer.source
            if (sourceId) {
              sourcesToRemove.add(sourceId)
            }
            try {
              if (map.current.getLayer(layer.id)) {
                map.current.removeLayer(layer.id)
                }
              } catch (err) {
              // Ignorer les erreurs
            }
          } else if (displayMode === 'indices' && layer.id.startsWith('indice-layer-')) {
            const sourceId = layer.source
            if (sourceId) {
              sourcesToRemove.add(sourceId)
            }
            try {
              if (map.current.getLayer(layer.id)) {
                map.current.removeLayer(layer.id)
              }
            } catch (err) {
              // Ignorer les erreurs
            }
          }
        })
        
        // Supprimer les sources
        sourcesToRemove.forEach(sourceId => {
          try {
            if (map.current.getSource(sourceId)) {
              map.current.removeSource(sourceId)
              }
            } catch (err) {
            // Ignorer les erreurs
          }
        })
      }
      
      // Supprimer toutes les tuiles du mode actuel avant de charger les nouvelles
      removeCurrentModeTiles()

      // Charger soit les bandes soit les indices selon le mode
      if (displayMode === 'indices' && selectedDate && selectedIndice) {
        // Mode indices : charger les indices (logique similaire aux bandes)
        // Note: L'API filtre déjà par date, donc tous les indices dans indicesData sont pour selectedDate
        // Filtrer seulement par indice sélectionné
        let indicesForDate = indicesData.filter(indice => {
          return indice.indices_disponibles && indice.indices_disponibles.includes(selectedIndice)
        })
        
        // Charger les indices (optimisé - parallèle)
        const loadIndices = () => {
          if (!map.current || !map.current.isStyleLoaded()) {
            return
          }
          
          // OPTIMISATION: Filtrer et limiter rapidement
          const validIndices = indicesForDate
            .filter(indice => {
              if (!indice.id) {
                console.warn('Indice sans ID ignoré')
                return false
              }
              const bbox = indice.bbox || []
              if (bbox.length !== 4) {
                console.warn(`Indice ${indice.id} sans bbox valide (longueur: ${bbox.length})`)
                return false
              }
              return true
            })
            .slice(0, 50) // LIMITE: Maximum 50 tuiles
          
          if (validIndices.length === 0) {
            console.warn(`Aucun indice valide à charger. Total indicesForDate: ${indicesForDate.length}, indicesData: ${indicesData.length}`)
            return
          }
          
          console.log(`Chargement de ${validIndices.length} indice(s) pour la date ${selectedDate}`)
          
          // Note: Les tuiles de l'ancienne date ont déjà été supprimées par removeCurrentModeTiles()
          
          let loadedCount = 0
          let errorCount = 0
          
          // Construire toutes les URLs et sources en une fois
          const tilesToAdd = validIndices.map((indice) => {
            const [indMinLng, indMinLat, indMaxLng, indMaxLat] = indice.bbox
            let imageUrl = indicesService.getImage(indice.id, selectedIndice)
            const params = new URLSearchParams()
            if (histogramFilters.hasFilter && histogramFilters.min !== null) {
              params.append('min', histogramFilters.min.toString())
            }
            if (histogramFilters.hasFilter && histogramFilters.max !== null) {
              params.append('max', histogramFilters.max.toString())
            }
            if (params.toString()) {
              imageUrl += (imageUrl.includes('?') ? '&' : '?') + params.toString()
            }
            
            return {
              sourceId: `indice-source-${indice.id}-${selectedIndice}`,
              layerId: `indice-layer-${indice.id}-${selectedIndice}`,
              imageUrl,
              coordinates: [
                [indMinLng, indMaxLat],
                [indMaxLng, indMaxLat],
                [indMaxLng, indMinLat],
                [indMinLng, indMinLat]
              ]
            }
          })
          
          // Ajouter toutes les sources et couches en une seule passe
          const opacity = validIndices.length > 1 ? 0.3 : 0.6
          
          tilesToAdd.forEach(({ sourceId, layerId, imageUrl, coordinates }) => {
            try {
              if (!map.current) return
              
              if (!map.current.getSource(sourceId)) {
                map.current.addSource(sourceId, {
                  type: 'image',
                  url: imageUrl,
                  coordinates
                })
              }
              
              if (!map.current.getLayer(layerId)) {
                map.current.addLayer({
                  id: layerId,
                  type: 'raster',
                  source: sourceId,
                  paint: {
                    'raster-opacity': opacity
                  }
                })
              }
              
              loadedCount++
            } catch (err) {
              errorCount++
              // Ignorer les erreurs silencieusement
            }
          })
          
          // Déplacer les parcelles au-dessus une seule fois
          moveParcellesAboveTiles()
        }
        
        loadIndices()
      } else if (displayMode === 'bandes' && selectedDate && selectedBande) {
        // Mode bandes : utiliser les bandes chargées depuis l'API optimisée
        // Filtrer les bandes par bande sélectionnée
        let bandesForDate = bandesData.filter(bande => {
            return bande.nom_bande === selectedBande
          })


      // Vérifier une dernière fois que le style est vraiment chargé
      if (!map.current.isStyleLoaded()) {
        return
      }
      
      // Charger les métadonnées et afficher les tuiles
      const loadTiles = async () => {
        if (!map.current || !map.current.isStyleLoaded()) {
          return
        }
        
        // Étape 1: Utiliser les bbox directement depuis les données (déjà incluses dans le nouvel endpoint)
        // OPTIMISATION: Filtrer et limiter rapidement
        const validBandes = bandesForDate
          .filter(bande => {
            if (!bande.id) return false
            const bbox = bande.bbox || []
            return bbox.length === 4
          })
          .slice(0, 50) // LIMITE: Maximum 50 tuiles pour éviter la surcharge
          .map(bande => ({
            bande,
            bbox: bande.bbox
          }))
        
        if (validBandes.length === 0) {
          return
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
        
        // OPTIMISATION: Charger toutes les tuiles en parallèle (batch)
        // Note: Les tuiles de l'ancienne date ont déjà été supprimées par removeCurrentModeTiles()
        
        // Construire toutes les URLs et sources en une fois
        const tilesToAdd = validBandes.map(({ bande, bbox }) => {
            const [bandeMinLng, bandeMinLat, bandeMaxLng, bandeMaxLat] = bbox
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
            
          return {
            sourceId: `tile-source-${bande.id}`,
            layerId: `tile-layer-${bande.id}`,
            imageUrl,
            coordinates: [
              [bandeMinLng, bandeMaxLat],
              [bandeMaxLng, bandeMaxLat],
              [bandeMaxLng, bandeMinLat],
              [bandeMinLng, bandeMinLat]
            ]
          }
        })
        
        // Ajouter toutes les sources et couches en une seule passe (sans vérification d'existence)
        const opacity = validBandes.length > 1 ? 0.3 : 0.4
        
        tilesToAdd.forEach(({ sourceId, layerId, imageUrl, coordinates }) => {
          try {
            if (!map.current) return
            
            // Ajouter la source
            if (!map.current.getSource(sourceId)) {
            map.current.addSource(sourceId, {
              type: 'image',
              url: imageUrl,
                coordinates
              })
            }
            
            // Ajouter la couche
            if (!map.current.getLayer(layerId)) {
              map.current.addLayer({
                id: layerId,
                type: 'raster',
                source: sourceId,
                paint: {
                  'raster-opacity': opacity
                }
              })
            }
              
              loadedCount++
          } catch (err) {
            errorCount++
            // Ignorer les erreurs silencieusement pour la performance
          }
        })
        
        // Déplacer les parcelles au-dessus une seule fois
        moveParcellesAboveTiles()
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
  }, [selectedZone, zoneAnalyses, selectedDate, selectedBande, selectedIndice, displayMode, indicesData, bandesData, mapLoaded, styleLoaded, parcelles, histogramFilters])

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
        
        // Utiliser les données chargées depuis l'API optimisée
        const allBandes = bandesData.length > 0 ? bandesData : zoneAnalyses.flatMap(a => a.bandes || [])
        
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
              availableDatesList={availableDatesList}
              selectedDate={selectedDate}
              onDateChange={(date) => {
                setSelectedDate(date)
                // Réinitialiser la bande/indice quand la date change
                setSelectedBande(null)
                setSelectedIndice(null)
              }}
            />
            {selectedDate && displayMode === 'bandes' && (
              <BandeSelector
                key={`bande-selector-zone-${selectedZone.id || 'none'}-${selectedDate}`}
                bandes={bandesData.length > 0 ? bandesData : allBandes}
                selectedBande={selectedBande}
                onBandeChange={(bande) => {
                  setSelectedBande(bande)
                }}
                selectedDate={selectedDate}
              />
            )}
            {displayMode === 'indices' && selectedDate && (
              <IndiceSelector
                key={`indice-selector-zone-${selectedZone.id || 'none'}-${selectedDate}`}
                indices={indicesData}
                selectedIndice={selectedIndice}
                onIndiceChange={(indice) => {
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
                        // Utiliser les bandes chargées depuis l'API optimisée
                        const allBandes = bandesData.length > 0 ? bandesData : zoneAnalyses.flatMap(a => a.bandes || [])
                        const bande = allBandes.find(
                          b => b.nom_bande === selectedBande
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

