from django.core.management.base import BaseCommand
from api.models import TuileSentinel
import os
from django.conf import settings


class Command(BaseCommand):
    help = 'Supprime toutes les tuiles Sentinel de la base de données et les fichiers associés'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Affiche ce qui sera supprimé sans supprimer réellement',
        )
        parser.add_argument(
            '--fichiers-seulement',
            action='store_true',
            help='Supprime uniquement les fichiers, garde les enregistrements en base',
        )
        parser.add_argument(
            '--base-seulement',
            action='store_true',
            help='Supprime uniquement les enregistrements en base, garde les fichiers',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        fichiers_seulement = options['fichiers_seulement']
        base_seulement = options['base_seulement']

        # Compter les tuiles
        total_tuiles = TuileSentinel.objects.count()
        
        if total_tuiles == 0:
            self.stdout.write(self.style.WARNING('Aucune tuile à supprimer.'))
            return

        self.stdout.write(f'Nombre de tuiles trouvées: {total_tuiles}')

        if dry_run:
            self.stdout.write(self.style.WARNING('\n=== MODE DRY-RUN (aucune suppression réelle) ===\n'))
        
        fichiers_supprimes = 0
        fichiers_manquants = 0
        erreurs_fichiers = 0

        if not base_seulement:
            # Supprimer les fichiers
            self.stdout.write('\nSuppression des fichiers...')
            for tuile in TuileSentinel.objects.all():
                if tuile.fichier:
                    file_path = tuile.fichier.path if hasattr(tuile.fichier, 'path') else None
                    if not file_path:
                        # Essayer de construire le chemin depuis le nom du fichier
                        file_path = os.path.join(settings.MEDIA_ROOT, str(tuile.fichier))
                    
                    if os.path.exists(file_path):
                        if not dry_run:
                            try:
                                os.remove(file_path)
                                fichiers_supprimes += 1
                                self.stdout.write(f'  ✓ Fichier supprimé: {file_path}')
                            except Exception as e:
                                erreurs_fichiers += 1
                                self.stdout.write(self.style.ERROR(f'  ✗ Erreur lors de la suppression de {file_path}: {e}'))
                        else:
                            fichiers_supprimes += 1
                            self.stdout.write(f'  [DRY-RUN] Fichier à supprimer: {file_path}')
                    else:
                        fichiers_manquants += 1
                        self.stdout.write(self.style.WARNING(f'  ⚠ Fichier introuvable: {file_path}'))

        if not fichiers_seulement:
            # Supprimer les enregistrements de la base de données
            self.stdout.write('\nSuppression des enregistrements de la base de données...')
            if not dry_run:
                count, _ = TuileSentinel.objects.all().delete()
                self.stdout.write(self.style.SUCCESS(f'  ✓ {count} enregistrement(s) supprimé(s) de la base de données'))
            else:
                self.stdout.write(f'  [DRY-RUN] {total_tuiles} enregistrement(s) seraient supprimés de la base de données')

        # Résumé
        self.stdout.write('\n=== Résumé ===')
        if not base_seulement:
            self.stdout.write(f'Fichiers supprimés: {fichiers_supprimes}')
            if fichiers_manquants > 0:
                self.stdout.write(self.style.WARNING(f'Fichiers introuvables: {fichiers_manquants}'))
            if erreurs_fichiers > 0:
                self.stdout.write(self.style.ERROR(f'Erreurs lors de la suppression: {erreurs_fichiers}'))
        if not fichiers_seulement:
            if not dry_run:
                self.stdout.write(self.style.SUCCESS(f'Enregistrements supprimés de la base: {total_tuiles}'))
            else:
                self.stdout.write(f'Enregistrements à supprimer de la base: {total_tuiles}')

        if dry_run:
            self.stdout.write(self.style.WARNING('\nMode dry-run activé. Aucune suppression réelle effectuée.'))
        else:
            self.stdout.write(self.style.SUCCESS('\n✓ Suppression terminée!'))

