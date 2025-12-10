#!/usr/bin/env python
"""
Script de test pour vérifier les données RPG pour l'année 2025
Teste l'API Carto IGN directement avec une parcelle spécifique
"""
import requests
import json
import sys

# Code de la parcelle mentionnée par l'utilisateur
CODE_PARCelle = "RPG_58_6953653_2024"

def test_api_rpg_annee(annee):
    """Teste l'API Carto IGN pour une année donnée"""
    api_url = 'https://apicarto.ign.fr/api/rpg/v1'
    
    # Créer une géométrie de test (un petit rectangle autour de la zone 58 - Moselle)
    # Coordonnées approximatives pour la Moselle (département 58)
    # On utilise un rectangle assez large pour capturer la parcelle
    geometry = {
        "type": "Polygon",
        "coordinates": [[
            [5.5, 48.5],  # Coin sud-ouest
            [7.5, 48.5],  # Coin sud-est
            [7.5, 50.0],  # Coin nord-est
            [5.5, 50.0],  # Coin nord-ouest
            [5.5, 48.5]   # Retour au point de départ
        ]]
    }
    
    body = {
        'geom': geometry,
        'annee': str(annee)
    }
    
    headers = {
        'Content-Type': 'application/json'
    }
    
    print(f"\n{'='*60}")
    print(f"Test API RPG pour l'année {annee}")
    print(f"{'='*60}")
    print(f"URL: {api_url}")
    print(f"Body: {json.dumps(body, indent=2)}")
    
    try:
        response = requests.post(
            api_url,
            json=body,
            headers=headers,
            timeout=30
        )
        
        print(f"\nStatus Code: {response.status_code}")
        
        if response.status_code == 200:
            data = response.json()
            features = data.get('features', [])
            
            print(f"\n✅ Réponse OK - {len(features)} parcelle(s) trouvée(s)")
            
            # Chercher la parcelle spécifique
            parcelle_trouvee = False
            for feature in features:
                props = feature.get('properties', {})
                id_parcel = props.get('id_parcel') or props.get('id_parcelle', '')
                campagne = props.get('campagne') or props.get('annee', '')
                
                # Vérifier si c'est la parcelle recherchée
                if '6953653' in str(id_parcel) or '6953653' in str(props):
                    parcelle_trouvee = True
                    print(f"\n🎯 Parcelle trouvée!")
                    print(f"   ID: {id_parcel}")
                    print(f"   Campagne/Année: {campagne}")
                    print(f"   Code culture: {props.get('code_cultu', 'N/A')}")
                    print(f"   Culture D1: {props.get('culture_d1', 'N/A')}")
                    print(f"   Culture D2: {props.get('culture_d2', 'N/A')}")
                    print(f"   Surface: {props.get('surf_parc', 'N/A')}")
                    print(f"   Propriétés complètes: {json.dumps(props, indent=2, ensure_ascii=False)}")
            
            if not parcelle_trouvee:
                print(f"\n⚠️  Parcelle 6953653 non trouvée dans les résultats")
                if len(features) > 0:
                    print(f"\nExemples de parcelles trouvées:")
                    for i, feature in enumerate(features[:5]):  # Afficher les 5 premières
                        props = feature.get('properties', {})
                        print(f"  {i+1}. ID: {props.get('id_parcel', 'N/A')}, "
                              f"Campagne: {props.get('campagne', 'N/A')}, "
                              f"Culture: {props.get('culture_d1', 'N/A')}")
            
            return {
                'success': True,
                'annee': annee,
                'nombre_parcelles': len(features),
                'parcelle_trouvee': parcelle_trouvee,
                'data': data
            }
        else:
            print(f"\n❌ Erreur: {response.status_code}")
            print(f"Response: {response.text}")
            return {
                'success': False,
                'annee': annee,
                'status_code': response.status_code,
                'error': response.text
            }
            
    except Exception as e:
        print(f"\n❌ Exception: {e}")
        import traceback
        traceback.print_exc()
        return {
            'success': False,
            'annee': annee,
            'error': str(e)
        }


