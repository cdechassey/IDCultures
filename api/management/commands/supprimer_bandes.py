from django.core.management.base import BaseCommand
from api.models import BandeSentinel
from django.conf import settings
import os


class Command(BaseCommand):
    help = "Supprime les bandes Sentinel (fichiers + enregistrements) avec options"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Affiche ce qui serait supprimé sans rien supprimer",
        )
        parser.add_argument(
            "--fichiers-seulement",
            action="store_true",
            help="Supprime uniquement les fichiers, conserve les enregistrements",
        )
        parser.add_argument(
            "--base-seulement",
            action="store_true",
            help="Supprime uniquement les enregistrements en base, conserve les fichiers",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        fichiers_seulement = options["fichiers_seulement"]
        base_seulement = options["base_seulement"]

        qs = BandeSentinel.objects.all()
        total = qs.count()
        if total == 0:
            self.stdout.write(self.style.WARNING("Aucune bande à supprimer."))
            return

        self.stdout.write(f"Nombre de bandes trouvées: {total}")
        if dry_run:
            self.stdout.write(self.style.WARNING("=== MODE DRY-RUN ==="))

        files_deleted = 0
        files_missing = 0
        files_errors = 0

        if not base_seulement:
            self.stdout.write("\nSuppression des fichiers...")
            for bande in qs:
                if bande.fichier:
                    file_path = getattr(bande.fichier, "path", None)
                    if not file_path:
                        file_path = os.path.join(settings.MEDIA_ROOT, str(bande.fichier))
                    if os.path.exists(file_path):
                        if not dry_run:
                            try:
                                os.remove(file_path)
                                files_deleted += 1
                                self.stdout.write(f"  ✓ Fichier supprimé: {file_path}")
                            except Exception as e:
                                files_errors += 1
                                self.stdout.write(
                                    self.style.ERROR(
                                        f"  ✗ Erreur lors de la suppression de {file_path}: {e}"
                                    )
                                )
                        else:
                            files_deleted += 1
                            self.stdout.write(f"  [DRY-RUN] Fichier à supprimer: {file_path}")
                    else:
                        files_missing += 1
                        self.stdout.write(self.style.WARNING(f"  ⚠ Fichier introuvable: {file_path}"))

        if not fichiers_seulement:
            self.stdout.write("\nSuppression des enregistrements en base...")
            if not dry_run:
                count, _ = qs.delete()
                self.stdout.write(self.style.SUCCESS(f"  ✓ {count} enregistrement(s) supprimé(s)"))
            else:
                self.stdout.write(f"  [DRY-RUN] {total} enregistrement(s) seraient supprimés")

        # Résumé
        self.stdout.write("\n=== Résumé ===")
        if not base_seulement:
            self.stdout.write(f"Fichiers supprimés: {files_deleted}")
            if files_missing:
                self.stdout.write(self.style.WARNING(f"Fichiers introuvables: {files_missing}"))
            if files_errors:
                self.stdout.write(self.style.ERROR(f"Erreurs lors de la suppression: {files_errors}"))
        if not fichiers_seulement:
            if dry_run:
                self.stdout.write(f"[DRY-RUN] Enregistrements à supprimer: {total}")
            else:
                self.stdout.write(self.style.SUCCESS(f"Enregistrements supprimés: {total}"))

        if dry_run:
            self.stdout.write(self.style.WARNING("Mode dry-run : aucune suppression réelle."))
        else:
            self.stdout.write(self.style.SUCCESS("✓ Nettoyage terminé"))

