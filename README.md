# IDCultures - Système d'Identification de Cultures

Système d'identification de culture sur les 5 dernières années basé sur des images satellites Sentinel Hub et des données télépac (ground truth).

## Architecture

- **Backend**: Django avec PostGIS
- **API**: Django REST Framework
- **Base de données**: PostgreSQL avec extension PostGIS
- **Frontend**: Interface web simple avec Leaflet pour la visualisation cartographique
- **Données satellites**: Sentinel Hub (Sentinel-2)
- **Ground truth**: Données télépac

## Prérequis

- Docker et Docker Compose
- Credentials Sentinel Hub (optionnel pour le développement)

## Installation

1. Cloner le repository
2. Créer un fichier `.env` à la racine (optionnel) :
```env
SECRET_KEY=votre-secret-key
DEBUG=True
SENTINELHUB_API_KEY=votre-cle-api-sentinel-hub
```

3. Lancer les services :
```bash
docker-compose up -d
```

4. Créer les migrations et les appliquer :
```bash
docker-compose exec web python manage.py makemigrations
docker-compose exec web python manage.py migrate
```

5. Créer un superutilisateur (optionnel) :
```bash
docker-compose exec web python manage.py createsuperuser
```

6. Accéder à l'application :
- Frontend: http://localhost:8000
- Admin Django: http://localhost:8000/admin
- API: http://localhost:8000/api/

## Hot Module Replacement (HMR)

Le projet est configuré avec le rechargement automatique (HMR) :

- **Backend** : Django StatReloader recharge automatiquement le code Python lors des modifications
- **Frontend** : django-browser-reload recharge automatiquement le navigateur lors des modifications des templates, fichiers statiques ou code Python

Les modifications sont détectées automatiquement et le navigateur se recharge sans intervention manuelle.

## Utilisation

### Interface Web

1. Ouvrir http://localhost:8000
2. Dessiner une zone sur la carte en utilisant l'outil de dessin (rectangle ou polygone)
3. Optionnellement, donner un nom à la zone
4. Cliquer sur "Enregistrer la zone" pour sauvegarder
5. Cliquer sur "Analyser la zone" pour lancer l'analyse sur les années calculées à partir de l'année de référence définie dans l'admin (par défaut les dernières années disponibles)

### API

#### Endpoints disponibles

- `GET /api/zones/` - Liste toutes les zones
- `POST /api/zones/` - Créer une nouvelle zone
- `GET /api/zones/{id}/` - Détails d'une zone
- `POST /api/zones/{id}/analyser/` - Analyser une zone
- `GET /api/telepac/` - Liste les parcelles télépac
- `GET /api/analyses/` - Liste les analyses

#### Exemple de création de zone

```json
POST /api/zones/
{
  "nom": "Parcelle test",
  "geometry": {
    "type": "Polygon",
    "coordinates": [[[2.0, 46.0], [2.1, 46.0], [2.1, 46.1], [2.0, 46.1], [2.0, 46.0]]]
  }
}
```

#### Exemple d'analyse

```json
POST /api/zones/1/analyser/
{
  "annees": ["<annee_reference-4>", "...", "<annee_reference>"]
}
```

## Import des données télépac

Pour importer des données télépac, vous pouvez utiliser le shell Django :

```bash
docker-compose exec web python manage.py shell
```

Puis créer des objets `TelepacParcelle` avec les données appropriées.

## Structure du projet

```
IDCultures/
├── api/                 # Application Django principale
│   ├── models.py       # Modèles (TelepacParcelle, ZoneAnalyse, AnalyseCulture)
│   ├── views.py        # Vues API
│   ├── serializers.py  # Serializers DRF
│   └── services.py     # Services (Sentinel Hub, identification)
├── config/             # Configuration Django
├── templates/          # Templates HTML
├── static/             # Fichiers statiques
├── docker-compose.yml  # Configuration Docker
├── Dockerfile          # Image Docker Django
└── requirements.txt    # Dépendances Python
```

## Modèle d'identification

Le système utilise actuellement une approche hybride :
1. Correspondance avec les données télépac (ground truth) pour les zones qui intersectent
2. Calcul d'indices NDVI basiques pour les zones sans correspondance télépac

Le modèle peut être amélioré avec :
- Machine Learning (Random Forest, CNN, etc.)
- Analyse temporelle des séries Sentinel-2
- Indices de végétation avancés (NDVI, EVI, SAVI, etc.)

## Développement

Pour développer localement sans Docker :

1. Installer les dépendances :
```bash
pip install -r requirements.txt
```

2. Configurer PostgreSQL avec PostGIS

3. Lancer les migrations :
```bash
python manage.py migrate
```

4. Lancer le serveur :
```bash
python manage.py runserver
```

## Notes

- Les credentials Sentinel Hub sont optionnels pour le développement
- Les données télépac doivent être importées manuellement pour l'instant
- Le modèle d'identification est simplifié et peut être amélioré

