#!/usr/bin/env python
"""
Script temporaire pour tester le téléchargement des tuiles pour la zone 40
"""
import os
import sys
import django

# Configuration Django
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from api.models import ZoneAnalyse, TuileZone
from api.services import CultureIdentificationService
from api.utils import get_years_window

def test_telechargement_zone_40():
    """Test le téléchargement des tuiles pour la zone 40"""
    print("="*80)
    print("TEST TÉLÉCHARGEMENT TUILES - ZONE 40")
    print("="*80)
    
    try:
        # Récupérer la zone 40
        zone = ZoneAnalyse.objects.get(id=40)
        print(f"✅ Zone 40 trouvée: {zone.nom or f'Zone {zone.id}'}")
        print(f"   Géométrie: {zone.geometry}")
        
        # Récupérer les années des 5 dernières années
        annees = get_years_window()
        print(f"📅 Années à traiter: {annees}")
        
        # Créer le service
        service = CultureIdentificationService()
        
        # Pour chaque année, télécharger les tuiles
        for annee in annees:
            print(f"\n{'='*80}")
            print(f"ANNÉE {annee}")
            print(f"{'='*80}")
            
            # Vérifier les tuiles existantes
            tuiles_existantes = TuileZone.objects.filter(zone=zone, annee=annee)
            print(f"📦 Tuiles existantes pour l'année {annee}: {tuiles_existantes.count()}")
            
            if tuiles_existantes.exists():
                print(f"   Dates avec tuiles: {set(tuiles_existantes.values_list('date_debut', flat=True))}")
            
            # Télécharger les tuiles
            print(f"\n🚀 Lancement du téléchargement des tuiles pour l'année {annee}...")
            resultats = service.telecharger_tuiles_completes_zone(
                zone=zone,
                annee=annee,
                resolution=10,
                force=False  # Ne pas forcer si les tuiles existent déjà
            )
            
            print(f"\n✅ Résultats pour l'année {annee}:")
            print(f"   Nombre de dates: {len(resultats)}")
            print(f"   Total tuiles: {sum(resultats.values())}")
            
            for date_str, nb_tuiles in resultats.items():
                print(f"   - {date_str}: {nb_tuiles} tuile(s)")
            
            # Vérifier les tuiles après téléchargement
            tuiles_apres = TuileZone.objects.filter(zone=zone, annee=annee)
            print(f"\n📦 Tuiles après téléchargement: {tuiles_apres.count()}")
            
            if tuiles_apres.exists():
                print(f"   Dates avec tuiles: {sorted(set(tuiles_apres.values_list('date_debut', flat=True)))}")
                print(f"   Bandes disponibles: {sorted(set(tuiles_apres.values_list('nom_bande', flat=True)))}")
        
        print(f"\n{'='*80}")
        print("TEST TERMINÉ")
        print(f"{'='*80}")
        
    except ZoneAnalyse.DoesNotExist:
        print(f"❌ Zone 40 non trouvée")
    except Exception as e:
        print(f"❌ ERREUR: {e}")
        import traceback
        traceback.print_exc()

if __name__ == '__main__':
    test_telechargement_zone_40()
