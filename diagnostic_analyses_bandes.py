#!/usr/bin/env python3
"""
Script de diagnostic pour vérifier les analyses et bandes en base de données.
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

from api.models import AnalyseCulture, BandeSentinel, TelepacParcelle, ZoneAnalyse
from django.db.models import Count, Q
from django.db.models import Count as CountModel

def diagnostic_complet():
    """Diagnostic complet des analyses et bandes"""
    
    print("="*80)
    print("DIAGNOSTIC ANALYSES ET BANDES")
    print("="*80)
    
    # 1. Statistiques globales
    print("\n📊 STATISTIQUES GLOBALES:")
    total_analyses = AnalyseCulture.objects.count()
    total_bandes = BandeSentinel.objects.count()
    total_parcelles = TelepacParcelle.objects.count()
    total_zones = ZoneAnalyse.objects.count()
    
    print(f"   - Analyses: {total_analyses}")
    print(f"   - Bandes: {total_bandes}")
    print(f"   - Parcelles: {total_parcelles}")
    print(f"   - Zones: {total_zones}")
    
    if total_analyses == 0:
        print("\n❌ AUCUNE ANALYSE EN BASE DE DONNÉES!")
        print("   → Les analyses ne sont pas créées ou n'ont pas été sauvegardées")
        return
    
    # 2. Analyses avec/sans bandes
    print("\n📋 ANALYSES AVEC/SANS BANDES:")
    analyses_avec_bandes = AnalyseCulture.objects.annotate(
        nb_bandes=CountModel('bandes')
    ).filter(nb_bandes__gt=0)
    
    analyses_sans_bandes = AnalyseCulture.objects.annotate(
        nb_bandes=CountModel('bandes')
    ).filter(nb_bandes=0)
    
    print(f"   - Analyses avec bandes: {analyses_avec_bandes.count()}/{total_analyses}")
    print(f"   - Analyses sans bandes: {analyses_sans_bandes.count()}/{total_analyses}")
    
    # 3. Détails des analyses sans bandes
    if analyses_sans_bandes.exists():
        print(f"\n❌ ANALYSES SANS BANDES ({analyses_sans_bandes.count()}):")
        for analyse in analyses_sans_bandes[:10]:
            parcelle_info = analyse.parcelle.code_parcelle if analyse.parcelle else "N/A"
            zone_info = analyse.zone.id if analyse.zone else "N/A"
            print(f"   - Analyse ID {analyse.id}: Parcelle {parcelle_info}, Année {analyse.annee}, Zone {zone_info}")
            print(f"     Créée le: {analyse.created_at}")
            if analyse.parcelle:
                print(f"     Culture: {analyse.libelle_culture or 'Non identifiée'}")
        if analyses_sans_bandes.count() > 10:
            print(f"   ... et {analyses_sans_bandes.count() - 10} autres")
    
    # 4. Statistiques par année
    print(f"\n📈 STATISTIQUES PAR ANNÉE:")
    analyses_par_annee = AnalyseCulture.objects.values('annee').annotate(
        total=CountModel('id'),
        avec_bandes=CountModel('id', filter=Q(bandes__isnull=False), distinct=True),
        sans_bandes=CountModel('id', filter=Q(bandes__isnull=True))
    ).order_by('-annee')
    
    for stat in analyses_par_annee:
        annee = stat['annee']
        total = stat['total']
        avec = stat['avec_bandes'] or 0
        sans = total - avec
        status = "✅" if sans == 0 else "⚠"
        print(f"   {status} {annee}: {total} analyses ({avec} avec bandes, {sans} sans)")
    
    # 5. Statistiques par zone
    print(f"\n🗺️  STATISTIQUES PAR ZONE:")
    analyses_par_zone = AnalyseCulture.objects.values('zone__id', 'zone__nom').annotate(
        total=CountModel('id'),
        avec_bandes=CountModel('id', filter=Q(bandes__isnull=False), distinct=True)
    ).order_by('-total')
    
    for stat in analyses_par_zone:
        zone_id = stat['zone__id']
        zone_nom = stat['zone__nom'] or f"Zone {zone_id}"
        total = stat['total']
        avec = stat['avec_bandes'] or 0
        sans = total - avec
        status = "✅" if sans == 0 else "⚠"
        print(f"   {status} {zone_nom} (ID {zone_id}): {total} analyses ({avec} avec bandes, {sans} sans)")
    
    # 6. Bandes par analyse
    print(f"\n📊 BANDES PAR ANALYSE:")
    analyses_avec_bandes_detaille = AnalyseCulture.objects.annotate(
        nb_bandes=CountModel('bandes')
    ).filter(nb_bandes__gt=0).order_by('-nb_bandes')[:10]
    
    for analyse in analyses_avec_bandes_detaille:
        parcelle_info = analyse.parcelle.code_parcelle if analyse.parcelle else "N/A"
        print(f"   - Analyse ID {analyse.id} ({parcelle_info}, {analyse.annee}): {analyse.nb_bandes} bandes")
    
    # 7. Vérifier les bandes sans analyse (ne devrait pas arriver)
    bandes_sans_analyse = BandeSentinel.objects.filter(analyse__isnull=True)
    if bandes_sans_analyse.exists():
        print(f"\n⚠ BANDES SANS ANALYSE ({bandes_sans_analyse.count()}):")
        print("   → Problème de cohérence dans la base de données!")
    
    # 8. Vérifier les dates des bandes
    print(f"\n📅 DATES DES BANDES:")
    bandes_par_date = BandeSentinel.objects.values('date_debut').annotate(
        total=CountModel('id')
    ).order_by('-date_debut')[:10]
    
    for stat in bandes_par_date:
        date = stat['date_debut']
        total = stat['total']
        print(f"   - {date}: {total} bandes")
    
    # 9. Vérifier les résolutions
    print(f"\n🔍 RÉSOLUTIONS DES BANDES:")
    bandes_par_resolution = BandeSentinel.objects.values('resolution').annotate(
        total=Count('id')
    ).order_by('resolution')
    
    for stat in bandes_par_resolution:
        resolution = stat['resolution']
        total = stat['total']
        print(f"   - {resolution}m: {total} bandes")
    
    # 10. Vérifier les métadonnées (tile_id)
    print(f"\n🗺️  MÉTADONNÉES DES BANDES:")
    bandes_avec_tile_id = BandeSentinel.objects.filter(
        metadata__tile_id__isnull=False
    ).count()
    bandes_sans_tile_id = total_bandes - bandes_avec_tile_id
    
    print(f"   - Bandes avec tile_id: {bandes_avec_tile_id}/{total_bandes}")
    print(f"   - Bandes sans tile_id: {bandes_sans_tile_id}/{total_bandes}")
    
    # 11. Recommandations
    print(f"\n💡 RECOMMANDATIONS:")
    if analyses_sans_bandes.exists():
        print(f"   ⚠ {analyses_sans_bandes.count()} analyses sans bandes")
        print(f"      → Vérifier pourquoi le découpage échoue")
        print(f"      → Vérifier les logs Celery pour les erreurs 'Input shapes do not overlap raster'")
        print(f"      → Vérifier que les tuiles existent pour ces parcelles")
    
    if total_analyses == 0:
        print(f"   ❌ Aucune analyse créée")
        print(f"      → Vérifier que la tâche analyser_zone_task a été exécutée")
        print(f"      → Vérifier que _analyser_parcelles_depuis_tuiles_logic est appelée")
    
    print("\n" + "="*80)

if __name__ == '__main__':
    diagnostic_complet()
