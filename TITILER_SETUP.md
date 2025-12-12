# Installation de Titiler pour servir les GeoTIFF

## 📋 Vue d'ensemble

**Titiler** est un serveur FastAPI moderne et robuste spécialement conçu pour servir des tuiles XYZ depuis des fichiers GeoTIFF. Il gère automatiquement :
- Les reprojections
- Le découpage des tuiles
- Les optimisations de performance
- Les différents formats de sortie

## ✅ Modifications apportées

### 1. Requirements (`requirements.txt`)
- Ajout de `titiler[server]==0.18.0`
- Ajout de `uvicorn[standard]==0.24.0` pour lancer le serveur

### 2. Docker Compose (`docker-compose.yml`)
- Nouveau service `titiler` sur le port 8080
- Volume partagé `media_data` pour accéder aux fichiers GeoTIFF
- Variables d'environnement pour CORS et taille max

### 3. Vue Django (`api/views.py`)
- `tuile_zone_tile_view` fait maintenant un proxy HTTP vers titiler
- Construit l'URL titiler avec le chemin du fichier
- Gère les paramètres de normalisation (rescale)
- Retourne la réponse de titiler directement

### 4. Nginx (`nginx.conf`)
- Ajout d'une route `/media/` pour exposer les fichiers media
- Permet à titiler d'accéder aux fichiers via HTTP si nécessaire

## 🚀 Démarrage

1. **Reconstruire les images Docker** :
```bash
docker-compose build
```

2. **Démarrer les services** :
```bash
docker-compose up -d
```

3. **Vérifier que titiler fonctionne** :
```bash
docker-compose logs titiler
```

## 🔧 Configuration

### Variables d'environnement titiler
- `CORS_ORIGIN=*` : Autorise toutes les origines (à restreindre en production)
- `MAX_SIZE=8192` : Taille maximale des images en pixels

### URL du serveur titiler
Par défaut : `http://titiler:8080` (accessible depuis Django)
Peut être modifiée via la variable d'environnement `TITILER_URL`

## 📝 Format des URLs

### Endpoint Django (proxy)
```
/api/tuiles-zone/{tuile_id}/tile/{z}/{x}/{y}.png?normalize=true&min=0&max=255
```

### Endpoint titiler direct
```
http://titiler:8080/cog/tiles/{z}/{x}/{y}?url=file:///app/media/path/to/file.tif&rescale=0,255
```

## 🎯 Avantages

1. **Robustesse** : Titiler est une solution éprouvée et maintenue
2. **Performance** : Optimisé pour servir des tuiles rapidement
3. **Simplicité** : Plus besoin de gérer manuellement les reprojections
4. **Standards** : Compatible avec les standards OGC
5. **Maintenance** : Moins de code à maintenir dans Django

## 🔍 Dépannage

### Titiler ne démarre pas
- Vérifier les logs : `docker-compose logs titiler`
- Vérifier que `titiler[server]` est installé : `docker-compose exec titiler pip list | grep titiler`

### Erreur "File not found"
- Vérifier que le volume `media_data` est monté correctement
- Vérifier que les fichiers sont dans `/app/media/` dans le conteneur

### Erreur CORS
- Vérifier la variable d'environnement `CORS_ORIGIN`
- En production, spécifier les origines autorisées explicitement

