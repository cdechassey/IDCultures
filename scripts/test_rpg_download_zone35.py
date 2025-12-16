#!/usr/bin/env python
"""
Script de diagnostic pour tester le téléchargement des parcelles RPG
pour la zone 35 et identifier les problèmes potentiels
"""
import os
import sys
import django
import argparse
from pathlib import Path

# Ajouter le répertoire parent au path
sys.path.insert(0, str(Path(__file__).parent.parent))

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from api.models import ZoneAnalyse, TelepacParcelle
from api.services import TelepacService
import requests
import json
from django.contrib.gis.geos import GEOSGeometry


def test_api_direct(zone, annee):
    """Teste l'API Carto IGN directement pour voir combien de parcelles sont retournées"""
    print(f"\n=== Test API Carto IGN directe ===\n")
    
    api_base_url = 'https://apicarto.ign.fr/api/rpg/v1'
    geometry_data = json.loads(zone.geometry.geojson)
    
    body = {
        'geom': geometry_data
    }
    
    if annee:
        body['annee'] = str(annee)
    
    headers = {
        'Content-Type': 'application/json'
    }
    
    print(f"Requête API:")
    print(f"  URL: {api_base_url}")
    print(f"  Zone: {zone.id} - {zone.nom}")
    print(f"  Année: {annee}")
    print(f"  Bbox zone: {list(zone.geometry.extent)}")
    print(f"  Surface zone: {zone.geometry.area:.2f} m²\n")
    
    try:
        response = requests.post(
            api_base_url,
            json=body,
            headers=headers,
            timeout=60  # Timeout plus long pour les grandes zones
        )
        
        print(f"Réponse API:")
        print(f"  Status code: {response.status_code}")
        print(f"  Headers: {dict(response.headers)}\n")
        
        if response.status_code == 200:
            data = response.json()
            features = data.get('features', [])
            
            print(f"✅ Réponse reçue:")
            print(f"  Nombre de features: {len(features)}")
            
            # Vérifier s'il y a des métadonnées de pagination
            if 'numberReturned' in data:
                print(f"  numberReturned: {data['numberReturned']}")
            if 'numberMatched' in data:
                print(f"  numberMatched: {data['numberMatched']}")
            if 'exceededTransferLimit' in data:
                print(f"  ⚠️ exceededTransferLimit: {data['exceededTransferLimit']}")
            
            # Analyser les features
            if features:
                print(f"\n  Première feature:")
                first_feature = features[0]
                print(f"    Properties: {list(first_feature.get('properties', {}).keys())}")
                print(f"    Geometry type: {first_feature.get('geometry', {}).get('type')}")
            
            # Compter les parcelles uniques
            codes_parcelles = set()
            for feature in features:
                props = feature.get('properties', {})
                id_parcel = props.get('id_parcel') or props.get('id_parcelle') or None
                if id_parcel:
                    codes_parcelles.add(id_parcel)
            
            print(f"\n  Parcelles uniques (par code): {len(codes_parcelles)}")
            
            return len(features), len(codes_parcelles), data
        else:
            print(f"❌ Erreur API: {response.status_code}")
            print(f"  Réponse: {response.text[:500]}")
            return 0, 0, None
            
    except Exception as e:
        print(f"❌ Exception lors de l'appel API: {e}")
        import traceback
        traceback.print_exc()
        return 0, 0, None


def test_service_methods(zone, annee):
    """Teste les méthodes du service TelepacService"""
    print(f"\n=== Test méthodes TelepacService ===\n")
    
    service = TelepacService()
    
    # Test chercher_parcelles_api
    print(f"1. Test chercher_parcelles_api:")
    parcelles_api = service.chercher_parcelles_api(zone, annee)
    print(f"   Résultat: {len(parcelles_api)} parcelles trouvées")
    
    # Test chercher_parcelles_local
    print(f"\n2. Test chercher_parcelles_local:")
    parcelles_local = service.chercher_parcelles_local(zone, annee)
    print(f"   Résultat: {len(parcelles_local)} parcelles trouvées")
    
    # Test chercher_parcelles (combiné)
    print(f"\n3. Test chercher_parcelles (combiné):")
    parcelles_combine = service.chercher_parcelles(zone, annee, utiliser_api=True)
    print(f"   Résultat: {len(parcelles_combine)} parcelles trouvées")
    print(f"   - Local: {len([p for p in parcelles_combine if p.get('source') == 'local'])}")
    print(f"   - API: {len([p for p in parcelles_combine if p.get('source') == 'api_ign'])}")
    
    # Test enregistrer_parcelles_zone
    print(f"\n4. Test enregistrer_parcelles_zone:")
    resultat = service.enregistrer_parcelles_zone(zone, [annee], forcer_mise_a_jour=False)
    print(f"   Parcelles enregistrées: {len(resultat['enregistrees'])}")
    print(f"   Parcelles mises à jour: {len(resultat['mises_a_jour'])}")
    print(f"   Total: {resultat['total']}")
    
    return parcelles_api, parcelles_local, parcelles_combine, resultat


