#!/bin/bash
# Script pour lancer le test des indices dans Docker

echo "🚀 Lancement du test des indices dans Docker..."
echo ""

# Vérifier que Docker est en cours d'exécution
if ! docker info > /dev/null 2>&1; then
    echo "❌ Docker n'est pas en cours d'exécution. Veuillez démarrer Docker Desktop."
    exit 1
fi

# Démarrer les services nécessaires
echo "📦 Démarrage des services Docker (db, redis)..."
docker-compose up -d db redis

# Attendre que les services soient prêts
echo "⏳ Attente que les services soient prêts..."
sleep 5

# Exécuter le test dans le conteneur web
echo "🧪 Exécution du test des indices..."
docker-compose run --rm web python test_indices_tiff.py

echo ""
echo "✅ Test terminé!"


