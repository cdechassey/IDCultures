#!/usr/bin/env python
"""
Script rapide pour tester le téléchargement d'une seule tuile pour la zone 40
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
from api.utils import get_reference_year

def test_telechargement_zone_40_rapide():
    """Test rapide : télécharge seulement les tuiles pour l'année de référence"""
    print("="*80)
    print("TEST RAPIDE TÉLÉCHARGEMENT TUILES - ZONE 40")
    print("="*80)
    
    try:
        # Récupérer la zone 40
        zone = ZoneAnalyse.objects.get(id=40)
        print(f"✅ Zone 40 trouvée: {zone.nom or f'Zone {zone.id}'}")
        
        # Utiliser seulement l'année de référence
        annee = get_reference_year()
        print(f"📅 Année à traiter: {annee}")
        
        # Créer le service
        service = CultureIdentificationService()
        
        # Vérifier les tuiles existantes
        tuiles_existantes = TuileZone.objects.filter(zone=zone, annee=annee)
        print(f"📦 Tuiles existantes pour l'année {annee}: {tuiles_existantes.count()}")
        
        if tuiles_existantes.exists():
            dates = sorted(set(tuiles_existantes.values_list('date_debut', flat=True)))
            print(f"   Dates avec tuiles: {dates[:5]}..." if len(dates) > 5 else f"   Dates avec tuiles: {dates}")
            bandes = sorted(set(tuiles_existantes.values_list('nom_bande', flat=True)))
            print(f"   Bandes disponibles: {bandes}")
        
        # Télécharger les tuiles avec force=False pour ne pas retélécharger
        print(f"\n🚀 Lancement du téléchargement des tuiles pour l'année {annee}...")
        print(f"   (force=False, donc les tuiles existantes seront ignorées)")
        resultats = service.telecharger_tuiles_completes_zone(
            zone=zone,
            annee=annee,
            resolution=10,
            force=False  # Ne pas forcer si les tuiles existent déjà
        )
        
        print(f"\n✅ Résultats pour l'année {annee}:")
        print(f"   Nombre de dates: {len(resultats)}")
        print(f"   Total tuiles: {sum(resultats.values())}")
        
        for date_str, nb_tuiles in list(resultats.items())[:10]:  # Afficher seulement les 10 premières
            print(f"   - {date_str}: {nb_tuiles} tuile(s)")
        
        if len(resultats) > 10:
            print(f"   ... et {len(resultats) - 10} autre(s) date(s)")
        
        # Vérifier les tuiles après téléchargement
        tuiles_apres = TuileZone.objects.filter(zone=zone, annee=annee)
        print(f"\n📦 Tuiles après téléchargement: {tuiles_apres.count()}")
        
        if tuiles_apres.exists():
            dates = sorted(set(tuiles_apres.values_list('date_debut', flat=True)))
            print(f"   Dates avec tuiles: {len(dates)} date(s) unique(s)")
            bandes = sorted(set(tuiles_apres.values_list('nom_bande', flat=True)))
            print(f"   Bandes disponibles: {bandes}")
            
            # Vérifier que les fichiers existent
            tuiles_avec_fichier = tuiles_apres.filter(fichier__isnull=False).exclude(fichier='')
            print(f"   Tuiles avec fichier: {tuiles_avec_fichier.count()}")
            
            if tuiles_avec_fichier.exists():
                # Vérifier que les fichiers existent physiquement
                import os
                from django.conf import settings
                fichiers_existants = 0
                for tuile in tuiles_avec_fichier[:10]:  # Vérifier seulement les 10 premières
                    try:
                        if tuile.fichier and os.path.exists(tuile.fichier.path):
                            fichiers_existants += 1
                    except:
                        pass
                print(f"   Fichiers physiquement présents (échantillon de 10): {fichiers_existants}/10")
        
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
    test_telechargement_zone_40_rapide()
