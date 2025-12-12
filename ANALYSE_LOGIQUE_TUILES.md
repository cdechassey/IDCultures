# Analyse complète de la logique d'affichage des tuiles

## 🔄 Flux complet

### 1. Frontend (templates/index.html)

**Fonction `afficherTuilesZone(zoneId)`** :
1. Appelle `/api/tuiles-zone/minimal/?zone_id=${zoneId}&nom_bande=${nomBande}`
2. Reçoit la liste des `TuileZone` avec leurs métadonnées (bbox, dates)
3. Filtre par date sélectionnée
4. Pour chaque tuile, crée une source Mapbox raster :
   ```javascript
   map.addSource(sourceId, {
       type: 'raster',
       tiles: [`${API_BASE}/tuiles-zone/${tuile.id}/tile/{z}/{x}/{y}.png?normalize=true&min=X&max=Y`],
       tileSize: 256,
       bounds: [minLon, minLat, maxLon, maxLat],
       minzoom: 0,
       maxzoom: 18
   });
   ```
5. Mapbox appelle automatiquement l'URL avec les paramètres `z`, `x`, `y` selon le zoom

### 2. Backend - URL Routing (api/urls.py)

**Route** : `path('tuiles-zone/<int:tuile_id>/tile/<int:z>/<int:x>/<int:y>.png', tuile_zone_tile_view)`

**Format attendu** : `/api/tuiles-zone/{tuile_id}/tile/{z}/{x}/{y}.png?normalize=true&min=X&max=Y&mask_parcelles=false`

### 3. Backend - Vue (api/views.py)

**Fonction `tuile_zone_tile_view(request, tuile_id, z, x, y)`** :
1. Récupère le `TuileZone` depuis la DB
2. Ouvre le fichier TIFF géoréférencé
3. Calcule le bbox de la tuile XYZ demandée (z, x, y) avec `mercantile.bounds()`
4. Lit la portion du TIFF correspondant à cette tuile XYZ
5. Redimensionne à 256x256
6. Applique normalisation (dégradé vert-rouge) si demandé
7. Applique masque des parcelles si demandé
8. Retourne une image PNG 256x256

## ❌ Problèmes identifiés

### Problème 1 : `rio-tiler` non installé
- `rio-tiler` est dans `requirements.txt` mais n'est pas installé dans le conteneur Docker
- La vue plante avec `ModuleNotFoundError: No module named 'rio_tiler'`
- **Solution** : Utiliser directement `rasterio` qui est déjà installé

### Problème 2 : Code complexe et fragile
- L'implémentation actuelle dépend de `rio-tiler` qui n'est pas installé
- Pas de gestion d'erreur robuste
- **Solution** : Simplifier avec `rasterio` directement

### Problème 3 : Pas de logs de débogage
- Difficile de savoir ce qui se passe
- **Solution** : Ajouter des logs

## ✅ Solution proposée

Utiliser directement `rasterio` avec `rasterio.windows.from_bounds()` pour :
1. Calculer la fenêtre dans le TIFF correspondant à la tuile XYZ
2. Lire cette fenêtre avec redimensionnement à 256x256
3. Gérer automatiquement les reprojections si nécessaire

