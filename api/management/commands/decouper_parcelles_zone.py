from django.core.management.base import BaseCommand
from api.models import ZoneAnalyse
from api.services import CultureIdentificationService


class Command(BaseCommand):
    help = 'Découpe toutes les parcelles d\'une zone depuis les tuiles complètes et relie les bandes aux analyses pour permettre les analyses ML'

    def add_arguments(self, parser):
        parser.add_argument(
            'zone_id',
            type=int,
            help='ID de la zone pour laquelle découper les parcelles'
        )
        parser.add_argument(
            '--annee',
            type=int,
            help='Année à traiter. Par défaut, utilise l\'année de référence',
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
            help='Force le redécoupage même si les bandes existent déjà'
        )

    def handle(self, *args, **options):
        zone_id = options['zone_id']
        annee = options.get('annee')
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
        
        # Si aucune année spécifiée, utiliser l'année de référence
        if annee is None:
            from api.models import ApplicationSettings
            settings = ApplicationSettings.get_solo()
            annee = settings.reference_year
        
        self.stdout.write(
            self.style.SUCCESS(f'\n=== Découpage des parcelles pour {zone_nom} ===')
        )
        self.stdout.write(f'Zone ID: {zone.id}')
        self.stdout.write(f'Année: {annee}')
        self.stdout.write(f'Résolution: {resolution}m')
        if force:
            self.stdout.write(self.style.WARNING('Mode FORCE activé (redécoupage des bandes existantes)'))
        self.stdout.write('')
        
        service = CultureIdentificationService()
        
        try:
            # Découper toutes les parcelles depuis les tuiles complètes
            resultats = service.decouper_toutes_parcelles_zone_depuis_tuiles(
                zone=zone,
                annee=annee,
                resolution=resolution,
                force=force
            )
            
            if not resultats:
                self.stdout.write(
                    self.style.WARNING('Aucune parcelle découpée. Vérifiez que les tuiles complètes existent pour cette zone.')
                )
                return
            
            # Afficher les résultats
            total_bandes = sum(resultats.values())
            parcelles_traitees = len([v for v in resultats.values() if v > 0])
            
            self.stdout.write('')
            self.stdout.write(
                self.style.SUCCESS(f'✅ Découpage terminé avec succès!')
            )
            self.stdout.write(f'   Parcelles traitées: {parcelles_traitees}/{len(resultats)}')
            self.stdout.write(f'   Total bandes créées: {total_bandes}')
            
            # Afficher le détail par parcelle si demandé
            if self.verbosity >= 2:
                self.stdout.write('')
                self.stdout.write('Détail par parcelle:')
                for code_parcelle, nb_bandes in sorted(resultats.items()):
                    if nb_bandes > 0:
                        self.stdout.write(f'   {code_parcelle}: {nb_bandes} bande(s)')
                    else:
                        self.stdout.write(
                            self.style.WARNING(f'   {code_parcelle}: 0 bande (erreur ou déjà découpée)')
                        )
            
        except Exception as e:
            self.stdout.write(
                self.style.ERROR(f'Erreur lors du découpage: {e}')
            )
            import traceback
            traceback.print_exc()
            return



