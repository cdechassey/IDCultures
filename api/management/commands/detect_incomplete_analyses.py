"""
Commande Django pour détecter les analyses incomplètes dans la base de données
et les marquer pour reprise.
"""
from django.core.management.base import BaseCommand
from api.models import ZoneAnalyse, AnalyseCulture


class Command(BaseCommand):
    help = 'Détecte les analyses incomplètes et initialise leur progression pour reprise'

    def handle(self, *args, **options):
        self.stdout.write('🔍 Recherche des analyses incomplètes...')
        
        # Récupérer toutes les zones
        zones = ZoneAnalyse.objects.all()
        total_incompletes = 0
        
        for zone in zones:
            # Récupérer toutes les analyses de cette zone
            analyses = AnalyseCulture.objects.filter(zone=zone)
            
            if not analyses.exists():
                continue
            
            # Grouper par année
            annees = analyses.values_list('annee', flat=True).distinct()
            
            for annee in annees:
                analyses_annee = analyses.filter(annee=annee)
                incompletes = []
                
                for analyse in analyses_annee:
                    # Une analyse est incomplète si :
                    # - Pas de bandes téléchargées
                    # - Pas d'identification de culture
                    is_incomplete = False
                    
                    if analyse.bandes.count() == 0:
                        is_incomplete = True
                    
                    if not analyse.libelle_culture:
                        is_incomplete = True
                    
                    if is_incomplete:
                        incompletes.append(analyse)
                
                if incompletes:
                    # Initialiser la progression pour cette année
                    if not zone.analyse_progress:
                        zone.analyse_progress = {}
                    
                    # Récupérer les IDs des parcelles déjà analysées (avec bandes ou identification)
                    parcelles_traitees = []
                    for analyse in analyses_annee:
                        if analyse.bandes.count() > 0 or analyse.libelle_culture:
                            if analyse.parcelle:
                                parcelles_traitees.append(analyse.parcelle.id)
                    
                    zone.analyse_progress[str(annee)] = {
                        'etape': 'traitement_parcelles',
                        'parcelles_traitees': parcelles_traitees,
                        'parcelles_total': analyses_annee.count(),
                        'status': 'interrompu',
                        'incompletes_count': len(incompletes),
                        'detected_at': str(zone.updated_at)
                    }
                    zone.save()
                    
                    total_incompletes += len(incompletes)
                    self.stdout.write(
                        self.style.WARNING(
                            f'  Zone {zone.id} ({zone.nom or "Sans nom"}), année {annee}: '
                            f'{len(incompletes)} analyse(s) incomplète(s) détectée(s)'
                        )
                    )
        
        self.stdout.write(
            self.style.SUCCESS(
                f'\n✅ Total: {total_incompletes} analyse(s) incomplète(s) détectée(s) et marquée(s) pour reprise'
            )
        )
        self.stdout.write(
            '💡 Utilisez l\'endpoint POST /api/zones/{id}/reprendre_analyse/ pour reprendre les analyses'
        )


















