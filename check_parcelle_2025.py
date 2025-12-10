#!/usr/bin/env python
"""Script pour vérifier les analyses avec année 2025"""
import os
import sys
import django

# Configuration Django
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from api.models import TelepacParcelle, AnalyseCulture

# Chercher la parcelle
parcelles = TelepacParcelle.objects.filter(code_parcelle__icontains='6953653')
print(f"Parcelles trouvées: {parcelles.count()}\n")

for parcelle in parcelles:
    print(f"Parcelle: {parcelle.code_parcelle}")
    print(f"  Année: {parcelle.annee}")
    print(f"  Culture: {parcelle.libelle_culture}")
    
    # Chercher les analyses pour cette parcelle
    analyses = AnalyseCulture.objects.filter(parcelle=parcelle)
    print(f"  Analyses trouvées: {analyses.count()}")
    
    for analyse in analyses:
        print(f"    - Année analyse: {analyse.annee}, Culture: {analyse.libelle_culture}, Confiance: {analyse.confiance}")
        if analyse.annee == 2025:
            print(f"      ⚠️  ATTENTION: Analyse avec année 2025 trouvée!")
            print(f"      Données Sentinel: {analyse.donnees_sentinel}")
    
    print()

# Chercher toutes les analyses avec année 2025
analyses_2025 = AnalyseCulture.objects.filter(annee=2025)
print(f"\n{'='*60}")
print(f"Toutes les analyses avec année 2025: {analyses_2025.count()}")
print(f"{'='*60}")

for analyse in analyses_2025[:10]:  # Limiter à 10 pour l'affichage
    parcelle_info = f"{analyse.parcelle.code_parcelle} ({analyse.parcelle.annee})" if analyse.parcelle else "Sans parcelle"
    print(f"  - ID: {analyse.id}, Parcelle: {parcelle_info}, Culture: {analyse.libelle_culture}")











