#!/bin/sh
# Script de test pour vérifier le build

echo "🔍 Vérification du build frontend..."

# Vérifier que npm est installé
if ! command -v npm &> /dev/null; then
    echo "❌ npm n'est pas installé"
    exit 1
fi

# Installer les dépendances
echo "📦 Installation des dépendances..."
npm install

# Builder
echo "🔨 Build de l'application..."
npm run build

# Vérifier que dist existe
if [ ! -d "dist" ]; then
    echo "❌ Le dossier dist n'existe pas après le build"
    exit 1
fi

# Vérifier que index.html existe
if [ ! -f "dist/index.html" ]; then
    echo "❌ index.html n'existe pas dans dist/"
    exit 1
fi

echo "✅ Build réussi !"
echo "📁 Contenu de dist/:"
ls -la dist/


