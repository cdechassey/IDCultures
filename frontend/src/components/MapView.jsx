import React, { useEffect, useRef, useState, useMemo } from 'react'
import mapboxgl from 'mapbox-gl'
import MapboxDraw from '@mapbox/mapbox-gl-draw'
import 'mapbox-gl/dist/mapbox-gl.css'
import '@mapbox/mapbox-gl-draw/dist/mapbox-gl-draw.css'
import TileViewer from './TileViewer'
import DateSelector from './DateSelector'
import BandeSelector from './BandeSelector'
import { zonesService } from '../services/api'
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

  // Récupérer toutes les analyses de la zone sélectionnée
  const zoneAnalyses = useMemo(() => {
    if (!selectedZone || !analyses || analyses.length === 0) return []
    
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

  // Initialiser la carte
  useEffect(() => {
    if (map.current || !MAPBOX_TOKEN) return // La carte est déjà initialisée ou pas de token

    try {
      map.current = new mapboxgl.Map({
        container: mapContainer.current,
        style: 'mapbox://styles/mapbox/satellite-v9',
        center: [2.0, 46.5], // Centre de la France
        zoom: 6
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

      // Ajouter les popups
      map.current.on('click', 'parcelles-layer', handleParcelleClick)

      // Changer le curseur au survol
      map.current.on('mouseenter', 'parcelles-layer', handleMouseEnter)
      map.current.on('mouseleave', 'parcelles-layer', handleMouseLeave)

      return () => {
        if (map.current) {
          map.current.off('click', 'parcelles-layer', handleParcelleClick)
          map.current.off('mouseenter', 'parcelles-layer', handleMouseEnter)
          map.current.off('mouseleave', 'parcelles-layer', handleMouseLeave)
        }
      }
    }

    return () => {
      if (map.current) {
        if (map.current.getLayer('parcelles-layer')) {
          map.current.removeLayer('parcelles-layer')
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
    
    // Si une date ou une bande est sélectionnée, zoomer sur la bbox des parcelles de la zone
    if (selectedDate || selectedBande) {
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
    
    // Charger et afficher les tuiles (filtrées par date et bande) uniquement si une zone est sélectionnée
    if (selectedZone && analysesToUse.length > 0 && selectedDate && styleLoaded) {
      
      // Supprimer toutes les anciennes sources et couches de tuiles
      // Récupérer toutes les bandes de toutes les analyses
      const allBandes = []
      analysesToUse.forEach(analyse => {
        if (analyse.bandes && analyse.bandes.length > 0) {
          analyse.bandes.forEach(bande => {
            // Ajouter l'ID de l'analyse à la bande pour le débogage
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
      
      allBandes.forEach((bande) => {
        const sourceId = `tile-source-${bande.id}`
        const layerId = `tile-layer-${bande.id}`
        
        if (map.current.getLayer(layerId)) {
          map.current.removeLayer(layerId)
        }
        if (map.current.getSource(sourceId)) {
          map.current.removeSource(sourceId)
        }
      })

      // Filtrer les bandes par date et bande sélectionnées (utiliser allBandes au lieu de selectedAnalyse.bandes)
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
              map.current.off('style.load', onStyleLoad)
              // Au lieu de rejeter, on accepte (le style est probablement chargé)
              resolve()
            }, 3000) // Timeout réduit à 3 secondes
            
            const onStyleLoad = () => {
              clearInterval(checkInterval)
              clearTimeout(timeout)
              map.current.off('style.load', onStyleLoad)
              resolve()
            }
            
            map.current.once('style.load', onStyleLoad)
          })
        }
        
        // Fonction helper pour supprimer proprement une source et sa couche
        const removeSourceAndLayer = (sourceId, layerId) => {
          try {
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
            
            // Vérifier une dernière fois que le style est chargé
            if (!map.current.isStyleLoaded()) {
              window.console.warn(`⚠️ Style non chargé pour ${bande.id}, ignoré`)
              errorCount++
              continue
            }
            
            // Supprimer proprement la source et la couche si elles existent déjà
            removeSourceAndLayer(sourceId, layerId)
            
            // Attendre un peu pour que la suppression soit effective
            await new Promise(resolve => setTimeout(resolve, 50))
            
            // Vérifier à nouveau que la source n'existe plus
            if (map.current.getSource(sourceId)) {
              window.console.warn(`⚠️ La source ${sourceId} existe encore après suppression, nouvelle tentative...`)
              removeSourceAndLayer(sourceId, layerId)
              await new Promise(resolve => setTimeout(resolve, 100))
              
              // Si elle existe toujours, passer à la suivante
              if (map.current.getSource(sourceId)) {
                window.console.warn(`⚠️ Impossible de supprimer ${sourceId}, ignoré`)
                errorCount++
                continue
              }
            }
            
            const [minLng, minLat, maxLng, maxLat] = bbox
            const imageUrl = `/api/bandes/${bande.id}/image/`
            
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
                [minLng, maxLat], // top-left (SW)
                [maxLng, maxLat], // top-right (SE)
                [maxLng, minLat], // bottom-right (NE)
                [minLng, minLat]  // bottom-left (NW)
              ]
            })
            
            // Ajouter la couche raster avec une opacité plus faible pour voir toutes les tuiles superposées
            map.current.addLayer({
              id: layerId,
              type: 'raster',
              source: sourceId,
              paint: {
                'raster-opacity': 0.4 // Opacité réduite pour voir toutes les tuiles
              }
            })
            
            loadedCount++
            window.console.log(`✅ Tuile chargée: ${bande.id} (${bande.nom_bande}) - Parcelle: ${bande.parcelle_code || 'N/A'}`)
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

    // Cleanup: supprimer les couches de tuiles quand la zone, la date ou la bande change
    return () => {
      if (map.current && selectedZone) {
        // Supprimer toutes les couches de tuiles existantes de la zone
        zoneAnalyses.forEach(analyse => {
          if (analyse.bandes && analyse.bandes.length > 0) {
            analyse.bandes.forEach((bande) => {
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
      }
    }
  }, [selectedZone, zoneAnalyses, selectedDate, selectedBande, mapLoaded, styleLoaded])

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

      {/* Sélecteur de date pour filtrer les tuiles */}
      {(() => {
        // Afficher les sélecteurs uniquement si une zone est sélectionnée
        if (!selectedZone) {
          window.console.log('❌ Pas de zone sélectionnée, sélecteurs ne seront pas rendus')
          return null
        }
        
        // Récupérer toutes les bandes de toutes les analyses de la zone
        const allBandes = zoneAnalyses.flatMap(a => a.bandes || [])
        
        window.console.log('🔍 MapView render - zone sélectionnée:', {
          zoneId: selectedZone.id,
          analysesCount: zoneAnalyses.length,
          bandesLength: allBandes.length,
          selectedDate
        })
        
        if (allBandes.length === 0) {
          window.console.log('❌ Pas de bandes pour la zone, sélecteurs ne seront pas rendus')
          return null
        }
        
        window.console.log('✅ Rendering sélecteurs pour la zone:', {
          zoneId: selectedZone.id,
          bandesCount: allBandes.length
        })
        
        return (
          <>
            <DateSelector
              key={`date-selector-zone-${selectedZone.id || 'none'}`}
              bandes={allBandes}
              selectedDate={selectedDate}
              onDateChange={(date) => {
                window.console.log('DateSelector: onDateChange appelé avec', date)
                setSelectedDate(date)
                // Réinitialiser la bande quand la date change
                setSelectedBande(null)
              }}
            />
            {selectedDate && (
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
          </>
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