def check_database(zone, annee):
    """Vérifie ce qui est enregistré en base de données"""
    print(f"\n=== Vérification base de données ===\n")
    
    # Parcelles qui intersectent la zone
    parcelles_db = TelepacParcelle.objects.filter(
        geometry__intersects=zone.geometry,
        annee=annee
    )
    
    print(f"Parcelles en base (intersectent zone, année {annee}):")
    print(f"  Total: {parcelles_db.count()}")
    
    # Statistiques
    if parcelles_db.exists():
        surfaces = [p.surface for p in parcelles_db if p.surface]
        print(f"  Surface totale: {sum(surfaces):.2f} ha")
        print(f"  Surface moyenne: {sum(surfaces)/len(surfaces):.2f} ha" if surfaces else "  N/A")
        print(f"  Surface min: {min(surfaces):.2f} ha" if surfaces else "  N/A")
        print(f"  Surface max: {max(surfaces):.2f} ha" if surfaces else "  N/A")
        
        # Cultures uniques
        cultures = parcelles_db.values_list('code_culture', flat=True).distinct()
        print(f"  Cultures uniques: {len([c for c in cultures if c])}")
    
    return parcelles_db


def main():
    parser = argparse.ArgumentParser(description='Test téléchargement parcelles RPG zone 35')
    parser.add_argument('--zone-id', type=int, default=35, help='ID de la zone (défaut: 35)')
    parser.add_argument('--annee', type=int, help='Année à tester (défaut: année courante)')
    parser.add_argument('--compare', action='store_true', help='Comparer API vs base de données')
    args = parser.parse_args()
    
    try:
        zone = ZoneAnalyse.objects.get(pk=args.zone_id)
    except ZoneAnalyse.DoesNotExist:
        print(f"❌ Zone {args.zone_id} introuvable")
        return
    
    if args.annee is None:
        from datetime import date
        args.annee = date.today().year
    
    print(f"=== Diagnostic téléchargement parcelles RPG ===\n")
    print(f"Zone ID: {zone.id}")
    print(f"Zone nom: {zone.nom}")
    print(f"Année: {args.annee}\n")
    
    if not zone.geometry:
        print("❌ Zone sans géométrie")
        return
    
    zone_extent = zone.geometry.extent
    print(f"Zone bbox: {zone_extent}")
    print(f"Surface zone: {zone.geometry.area:.2f} m² ({zone.geometry.area / 10000:.2f} ha)\n")
    
    # Test 1: API directe
    nb_features_api, nb_parcelles_uniques_api, api_data = test_api_direct(zone, args.annee)
    
    # Test 2: Méthodes du service
    parcelles_api, parcelles_local, parcelles_combine, resultat_enregistrement = test_service_methods(zone, args.annee)
    
    # Test 3: Base de données
    parcelles_db = check_database(zone, args.annee)
    
    # Comparaison
    if args.compare:
        print(f"\n=== Comparaison API vs Base de données ===\n")
        print(f"API directe:")
        print(f"  Features retournées: {nb_features_api}")
        print(f"  Parcelles uniques: {nb_parcelles_uniques_api}")
        
        print(f"\nService chercher_parcelles_api:")
        print(f"  Parcelles trouvées: {len(parcelles_api)}")
        
        print(f"\nBase de données:")
        print(f"  Parcelles enregistrées: {parcelles_db.count()}")
        
        # Vérifier les différences
        codes_api = set([p.get('code_parcelle') for p in parcelles_api])
        codes_db = set([p.code_parcelle for p in parcelles_db])
        
        print(f"\nDifférences:")
        print(f"  Dans API mais pas en DB: {len(codes_api - codes_db)}")
        print(f"  Dans DB mais pas en API: {len(codes_db - codes_api)}")
        
        if codes_api - codes_db:
            print(f"\n  ⚠️ Parcelles manquantes en DB (exemples):")
            for code in list(codes_api - codes_db)[:10]:
                print(f"    - {code}")
        
        if codes_db - codes_api:
            print(f"\n  ⚠️ Parcelles en DB mais pas dans API (exemples):")
            for code in list(codes_db - codes_api)[:10]:
                print(f"    - {code}")
    
    # Vérifier les limites de l'API
    if api_data:
        print(f"\n=== Vérification limites API ===\n")
        if 'exceededTransferLimit' in api_data and api_data['exceededTransferLimit']:
            print(f"⚠️ ATTENTION: L'API a dépassé la limite de transfert!")
            print(f"   Toutes les parcelles n'ont peut-être pas été retournées.")
            if 'numberMatched' in api_data:
                print(f"   Nombre total de parcelles correspondantes: {api_data['numberMatched']}")
                print(f"   Nombre retourné: {api_data.get('numberReturned', len(api_data.get('features', [])))}")
        else:
            print(f"✅ Aucune limite de transfert détectée")
    
    print(f"\n=== Résumé ===\n")
    print(f"Zone: {zone.id} - {zone.nom}")
    print(f"Année: {args.annee}")
    print(f"API directe - Features: {nb_features_api}, Parcelles uniques: {nb_parcelles_uniques_api}")
    print(f"Service API: {len(parcelles_api)} parcelles")
    print(f"Service Local: {len(parcelles_local)} parcelles")
    print(f"Service Combiné: {len(parcelles_combine)} parcelles")
    print(f"Enregistrées en DB: {resultat_enregistrement['total']}")
    print(f"En base (intersectent zone): {parcelles_db.count()}")


if __name__ == '__main__':
    main()

