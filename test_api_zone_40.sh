#!/bin/bash
# Script pour tester le téléchargement des tuiles via l'API pour la zone 40

echo "=========================================="
echo "TEST API - Téléchargement tuiles zone 40"
echo "=========================================="

# Endpoint pour télécharger les tuiles
echo ""
echo "1. Test de l'endpoint télécharger_tuiles pour la zone 40..."
curl -X POST "http://localhost:8000/api/zones/40/telecharger_tuiles/" \
  -H "Content-Type: application/json" \
  -d '{
    "annee": 2024,
    "resolution": 10,
    "force": false
  }' | jq '.'

echo ""
echo "2. Vérification des tuiles téléchargées..."
curl -X GET "http://localhost:8000/api/zones/40/parcelles/?annee=2024" \
  -H "Content-Type: application/json" | jq '.total // .count // "N/A"'

echo ""
echo "=========================================="
echo "TEST TERMINÉ"
echo "=========================================="
