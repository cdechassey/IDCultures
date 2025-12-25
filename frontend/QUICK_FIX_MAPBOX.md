# Correction rapide : Clé Mapbox manquante

## Problème

Vous voyez l'erreur : `❌ ERREUR: Clé API Mapbox non configurée!`

## Solution rapide

1. **Ajoutez votre clé Mapbox dans le fichier `.env` à la racine du projet** :

```bash
# Ouvrez le fichier .env
nano .env  # ou votre éditeur préféré

# Ajoutez cette ligne (remplacez par votre vraie clé) :
VITE_MAPBOX_TOKEN=pk.eyJ1IjoibW9uX3VzZXJuYW1lIiwiYSI6ImNwZXJzb25uYWxfdG9rZW4ifQ.votre_cle_ici
```

2. **Redémarrez le conteneur frontend** :

```bash
docker compose restart frontend
```

Ou si vous voulez reconstruire :

```bash
docker compose up -d --build frontend
```

## Obtenir une clé Mapbox

1. Allez sur [mapbox.com](https://www.mapbox.com/)
2. Créez un compte (gratuit)
3. Allez dans **Account** → **Access tokens**
4. Copiez votre **Default public token**
5. Collez-le dans le fichier `.env`

## Vérification

Après redémarrage, ouvrez la console du navigateur. L'erreur devrait disparaître et la carte devrait s'afficher.


