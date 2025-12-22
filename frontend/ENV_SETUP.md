# Configuration de l'environnement

## Clé API Mapbox

Pour utiliser la carte Mapbox, vous devez créer un fichier `.env` à la racine du dossier `frontend` avec votre clé API :

```
VITE_MAPBOX_TOKEN=votre_cle_mapbox_ici
```

### Obtenir une clé Mapbox

1. Créez un compte sur [mapbox.com](https://www.mapbox.com/)
2. Allez dans votre compte → Access tokens
3. Copiez votre token par défaut ou créez-en un nouveau
4. Collez-le dans le fichier `.env`

### Note

En développement, vous pouvez utiliser une clé publique temporaire, mais pour la production, utilisez toujours votre propre clé.

