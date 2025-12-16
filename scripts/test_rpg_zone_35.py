#!/usr/bin/env python
"""
Script de test pour diagnostiquer le téléchargement des parcelles RPG pour la zone 35
Vérifie la pagination de l'API Carto IGN et compte le nombre total de parcelles
"""
import os
import sys
import django
import json
import requests
from pathlib import Path

# Ajouter le répertoire parent au path
sys.path.insert(0, str(Path(__file__).parent.parent))

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from api.models import ZoneAnalyse
from django.contrib.gis.geos import GEOSGeometry


def test_rpg_api_pagination(zone_id, annee=None):
    """
    Teste l'API Carto IGN RPG avec gestion de la pagination
    """
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id)
    except ZoneAnalyse.DoesNotExist:
        print(f"❌ Zone {zone_id} introuvable")
        return
    
    print(f"=== Test téléchargement RPG Zone {zone_id} ===\n")
    print(f"Zone: {zone.nom or f'Zone {zone_id}'}")
    print(f"Année: {annee or 'Toutes'}\n")
    
    if not zone.geometry:
        print("❌ Zone sans géométrie")
        return
    
    # Préparer la requête
    api_base_url = 'https://apicarto.ign.fr/api/rpg/v1'
    geometry_data = json.loads(zone.geometry.geojson)
    
    body = {
        'geom': geometry_data
    }
    
    # Ne pas envoyer 'annee' si elle n'est pas spécifiée (l'API peut rejeter None)
    if annee is not None:
        body['annee'] = str(annee)
    
    headers = {
        'Content-Type': 'application/json'
    }
    
    print(f"📡 Requête API Carto IGN RPG...")
    print(f"   URL: {api_base_url}")
    print(f"   Zone bbox: {list(zone.geometry.extent)}\n")
    
    # Première requête
    all_features = []
    page = 0
    max_results_per_page = 1000  # Limite supposée de l'API
    
    while True:
        # Essayer avec pagination si l'API le supporte
        # L'API Carto IGN peut utiliser des paramètres de pagination
        # Vérifier dans les headers de réponse ou dans la réponse JSON
        
        current_body = body.copy()
        # Certaines APIs utilisent 'page' et 'limit', d'autres 'offset' et 'limit'
        # Testons plusieurs approches
        
        if page > 0:
            # L'API Carto IGN utilise _start (et optionnellement _limit) pour la pagination
            current_body['_start'] = page * max_results_per_page
            current_body['_limit'] = max_results_per_page
            print(f"   🔄 Tentative pagination avec _start={current_body['_start']}, _limit={current_body['_limit']}")
        
        try:
            response = requests.post(
                api_base_url,
                json=current_body,
                headers=headers,
                timeout=60
            )
            
            print(f"📥 Page {page + 1}: Status {response.status_code}")
            
            if response.status_code != 200:
                print(f"   ❌ Erreur: {response.status_code}")
                print(f"   Réponse: {response.text[:500]}")
                break
            
            data = response.json()
            features = data.get('features', [])
            
            print(f"   ✅ {len(features)} parcelles reçues")
            
            if not features:
                # Plus de résultats
                break
            
            all_features.extend(features)
            
            # Vérifier s'il y a une indication de pagination dans la réponse
            # Certaines APIs retournent un champ 'total' ou 'count' ou 'next'
            # L'API Carto IGN peut aussi utiliser des headers HTTP pour la pagination
            total_count = data.get('total') or data.get('count') or data.get('numberMatched')
            has_next = data.get('next') or data.get('hasMore')
            
            # Vérifier aussi les headers de réponse pour des liens de pagination
            link_header = response.headers.get('Link', '')
            if link_header and 'rel="next"' in link_header:
                has_next = True
                print(f"   🔗 Lien 'next' trouvé dans les headers")
            
            if total_count:
                print(f"   📊 Total indiqué par l'API: {total_count}")
                if len(all_features) >= total_count:
                    print(f"   ✅ Toutes les parcelles récupérées ({len(all_features)}/{total_count})")
                    break
            
            if has_next is False and not link_header:
                # L'API indique qu'il n'y a plus de résultats
                break
            
            # Afficher les clés disponibles dans la réponse pour debug
            if page == 0:
                print(f"   🔍 Clés disponibles dans la réponse: {list(data.keys())}")
                if 'numberMatched' in data:
                    print(f"   📊 numberMatched: {data['numberMatched']}")
                if 'numberReturned' in data:
                    print(f"   📊 numberReturned: {data['numberReturned']}")
                if 'links' in data:
                    print(f"   🔗 Links disponibles: {data['links']}")
                    # Chercher un lien "next" pour la pagination
                    for link in data.get('links', []):
                        if link.get('rel') == 'next':
                            print(f"   ✅ Lien 'next' trouvé: {link.get('href')}")
            
            # Si on a reçu moins que la limite, c'est probablement la dernière page
            if len(features) < max_results_per_page:
                print(f"   ✅ Dernière page (moins de {max_results_per_page} résultats)")
                break
            
            page += 1
            
            # Sécurité : limiter à 10 pages pour éviter les boucles infinies
            if page >= 10:
                print(f"   ⚠️ Limite de sécurité atteinte (10 pages)")
                break
                
        except Exception as e:
            print(f"   ❌ Erreur lors de la requête: {e}")
            import traceback
            traceback.print_exc()
            break
    
    print(f"\n=== Résultats ===\n")
    print(f"Total parcelles récupérées: {len(all_features)}")
    print(f"Nombre de pages: {page + 1}\n")
    
    # Analyser les données
    if all_features:
        print(f"📊 Analyse des parcelles:\n")
        
        # Compter par année si disponible
        annees_parcelles = {}
        for feature in all_features:
            props = feature.get('properties', {})
            annee_parc = props.get('campagne') or props.get('annee') or annee or 'N/A'
            if annee_parc not in annees_parcelles:
                annees_parcelles[annee_parc] = 0
            annees_parcelles[annee_parc] += 1
        
        for an, count in sorted(annees_parcelles.items()):
            print(f"   Année {an}: {count} parcelle(s)")
        
        # Vérifier les doublons
        codes_parcelles = set()
        for feature in all_features:
            props = feature.get('properties', {})
            code = props.get('id_parcel') or props.get('id_parcelle') or f"RPG_{len(codes_parcelles)}"
            codes_parcelles.add(code)
        
        print(f"\n   Codes uniques: {len(codes_parcelles)}")
        if len(codes_parcelles) < len(all_features):
            print(f"   ⚠️ {len(all_features) - len(codes_parcelles)} doublon(s) détecté(s)")
    
    # Comparer avec la méthode actuelle (sans pagination)
    print(f"\n=== Comparaison avec méthode actuelle ===\n")
    from api.services import TelepacService
    telepac_service = TelepacService()
    parcelles_actuelles = telepac_service.chercher_parcelles_api(zone, annee)
    
    print(f"Méthode actuelle (sans pagination): {len(parcelles_actuelles)} parcelles")
    print(f"Méthode avec pagination: {len(all_features)} parcelles")
    
    if len(all_features) > len(parcelles_actuelles):
        print(f"\n⚠️ PROBLÈME DÉTECTÉ: {len(all_features) - len(parcelles_actuelles)} parcelles manquantes!")
        print(f"   L'API retourne plus de résultats avec pagination.")
    elif len(all_features) == len(parcelles_actuelles):
        print(f"\n✅ Pas de différence (ou pagination non nécessaire)")
    else:
        print(f"\n⚠️ Incohérence: pagination retourne moins de résultats")
    
    # Sauvegarder les résultats dans un fichier pour analyse
    output_file = f"test_rpg_zone_{zone_id}_results.json"
    with open(output_file, 'w') as f:
        json.dump({
            'zone_id': zone_id,
            'annee': annee,
            'total_parcelles': len(all_features),
            'pages': page + 1,
            'parcelles_actuelles': len(parcelles_actuelles),
            'features_sample': all_features[:10] if all_features else []  # Échantillon
        }, f, indent=2, default=str)
    
    print(f"\n💾 Résultats sauvegardés dans: {output_file}")


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Test téléchargement RPG zone 35')
    parser.add_argument('--zone-id', type=int, default=35, help='ID de la zone (défaut: 35)')
    parser.add_argument('--annee', type=int, help='Année spécifique (optionnel)')
    args = parser.parse_args()
    
    test_rpg_api_pagination(args.zone_id, args.annee)


if __name__ == '__main__':
    main()

