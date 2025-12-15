#!/bin/bash

echo "=== ANALYSE DE L'ESPACE DOCKER ==="
echo ""

echo "📊 Vue d'ensemble de l'espace utilisé:"
docker system df
echo ""

echo "📦 Images Docker (triées par taille):"
docker images --format "table {{.Repository}}\t{{.Tag}}\t{{.Size}}" | head -20
echo ""

echo "🐳 Conteneurs (arrêtés et en cours):"
docker ps -a --format "table {{.Names}}\t{{.Status}}\t{{.Size}}" | head -20
echo ""

echo "💾 Volumes Docker:"
docker volume ls -q | while read volume; do
    size=$(docker system df -v | grep "$volume" | awk '{print $3}')
    echo "  - $volume: $size"
done
echo ""

echo "🗑️  Espace récupérable avec 'docker system prune':"
docker system df | grep -E "(reclaimable|récupérable)"
echo ""

echo "💡 Commandes utiles pour libérer de l'espace:"
echo "  - docker system prune -a          # Supprime tout ce qui n'est pas utilisé"
echo "  - docker image prune -a           # Supprime toutes les images non utilisées"
echo "  - docker volume prune              # Supprime les volumes non utilisés"
echo "  - docker container prune          # Supprime les conteneurs arrêtés"
echo "  - docker builder prune             # Nettoie le cache de build"



