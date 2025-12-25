# Configuration de la clé API Mapbox

## Problème

Si vous voyez une erreur `401 (Unauthorized)` dans la console du navigateur concernant Mapbox, c'est que la clé API n'est pas configurée correctement.

## Solution

### 1. Obtenir une clé Mapbox

1. Créez un compte sur [mapbox.com](https://www.mapbox.com/)
2. Allez dans votre compte → **Access tokens**
3. Copiez votre **Default public token** ou créez-en un nouveau

### 2. Configurer la clé pour Docker

Ajoutez la clé dans votre fichier `.env` à la **racine du projet** (même niveau que `docker-compose.yml`) :

```bash
VITE_MAPBOX_TOKEN=pk.eyJ1IjoibW9uX3VzZXJuYW1lIiwiYSI6ImNwZXJzb25uYWxfdG9rZW4ifQ.votre_cle_ici
```

### 3. Reconstruire l'image frontend

```bash
docker compose build frontend
docker compose up -d frontend
```

### 4. Vérifier

Ouvrez votre navigateur sur `http://localhost:3000` et vérifiez que la carte s'affiche correctement.

## Note

- La clé Mapbox est nécessaire pour afficher les cartes
- En développement local (sans Docker), créez un fichier `.env` dans le dossier `frontend/` avec `VITE_MAPBOX_TOKEN=votre_cle`
- Ne commitez jamais votre clé API dans le dépôt Git


