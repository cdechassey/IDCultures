#!/bin/bash
set -e

# Nombre de workers Celery (par défaut: 8)
WORKERS=${CELERY_WORKERS:-8}

echo "Démarrage de Celery avec $WORKERS workers..."

# Démarrer Celery avec le nombre de workers configuré
exec celery -A config worker --loglevel=info --concurrency=$WORKERS

