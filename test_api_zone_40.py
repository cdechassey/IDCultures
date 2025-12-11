#!/usr/bin/env python
"""
Script pour tester le téléchargement des tuiles via l'API pour la zone 40
"""
import requests
import json

API_BASE = "http://localhost:8000/api"

def test_telecharger_tuiles_zone_40():
    """Test le téléchargement des tuiles via l'API pour la zone 40"""
    print("="*80)
    print("TEST API - TÉLÉCHARGEMENT TUILES ZONE 40")
    print("="*80)
    
    zone_id = 40
    
    # Test 1: Télécharger les tuiles pour l'année 2024
    print(f"\n1. Téléchargement des tuiles pour la zone {zone_id}, année 2024...")
    try:
        response = requests.post(
            f"{API_BASE}/zones/{zone_id}/telecharger_tuiles/",
            json={
                'annee': 2024,
                'resolution': 10,
                'force': False
            },
            headers={'Content-Type': 'application/json'},
            timeout=300  # 5 minutes timeout
        )
        
        if response.status_code == 200:
            data = response.json()
            print(f"✅ Succès!")
            print(f"   Année: {data.get('annee')}")
            print(f"   Nombre de dates: {data.get('nombre_dates')}")
            print(f"   Total tuiles: {data.get('total_tuiles')}")
            print(f"   Résultats par date:")
            for date_str, nb_tuiles in data.get('resultats', {}).items():
                print(f"     - {date_str}: {nb_tuiles} tuile(s)")
        else:
            print(f"❌ Erreur HTTP {response.status_code}")
            print(f"   Réponse: {response.text}")
    except Exception as e:
        print(f"❌ Erreur: {e}")
        import traceback
        traceback.print_exc()
    
    # Test 2: Vérifier les tuiles téléchargées
    print(f"\n2. Vérification des tuiles téléchargées...")
    try:
        response = requests.get(
            f"{API_BASE}/zones/{zone_id}/parcelles/?annee=2024",
            headers={'Content-Type': 'application/json'}
        )
        
        if response.status_code == 200:
            data = response.json()
            total = data.get('total') or data.get('count', 0)
            print(f"✅ {total} parcelle(s) trouvée(s)")
        else:
            print(f"⚠️ Erreur HTTP {response.status_code}")
    except Exception as e:
        print(f"❌ Erreur: {e}")
    
    print(f"\n{'='*80}")
    print("TEST TERMINÉ")
    print(f"{'='*80}")

if __name__ == '__main__':
    test_telecharger_tuiles_zone_40()
