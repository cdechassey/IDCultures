#!/bin/bash

echo "🚀 Démarrage de IDCultures..."

# Vérifier si Docker est en cours d'exécution
if ! docker info > /dev/null 2>&1; then
    echo "❌ Docker n'est pas en cours d'exécution. Veuillez démarrer Docker."
    exit 1
fi

# Construire et démarrer les conteneurs
echo "📦 Construction des images Docker..."
docker-compose build

echo "🐳 Démarrage des conteneurs..."
docker-compose up -d

# Attendre que la base de données soit prête
echo "⏳ Attente de la base de données..."
sleep 5

# Créer les migrations
echo "📝 Création des migrations..."
docker-compose exec -T web python manage.py makemigrations

# Appliquer les migrations
echo "🗄️  Application des migrations..."
docker-compose exec -T web python manage.py migrate

echo "✅ IDCultures est prêt!"
echo ""
echo "🌐 Frontend: http://localhost:8000"
echo "🔧 Admin: http://localhost:8000/admin"
echo "📡 API: http://localhost:8000/api/"
echo ""
echo "Pour arrêter: docker-compose down"


