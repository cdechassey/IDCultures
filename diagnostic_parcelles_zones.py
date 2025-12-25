#!/usr/bin/env python3
"""
Script pour diagnostiquer pourquoi les parcelles ne sont pas trouvées pour les analyses.
"""

import os
import sys
import django
from pathlib import Path

# Configuration Django
BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from api.models import TelepacParcelle, ZoneAnalyse
from django.contrib.gis.geos import GEOSGeometry

def diagnostic_parcelles_zones():
    """Diagnostic des parcelles et zones"""
    
    print("="*80)
    print("DIAGNOSTIC PARCELLES ET ZONES")
    print("="*80)
    
    # 1. Vérifier les zones
    zones = ZoneAnalyse.objects.all()
    print(f"\n🗺️  ZONES ({zones.count()}):")
    for zone in zones:
        print(f"   - Zone ID {zone.id}: {zone.nom or 'Sans nom'}")
        print(f"     Créée le: {zone.created_at}")
    
    if zones.count() == 0:
        print("   ❌ Aucune zone en base de données!")
        return
    
    # 2. Vérifier les parcelles
    parcelles = TelepacParcelle.objects.all()
    print(f"\n📊 PARCELLES ({parcelles.count()}):")
    
    if parcelles.count() == 0:
        print("   ❌ Aucune parcelle en base de données!")
        return
    
    # Statistiques par année
    from django.db.models import Count
    parcelles_par_annee = parcelles.values('annee').annotate(
        total=Count('id')
    ).order_by('annee')
    
    print(f"   Par année:")
    for stat in parcelles_par_annee:
        annee = stat['annee']
        total = stat['total']
        print(f"      - {annee}: {total} parcelle(s)")
    
    # 3. Pour chaque zone, vérifier les parcelles qui intersectent
    for zone in zones:
        print(f"\n🔍 ZONE {zone.id} ({zone.nom or 'Sans nom'}):")
        
        # Tester avec différentes années
        annees_test = [2022, 2023, 2024, 2025]
        
        for annee in annees_test:
            parcelles_intersect = TelepacParcelle.objects.filter(
                geometry__intersects=zone.geometry,
                annee=annee
            )
            print(f"   Année {annee}: {parcelles_intersect.count()} parcelle(s) qui intersectent")
            
            if parcelles_intersect.count() > 0:
                print(f"      Parcelles:")
                for parcelle in parcelles_intersect[:5]:
                    print(f"         - {parcelle.code_parcelle}: {parcelle.libelle_culture}")
                if parcelles_intersect.count() > 5:
                    print(f"         ... et {parcelles_intersect.count() - 5} autres")
        
        # Vérifier sans filtre d'année
        parcelles_intersect_toutes = TelepacParcelle.objects.filter(
            geometry__intersects=zone.geometry
        )
        print(f"   Toutes années confondues: {parcelles_intersect_toutes.count()} parcelle(s)")
    
    # 4. Vérifier le problème dans tasks.py ligne 97
    print(f"\n⚠️  PROBLÈME IDENTIFIÉ:")
    print(f"   Dans tasks.py ligne 97, la requête filtre par annee=annee:")
    print(f"   parcelles_qs = TelepacParcelle.objects.filter(")
    print(f"       geometry__intersects=zone.geometry, annee=annee)")
    print(f"   )")
    print(f"   ")
    print(f"   Si les parcelles ont une année différente de celle demandée,")
    print(f"   parcelles_ids sera vide et la fonction retourne immédiatement")
    print(f"   sans créer d'analyses (ligne 106-120).")
    
    print("\n" + "="*80)

if __name__ == '__main__':
    diagnostic_parcelles_zones()


