from django.core.management.base import BaseCommand
from api.models import ZoneAnalyse, AnalyseCulture
from api.services import CultureIdentificationService
from api.utils import get_years_window


class Command(BaseCommand):
    help = 'Relance les analyses de culture pour toutes les zones enregistrées'

    def add_arguments(self, parser):
        annees_defaut = ",".join(map(str, get_years_window()))
        parser.add_argument(
            '--annees',
            type=str,
            help=f'Années à analyser (ex: {annees_defaut})',
            default=annees_defaut
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force la mise à jour même si l\'analyse existe déjà'
        )
        parser.add_argument(
            '--zone-id',
            type=int,
            help='ID d\'une zone spécifique à analyser (optionnel)'
        )

    def handle(self, *args, **options):
        annees_str = options.get('annees') or ",".join(map(str, get_years_window()))
        annees = [int(a.strip()) for a in annees_str.split(',')]
        force = options.get('force', False)
        zone_id = options.get('zone_id')
        
        # Récupérer les zones
        if zone_id:
            try:
                zones = [ZoneAnalyse.objects.get(pk=zone_id)]
            except ZoneAnalyse.DoesNotExist:
                self.stdout.write(
                    self.style.ERROR(f'Zone {zone_id} introuvable')
                )
                return
        else:
            zones = ZoneAnalyse.objects.all()
        
        if not zones.exists():
            self.stdout.write(
                self.style.WARNING('Aucune zone trouvée')
            )
            return
        
        self.stdout.write(
            self.style.SUCCESS(f'\n=== Relance des analyses ===')
        )
        self.stdout.write(f'Zones à analyser: {zones.count()}')
        self.stdout.write(f'Années: {", ".join(map(str, annees))}')
        if force:
            self.stdout.write(self.style.WARNING('Mode FORCE activé (mise à jour des analyses existantes)'))
        self.stdout.write('')
        
        service = CultureIdentificationService()
        total_analyses = 0
        total_erreurs = 0
        
        for zone in zones:
            zone_nom = zone.nom or f'Zone {zone.id}'
            self.stdout.write(f'Analyse de {zone_nom} (ID: {zone.id})...')
            
            # Supprimer les analyses existantes si mode force
            if force:
                supprimees = AnalyseCulture.objects.filter(zone=zone, annee__in=annees).delete()[0]
                if supprimees > 0:
                    self.stdout.write(f'  → {supprimees} analyse(s) existante(s) supprimée(s)')
            
            for annee in annees:
                try:
                    analyse = service.analyser_zone(zone, annee, force=force)
                    total_analyses += 1
                    
                    # Afficher le résultat
                    culture = analyse.libelle_culture or 'Non identifié'
                    confiance = f" ({analyse.confiance*100:.1f}%)" if analyse.confiance else ""
                    self.stdout.write(
                        f'  ✓ {annee}: {culture}{confiance}'
                    )
                except Exception as e:
                    total_erreurs += 1
                    self.stdout.write(
                        self.style.ERROR(f'  ✗ {annee}: Erreur - {str(e)}')
                    )
            
            self.stdout.write('')
        
        # Résumé
        self.stdout.write(self.style.SUCCESS('\n=== Résumé ==='))
        self.stdout.write(f'Zones analysées: {zones.count()}')
        self.stdout.write(f'Analyses créées/mises à jour: {total_analyses}')
        if total_erreurs > 0:
            self.stdout.write(
                self.style.ERROR(f'Erreurs: {total_erreurs}')
            )
        self.stdout.write(self.style.SUCCESS('Terminé!'))

