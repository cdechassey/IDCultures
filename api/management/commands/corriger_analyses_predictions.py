"""
Commande pour corriger les analyses qui sont des prédictions ML mais qui ont une culture RPG
"""
from django.core.management.base import BaseCommand
from api.models import AnalyseCulture


class Command(BaseCommand):
    help = 'Corrige les analyses prédites qui ont une culture RPG pour les marquer comme prédictions ML'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Affiche ce qui serait modifié sans faire de modifications',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        
        # Trouver toutes les analyses qui sont des prédictions ou qui devraient l'être
        analyses_a_corriger = []
        
        for analyse in AnalyseCulture.objects.all():
            donnees = analyse.donnees_sentinel or {}
            is_prediction = donnees.get('probable', False) or donnees.get('prediction_ml_requise', False)
            
            # Cas 1: Analyse marquée comme prédiction mais sans préfixe
            if is_prediction and analyse.libelle_culture:
                if not analyse.libelle_culture.startswith("[Prédiction ML]"):
                    analyses_a_corriger.append(analyse)
            
            # Cas 2: Analyse avec année >= 2025 et culture RPG (confiance 1.0)
            # Le RPG s'arrête en 2024, donc toute analyse >= 2025 ne devrait pas avoir de culture RPG
            if analyse.annee >= 2025 and analyse.confiance == 1.0 and analyse.parcelle:
                # C'est une analyse future avec culture RPG - elle devrait être une prédiction
                if not is_prediction or not analyse.libelle_culture.startswith("[Prédiction ML]"):
                    analyses_a_corriger.append(analyse)
        
        self.stdout.write(f"Analyses à corriger: {len(analyses_a_corriger)}")
        
        if dry_run:
            self.stdout.write(self.style.WARNING("\n=== MODE DRY-RUN (aucune modification) ===\n"))
        
        for analyse in analyses_a_corriger:
            donnees = analyse.donnees_sentinel or {}
            ancien_libelle = analyse.libelle_culture
            
            # Si la culture ne commence pas par "[Prédiction ML]", l'ajouter
            if not ancien_libelle.startswith("[Prédiction ML]"):
                nouveau_libelle = f"[Prédiction ML] {ancien_libelle}"
            else:
                nouveau_libelle = ancien_libelle
            
            self.stdout.write(f"\nAnalyse ID {analyse.id}:")
            self.stdout.write(f"  Parcelle: {analyse.parcelle.code_parcelle if analyse.parcelle else 'None'} ({analyse.parcelle.annee if analyse.parcelle else 'N/A'})")
            self.stdout.write(f"  Année analyse: {analyse.annee}")
            self.stdout.write(f"  Ancien libellé: {ancien_libelle}")
            self.stdout.write(f"  Nouveau libellé: {nouveau_libelle}")
            self.stdout.write(f"  Confiance: {analyse.confiance}")
            
            if not dry_run:
                # Si la culture vient du RPG (confiance = 1.0) et que c'est une année >= 2025
                # ou une prédiction, la retirer (le RPG s'arrête en 2024)
                is_future_year = analyse.annee >= 2025
                donnees_analyse = analyse.donnees_sentinel or {}
                is_prediction_analyse = donnees_analyse.get('probable', False) or donnees_analyse.get('prediction_ml_requise', False)
                
                if (analyse.parcelle and analyse.confiance == 1.0) and (is_future_year or is_prediction_analyse):
                    # C'est une culture RPG qui ne devrait pas être là pour une prédiction ou année future
                    analyse.libelle_culture = nouveau_libelle
                    analyse.code_culture = None
                    analyse.confiance = None
                    # Marquer comme prédiction si ce n'est pas déjà fait
                    if not is_prediction_analyse:
                        donnees_analyse['probable'] = True
                        donnees_analyse['prediction_ml_requise'] = True
                        analyse.donnees_sentinel = donnees_analyse
                    self.stdout.write(self.style.WARNING(f"  ⚠️  Culture RPG retirée (confiance mise à None)"))
                else:
                    # Juste ajouter le préfixe
                    analyse.libelle_culture = nouveau_libelle
                
                analyse.save()
                self.stdout.write(self.style.SUCCESS(f"  ✅ Modifié"))
            else:
                self.stdout.write(self.style.WARNING(f"  [DRY-RUN] Serait modifié"))
        
        if not dry_run:
            self.stdout.write(self.style.SUCCESS(f"\n✅ {len(analyses_a_corriger)} analyse(s) corrigée(s)"))
        else:
            self.stdout.write(self.style.WARNING(f"\n[DRY-RUN] {len(analyses_a_corriger)} analyse(s) seraient corrigée(s)"))

