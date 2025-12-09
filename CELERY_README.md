# Configuration Celery pour IDCultures

Ce projet utilise Celery pour exécuter les opérations longues de manière asynchrone :
- Analyses de cultures
- Téléchargements de tuiles Sentinel
- Synchronisation des données RPG

## Installation

### Dépendances

Les dépendances Celery et Redis sont déjà ajoutées dans `requirements.txt` :
- `celery==5.3.4`
- `redis==5.0.1`

### Configuration Docker

Le `docker-compose.yml` inclut maintenant :
- **Redis** : Broker et backend de résultats pour Celery
- **Celery Worker** : Service dédié pour exécuter les tâches

## Démarrage

### Avec Docker Compose

```bash
docker-compose up -d
```

Cela démarre automatiquement :
- La base de données PostgreSQL
- Redis
- Le serveur Django
- Le worker Celery

### Sans Docker

1. Démarrer Redis :
```bash
redis-server
```

2. Démarrer le worker Celery :
```bash
celery -A config worker --loglevel=info
```

3. Démarrer Django :
```bash
python manage.py runserver
```

## Utilisation

### API Endpoints

#### Analyser une zone (asynchrone)

```bash
POST /api/zones/{id}/analyser/
{
  "annees": ["<annee_reference-4>", "...", "<annee_reference>"],
  "utiliser_api": true,
  "force": false,
  "async": true  # Par défaut: true
}
```

Réponse :
```json
{
  "zone": {...},
  "tasks": [
    {
      "annee": "<annee_reference-4>",
      "task_id": "abc123...",
      "status": "pending"
    }
  ],
  "message": "Analyse lancée en arrière-plan pour 5 année(s)",
  "async": true
}
```

#### Synchroniser les parcelles RPG (asynchrone)

```bash
POST /api/zones/{id}/synchroniser_parcelles/
{
  "annees": ["<annee_reference-4>", "...", "<annee_reference>"],
  "forcer": false,
  "async": true  # Par défaut: true
}
```

#### Télécharger les bandes Sentinel (asynchrone)

```bash
POST /api/analyses/{id}/telecharger_bandes/
{
  "resolution": 10,
  "async": true  # Par défaut: true
}
```

#### Vérifier le statut d'une tâche

```bash
GET /api/tasks/status/?task_id=abc123...
```

Réponse :
```json
{
  "task_id": "abc123...",
  "status": "PROGRESS",
  "ready": false,
  "info": {
    "current": 50,
    "total": 100,
    "status": "Téléchargement en cours..."
  }
}
```

Statuts possibles :
- `PENDING` : Tâche en attente
- `PROGRESS` : Tâche en cours d'exécution
- `SUCCESS` : Tâche terminée avec succès
- `FAILURE` : Tâche échouée

## Tâches disponibles

### `api.tasks.analyser_zone`
Analyse une zone pour une année donnée.

### `api.tasks.analyser_parcelle`
Analyse une parcelle spécifique.

### `api.tasks.telecharger_bandes_analyse`
Télécharge les bandes Sentinel pour une analyse.

### `api.tasks.telecharger_bandes_parcelle_5_ans`
Télécharge toutes les bandes Sentinel pour une parcelle sur 5 ans.

### `api.tasks.synchroniser_parcelles_rpg`
Synchronise les parcelles RPG depuis l'API Carto IGN.

### `api.tasks.chercher_parcelles_rpg`
Cherche les parcelles RPG pour une zone.

## Configuration

Les paramètres Celery sont dans `config/settings.py` :

```python
CELERY_BROKER_URL = 'redis://localhost:6379/0'
CELERY_RESULT_BACKEND = 'redis://localhost:6379/0'
CELERY_TASK_TIME_LIMIT = 30 * 60  # 30 minutes max
CELERY_TASK_SOFT_TIME_LIMIT = 25 * 60  # 25 minutes soft limit
```

## Mode synchrone (fallback)

Toutes les opérations peuvent être exécutées en mode synchrone en passant `"async": false` dans la requête. Cela est utile pour la compatibilité ou le débogage.

## Monitoring

Pour surveiller les tâches Celery, vous pouvez utiliser :

1. **Flower** (interface web pour Celery) :
```bash
pip install flower
celery -A config flower
```

2. **Redis CLI** :
```bash
redis-cli
> KEYS celery*
```

3. **API de statut** :
Utilisez l'endpoint `/api/tasks/status/?task_id=...` pour vérifier le statut d'une tâche.

## Dépannage

### Le worker Celery ne démarre pas

Vérifiez que Redis est démarré :
```bash
redis-cli ping
# Devrait répondre: PONG
```

### Les tâches restent en PENDING

1. Vérifiez que le worker Celery est démarré
2. Vérifiez la connexion à Redis
3. Vérifiez les logs du worker : `celery -A config worker --loglevel=debug`

### Erreurs de connexion Redis

Assurez-vous que la variable d'environnement `CELERY_BROKER_URL` est correctement configurée :
- Local : `redis://localhost:6379/0`
- Docker : `redis://redis:6379/0`

