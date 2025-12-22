# Frontend IDCultures

Interface web pour visualiser et analyser les données d'identification de cultures.

## Fonctionnalités

- **Carte interactive** : Visualisation des parcelles sur une carte Mapbox
- **Liste des analyses** : Affichage de toutes les analyses avec leurs métadonnées
- **Liste des parcelles** : Affichage de toutes les parcelles téléchargées
- **Visualisation des tuiles** : Navigation par date et bande spectrale pour les images Sentinel
- **Prédiction ML** : Lancement de la prédiction ML depuis l'interface

## Installation

```bash
cd frontend
npm install
```

## Configuration

Créez un fichier `.env` à la racine du dossier `frontend` avec votre clé API Mapbox :

```
VITE_MAPBOX_TOKEN=votre_cle_mapbox_ici
```

Vous pouvez obtenir une clé gratuite sur [mapbox.com](https://www.mapbox.com/).

## Développement

```bash
npm run dev
```

L'application sera accessible sur `http://localhost:3000`.

## Build

```bash
npm run build
```

Les fichiers de production seront générés dans le dossier `dist/`.

## Structure

- `src/App.jsx` : Composant principal
- `src/components/MapView.jsx` : Composant de la carte Mapbox
- `src/components/Sidebar.jsx` : Barre latérale avec les listes
- `src/components/TileViewer.jsx` : Visualiseur de tuiles Sentinel
- `src/services/api.js` : Service API pour communiquer avec le backend Django