def test_sans_annee():
    """Teste l'API sans spécifier d'année pour voir toutes les années disponibles"""
    api_url = 'https://apicarto.ign.fr/api/rpg/v1'
    
    geometry = {
        "type": "Polygon",
        "coordinates": [[
            [5.5, 48.5],
            [7.5, 48.5],
            [7.5, 50.0],
            [5.5, 50.0],
            [5.5, 48.5]
        ]]
    }
    
    body = {
        'geom': geometry
        # Pas d'année spécifiée
    }
    
    headers = {
        'Content-Type': 'application/json'
    }
    
    print(f"\n{'='*60}")
    print(f"Test API RPG SANS année spécifiée (toutes les années)")
    print(f"{'='*60}")
    
    try:
        response = requests.post(
            api_url,
            json=body,
            headers=headers,
            timeout=30
        )
        
        print(f"\nStatus Code: {response.status_code}")
        
        if response.status_code == 200:
            data = response.json()
            features = data.get('features', [])
            
            print(f"\n✅ Réponse OK - {len(features)} parcelle(s) trouvée(s)")
            
            # Analyser les années disponibles
            annees_trouvees = set()
            for feature in features:
                props = feature.get('properties', {})
                campagne = props.get('campagne') or props.get('annee')
                if campagne:
                    annees_trouvees.add(campagne)
            
            print(f"\n📅 Années trouvées dans les résultats: {sorted(annees_trouvees)}")
            
            # Chercher la parcelle spécifique
            for feature in features:
                props = feature.get('properties', {})
                id_parcel = props.get('id_parcel') or props.get('id_parcelle', '')
                if '6953653' in str(id_parcel) or '6953653' in str(props):
                    campagne = props.get('campagne') or props.get('annee', 'N/A')
                    print(f"\n🎯 Parcelle 6953653 trouvée avec campagne/année: {campagne}")
                    print(f"   Propriétés: {json.dumps(props, indent=2, ensure_ascii=False)}")
            
            return {
                'success': True,
                'nombre_parcelles': len(features),
                'annees_disponibles': sorted(annees_trouvees)
            }
        else:
            print(f"\n❌ Erreur: {response.status_code}")
            print(f"Response: {response.text}")
            return {
                'success': False,
                'status_code': response.status_code,
                'error': response.text
            }
            
    except Exception as e:
        print(f"\n❌ Exception: {e}")
        import traceback
        traceback.print_exc()
        return {
            'success': False,
            'error': str(e)
        }


if __name__ == '__main__':
    print("="*60)
    print("TEST API RPG - Vérification année 2025")
    print("="*60)
    print(f"Parcelle recherchée: {CODE_PARCelle}")
    
    # Test 1: Sans année (pour voir toutes les années disponibles)
    resultat_sans_annee = test_sans_annee()
    
    # Test 2: Année 2024
    resultat_2024 = test_api_rpg_annee(2024)
    
    # Test 3: Année 2025
    resultat_2025 = test_api_rpg_annee(2025)
    
    # Résumé
    print(f"\n{'='*60}")
    print("RÉSUMÉ")
    print(f"{'='*60}")
    print(f"Test sans année: {'✅ OK' if resultat_sans_annee.get('success') else '❌ Échec'}")
    if resultat_sans_annee.get('annees_disponibles'):
        print(f"  Années disponibles: {resultat_sans_annee['annees_disponibles']}")
    
    print(f"\nTest 2024: {'✅ OK' if resultat_2024.get('success') else '❌ Échec'}")
    if resultat_2024.get('success'):
        print(f"  Parcelles trouvées: {resultat_2024.get('nombre_parcelles', 0)}")
        print(f"  Parcelle 6953653 trouvée: {'✅ Oui' if resultat_2024.get('parcelle_trouvee') else '❌ Non'}")
    
    print(f"\nTest 2025: {'✅ OK' if resultat_2025.get('success') else '❌ Échec'}")
    if resultat_2025.get('success'):
        print(f"  Parcelles trouvées: {resultat_2025.get('nombre_parcelles', 0)}")
        print(f"  Parcelle 6953653 trouvée: {'✅ Oui' if resultat_2025.get('parcelle_trouvee') else '❌ Non'}")
    
    # Conclusion
    print(f"\n{'='*60}")
    if resultat_2025.get('success') and resultat_2025.get('nombre_parcelles', 0) > 0:
        print("⚠️  CONCLUSION: L'API RPG retourne des données pour 2025!")
        print("   Il semble que le RPG ne s'arrête pas en 2024 comme prévu.")
    elif resultat_2024.get('success') and resultat_2024.get('nombre_parcelles', 0) > 0:
        print("✅ CONCLUSION: L'API RPG retourne des données pour 2024 uniquement.")
        print("   Pas de données pour 2025 (comme attendu).")
    else:
        print("⚠️  CONCLUSION: Résultats inattendus. Vérifier les logs ci-dessus.")
    print(f"{'='*60}\n")











