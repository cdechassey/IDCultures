"""
Commande Django pour tester l'API RPG avec l'année 2025
"""
from django.core.management.base import BaseCommand
import requests
import json


class Command(BaseCommand):
    help = 'Teste l\'API RPG pour vérifier les données disponibles pour 2024 et 2025'

    def add_arguments(self, parser):
        parser.add_argument(
            '--parcelle-id',
            type=str,
            default='6953653',
            help='ID de la parcelle à rechercher (défaut: 6953653)'
        )

    def handle(self, *args, **options):
        parcelle_id = options['parcelle_id']
        api_url = 'https://apicarto.ign.fr/api/rpg/v1'
        
        # Géométrie de test pour la Moselle (département 58)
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
        
        self.stdout.write(self.style.SUCCESS('='*60))
        self.stdout.write(self.style.SUCCESS('TEST API RPG - Vérification année 2025'))
        self.stdout.write(self.style.SUCCESS('='*60))
        self.stdout.write(f"Parcelle recherchée: {parcelle_id}\n")
        
        # Test 1: Sans année (pour voir toutes les années disponibles)
        self.stdout.write(self.style.WARNING('\n' + '='*60))
        self.stdout.write(self.style.WARNING('Test 1: Sans année spécifiée'))
        self.stdout.write(self.style.WARNING('='*60))
        resultat_sans_annee = self._test_api(api_url, geometry, None, parcelle_id)
        
        # Test 2: Année 2024
        self.stdout.write(self.style.WARNING('\n' + '='*60))
        self.stdout.write(self.style.WARNING('Test 2: Année 2024'))
        self.stdout.write(self.style.WARNING('='*60))
        resultat_2024 = self._test_api(api_url, geometry, 2024, parcelle_id)
        
        # Test 3: Année 2025
        self.stdout.write(self.style.WARNING('\n' + '='*60))
        self.stdout.write(self.style.WARNING('Test 3: Année 2025'))
        self.stdout.write(self.style.WARNING('='*60))
        resultat_2025 = self._test_api(api_url, geometry, 2025, parcelle_id)
        
        # Résumé
        self.stdout.write(self.style.SUCCESS('\n' + '='*60))
        self.stdout.write(self.style.SUCCESS('RÉSUMÉ'))
        self.stdout.write(self.style.SUCCESS('='*60))
        
        if resultat_sans_annee.get('success'):
            self.stdout.write(self.style.SUCCESS('✅ Test sans année: OK'))
            if resultat_sans_annee.get('annees_disponibles'):
                self.stdout.write(f"   Années disponibles: {resultat_sans_annee['annees_disponibles']}")
        else:
            self.stdout.write(self.style.ERROR('❌ Test sans année: Échec'))
        
        if resultat_2024.get('success'):
            self.stdout.write(self.style.SUCCESS(f"\n✅ Test 2024: OK - {resultat_2024.get('nombre_parcelles', 0)} parcelle(s)"))
            if resultat_2024.get('parcelle_trouvee'):
                self.stdout.write(self.style.SUCCESS('   ✅ Parcelle trouvée'))
            else:
                self.stdout.write(self.style.WARNING('   ⚠️  Parcelle non trouvée'))
        else:
            self.stdout.write(self.style.ERROR('\n❌ Test 2024: Échec'))
        
        if resultat_2025.get('success'):
            self.stdout.write(self.style.SUCCESS(f"\n✅ Test 2025: OK - {resultat_2025.get('nombre_parcelles', 0)} parcelle(s)"))
            if resultat_2025.get('parcelle_trouvee'):
                self.stdout.write(self.style.SUCCESS('   ✅ Parcelle trouvée'))
            else:
                self.stdout.write(self.style.WARNING('   ⚠️  Parcelle non trouvée'))
        else:
            self.stdout.write(self.style.ERROR('\n❌ Test 2025: Échec'))
        
        # Conclusion
        self.stdout.write(self.style.SUCCESS('\n' + '='*60))
        if resultat_2025.get('success') and resultat_2025.get('nombre_parcelles', 0) > 0:
            self.stdout.write(self.style.WARNING('⚠️  CONCLUSION: L\'API RPG retourne des données pour 2025!'))
            self.stdout.write(self.style.WARNING('   Il semble que le RPG ne s\'arrête pas en 2024 comme prévu.'))
        elif resultat_2024.get('success') and resultat_2024.get('nombre_parcelles', 0) > 0:
            self.stdout.write(self.style.SUCCESS('✅ CONCLUSION: L\'API RPG retourne des données pour 2024 uniquement.'))
            self.stdout.write(self.style.SUCCESS('   Pas de données pour 2025 (comme attendu).'))
        else:
            self.stdout.write(self.style.WARNING('⚠️  CONCLUSION: Résultats inattendus. Vérifier les logs ci-dessus.'))
        self.stdout.write(self.style.SUCCESS('='*60 + '\n'))
    
    def _test_api(self, api_url, geometry, annee, parcelle_id):
        """Teste l'API RPG pour une année donnée"""
        body = {
            'geom': geometry
        }
        
        if annee:
            body['annee'] = str(annee)
            self.stdout.write(f"Test avec année: {annee}")
        else:
            self.stdout.write("Test sans année spécifiée (toutes les années)")
        
        headers = {
            'Content-Type': 'application/json'
        }
        
        try:
            response = requests.post(
                api_url,
                json=body,
                headers=headers,
                timeout=30
            )
            
            self.stdout.write(f"Status Code: {response.status_code}")
            
            if response.status_code == 200:
                data = response.json()
                features = data.get('features', [])
                
                self.stdout.write(self.style.SUCCESS(f"✅ Réponse OK - {len(features)} parcelle(s) trouvée(s)"))
                
                # Analyser les années disponibles si pas d'année spécifiée
                annees_trouvees = set()
                if not annee:
                    for feature in features:
                        props = feature.get('properties', {})
                        campagne = props.get('campagne') or props.get('annee')
                        if campagne:
                            annees_trouvees.add(campagne)
                    if annees_trouvees:
                        self.stdout.write(f"📅 Années trouvées: {sorted(annees_trouvees)}")
                
                # Chercher la parcelle spécifique
                parcelle_trouvee = False
                for feature in features:
                    props = feature.get('properties', {})
                    id_parcel = props.get('id_parcel') or props.get('id_parcelle', '')
                    
                    # Vérifier si c'est la parcelle recherchée
                    if parcelle_id in str(id_parcel) or parcelle_id in str(props):
                        parcelle_trouvee = True
                        campagne = props.get('campagne') or props.get('annee', 'N/A')
                        self.stdout.write(self.style.SUCCESS(f"\n🎯 Parcelle {parcelle_id} trouvée!"))
                        self.stdout.write(f"   ID: {id_parcel}")
                        self.stdout.write(f"   Campagne/Année: {campagne}")
                        self.stdout.write(f"   Code culture: {props.get('code_cultu', 'N/A')}")
                        self.stdout.write(f"   Culture D1: {props.get('culture_d1', 'N/A')}")
                        self.stdout.write(f"   Culture D2: {props.get('culture_d2', 'N/A')}")
                        self.stdout.write(f"   Surface: {props.get('surf_parc', 'N/A')}")
                
                if not parcelle_trouvee and len(features) > 0:
                    self.stdout.write(self.style.WARNING(f"\n⚠️  Parcelle {parcelle_id} non trouvée dans les résultats"))
                    self.stdout.write("Exemples de parcelles trouvées:")
                    for i, feature in enumerate(features[:5]):  # Afficher les 5 premières
                        props = feature.get('properties', {})
                        self.stdout.write(f"  {i+1}. ID: {props.get('id_parcel', 'N/A')}, "
                                        f"Campagne: {props.get('campagne', 'N/A')}, "
                                        f"Culture: {props.get('culture_d1', 'N/A')}")
                
                return {
                    'success': True,
                    'annee': annee,
                    'nombre_parcelles': len(features),
                    'parcelle_trouvee': parcelle_trouvee,
                    'annees_disponibles': sorted(annees_trouvees) if annees_trouvees else None
                }
            else:
                self.stdout.write(self.style.ERROR(f"❌ Erreur: {response.status_code}"))
                self.stdout.write(f"Response: {response.text[:200]}")
                return {
                    'success': False,
                    'annee': annee,
                    'status_code': response.status_code,
                    'error': response.text[:200]
                }
                
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"❌ Exception: {e}"))
            import traceback
            self.stdout.write(traceback.format_exc())
            return {
                'success': False,
                'annee': annee,
                'error': str(e)
            }





















