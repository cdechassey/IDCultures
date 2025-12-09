from django.core.management.base import BaseCommand
from api.models import ZoneAnalyse, AnalyseCulture
from api.services import CultureIdentificationService
from api.utils import get_years_window


class Command(BaseCommand):
    help = 'Relance les téléchargements des bandes Sentinel Hub pour toutes les analyses d\'une zone'

    def add_arguments(self, parser):
        annees_defaut = ",".join(map(str, get_years_window()))
        parser.add_argument(
            'zone_id',
            type=int,
            help='ID de la zone pour laquelle télécharger les bandes'
        )
        parser.add_argument(
            '--annees',
            type=str,
            help=f'Années à traiter (ex: {annees_defaut}). Par défaut, toutes les années des analyses existantes',
            default=None
        )
        parser.add_argument(
            '--resolution',
            type=int,
            choices=[10, 20, 60],
            default=10,
            help='Résolution en mètres (10, 20, ou 60). Par défaut: 10'
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force le retéléchargement même si les bandes existent déjà'
        )

    def handle(self, *args, **options):
        zone_id = options['zone_id']
        annees_str = options.get('annees')
        resolution = options.get('resolution', 10)
        force = options.get('force', False)
        
        # Récupérer la zone
        try:
            zone = ZoneAnalyse.objects.get(pk=zone_id)
        except ZoneAnalyse.DoesNotExist:
            self.stdout.write(
                self.style.ERROR(f'Zone {zone_id} introuvable')
            )
            return
        
        zone_nom = zone.nom or f'Zone {zone.id}'
        
        # Récupérer les analyses de la zone
        analyses = AnalyseCulture.objects.filter(zone=zone)
        
        if not analyses.exists():
            self.stdout.write(
                self.style.WARNING(f'Aucune analyse trouvée pour {zone_nom}')
            )
            return
        
        # Filtrer par années si spécifié
        if annees_str:
            annees = [int(a.strip()) for a in annees_str.split(',')]
            analyses = analyses.filter(annee__in=annees)
            if not analyses.exists():
                self.stdout.write(
                    self.style.WARNING(f'Aucune analyse trouvée pour {zone_nom} avec les années spécifiées')
                )
                return
        
        # Obtenir les années uniques des analyses
        annees_analyses = sorted(analyses.values_list('annee', flat=True).distinct())
        
        self.stdout.write(
            self.style.SUCCESS(f'\n=== Téléchargement des bandes pour {zone_nom} ===')
        )
        self.stdout.write(f'Zone ID: {zone.id}')
        self.stdout.write(f'Analyses à traiter: {analyses.count()}')
        self.stdout.write(f'Années: {", ".join(map(str, annees_analyses))}')
        self.stdout.write(f'Résolution: {resolution}m')
        if force:
            self.stdout.write(self.style.WARNING('Mode FORCE activé (retéléchargement des bandes existantes)'))
        self.stdout.write('')
        
        service = CultureIdentificationService()
        total_bandes = 0
        total_erreurs = 0
        analyses_traitees = 0
        
        # Grouper les analyses par année pour un meilleur affichage
        for annee in annees_analyses:
            analyses_annee = analyses.filter(annee=annee)
            self.stdout.write(f'\n--- Année {annee} ({analyses_annee.count()} analyse(s)) ---')
            
            for analyse in analyses_annee:
                parcelle_info = f"Parcelle {analyse.parcelle.code_parcelle}" if analyse.parcelle else "Parcelle N/A"
                culture_info = f" - {analyse.libelle_culture}" if analyse.libelle_culture else ""
                
                self.stdout.write(f'  → {parcelle_info}{culture_info}...')
                
                try:
                    # Vérifier si des bandes existent déjà
                    bandes_existantes = analyse.bandes.count()
                    if bandes_existantes > 0 and not force:
                        self.stdout.write(
                            f'    ⚠ {bandes_existantes} bande(s) déjà téléchargée(s). Utilisez --force pour retélécharger.'
                        )
                        continue
                    
                    # Télécharger les bandes
                    bandes = service.telecharger_bandes_analyse(
                        analyse,
                        resolution=resolution
                    )
                    
                    bandes_nouvelles = len(bandes)
                    total_bandes += bandes_nouvelles
                    analyses_traitees += 1
                    
                    if bandes_nouvelles > 0:
                        self.stdout.write(
                            self.style.SUCCESS(f'    ✓ {bandes_nouvelles} bande(s) téléchargée(s)')
                        )
                    else:
                        self.stdout.write(
                            self.style.WARNING(f'    ⚠ Aucune bande téléchargée (peut-être aucune image disponible)')
                        )
                        
                except Exception as e:
                    total_erreurs += 1
                    self.stdout.write(
                        self.style.ERROR(f'    ✗ Erreur: {str(e)}')
                    )
                    import traceback
                    self.stdout.write(traceback.format_exc())
        
        # Résumé
        self.stdout.write(self.style.SUCCESS('\n=== Résumé ==='))
        self.stdout.write(f'Zone: {zone_nom} (ID: {zone.id})')
        self.stdout.write(f'Analyses traitées: {analyses_traitees}/{analyses.count()}')
        self.stdout.write(f'Bandes téléchargées: {total_bandes}')
        if total_erreurs > 0:
            self.stdout.write(
                self.style.ERROR(f'Erreurs: {total_erreurs}')
            )
        self.stdout.write(self.style.SUCCESS('Terminé!'))


