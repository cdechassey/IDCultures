from django.core.management.base import BaseCommand
from django.db.models import Q
from api.models import Campagne, TelepacParcelle
from api.codes_cultures import get_codes_cultures_mapping
from api.utils import rechercher_dates_campagne
import time


class Command(BaseCommand):
    help = 'Crée les campagnes pour chaque type de culture avec leurs dates de semis et récolte'

    def add_arguments(self, parser):
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force la mise à jour des campagnes existantes',
        )
        parser.add_argument(
            '--code',
            type=str,
            help='Crée uniquement la campagne pour ce code de culture',
        )
        parser.add_argument(
            '--no-web',
            action='store_true',
            help='Désactive la recherche web, utilise uniquement les données par défaut',
        )

    def handle(self, *args, **options):
        force = options.get('force', False)
        code_specifique = options.get('code')
        utiliser_web = not options.get('no_web', False)
        
        # Récupérer le mapping code -> libellé (source principale)
        try:
            mapping_codes = get_codes_cultures_mapping(force_refresh=True)
            self.stdout.write(
                self.style.SUCCESS(f"✅ Mapping des codes cultures récupéré: {len(mapping_codes)} codes")
            )
        except Exception as e:
            self.stdout.write(
                self.style.ERROR(f"❌ Impossible de récupérer le mapping des codes: {e}")
            )
            return
        
        # Récupérer tous les codes de cultures uniques
        if code_specifique:
            codes_cultures = [code_specifique]
            self.stdout.write(f"Traitement du code spécifique: {code_specifique}")
        else:
            # Par défaut, utiliser TOUS les codes du mapping (source principale)
            codes_mapping = set(mapping_codes.keys())
            
            # Optionnellement, ajouter ceux de la base de données s'ils existent
            try:
                codes_db = set(
                    TelepacParcelle.objects.values_list('code_culture', flat=True).distinct()
                )
                if codes_db:
                    self.stdout.write(
                        self.style.SUCCESS(f"✅ Codes supplémentaires trouvés dans la base: {len(codes_db)} codes")
                    )
            except Exception as e:
                self.stdout.write(
                    self.style.WARNING(f"⚠️  Impossible de récupérer les codes de la base: {e}")
                )
                codes_db = set()
            
            # Union des deux sources (le mapping est la source principale)
            codes_cultures = sorted(codes_mapping | codes_db)
            self.stdout.write(
                self.style.SUCCESS(
                    f"📋 Total: {len(codes_cultures)} codes de cultures à traiter "
                    f"({len(codes_mapping)} depuis le mapping, {len(codes_db)} depuis la base)"
                )
            )
        
        # Traiter chaque code de culture
        creees = 0
        mises_a_jour = 0
        erreurs = 0
        avec_dates_generiques = 0
        
        for code_culture in codes_cultures:
            if not code_culture or code_culture.strip() == '':
                continue
                
            code_culture = code_culture.strip()
            
            # Récupérer le libellé
            libelle_culture = mapping_codes.get(code_culture, code_culture)
            
            # Vérifier si la campagne existe déjà
            campagne_existante = Campagne.objects.filter(code_culture=code_culture).first()
            
            if campagne_existante and not force:
                self.stdout.write(
                    self.style.WARNING(
                        f"⏭️  Campagne existante pour {code_culture} ({libelle_culture}) - ignorée (utilisez --force pour mettre à jour)"
                    )
                )
                continue
            
            # Rechercher les dates
            source = "web + données par défaut" if utiliser_web else "données par défaut uniquement"
            self.stdout.write(
                f"🔍 Recherche des dates pour {code_culture} ({libelle_culture}) [{source}]..."
            )
            
            try:
                dates = rechercher_dates_campagne(code_culture, libelle_culture, utiliser_web=utiliser_web)
                
                if not dates:
                    # Si aucune date trouvée, créer avec des dates génériques par défaut
                    from datetime import date
                    current_year = date.today().year
                    dates = {
                        'date_semis_debut': date(current_year, 3, 1),
                        'date_semis_fin': date(current_year, 5, 28),
                        'date_recolte_debut': date(current_year, 7, 1),
                        'date_recolte_fin': date(current_year, 10, 28),
                    }
                    avec_dates_generiques += 1
                    self.stdout.write(
                        self.style.WARNING(
                            f"⚠️  Aucune date spécifique trouvée pour {code_culture} ({libelle_culture}) - utilisation de dates génériques"
                        )
                    )
                
                # Créer ou mettre à jour la campagne
                if campagne_existante:
                    campagne_existante.libelle_culture = libelle_culture
                    campagne_existante.date_semis_debut = dates['date_semis_debut']
                    campagne_existante.date_semis_fin = dates['date_semis_fin']
                    campagne_existante.date_recolte_debut = dates['date_recolte_debut']
                    campagne_existante.date_recolte_fin = dates['date_recolte_fin']
                    campagne_existante.save()
                    mises_a_jour += 1
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"✅ Campagne mise à jour pour {code_culture} ({libelle_culture})"
                        )
                    )
                else:
                    Campagne.objects.create(
                        code_culture=code_culture,
                        libelle_culture=libelle_culture,
                        **dates
                    )
                    creees += 1
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"✅ Campagne créée pour {code_culture} ({libelle_culture})"
                        )
                    )
                
                # Afficher les dates trouvées
                self.stdout.write(
                    f"   Semis: {dates['date_semis_debut'].strftime('%d/%m')} - "
                    f"{dates['date_semis_fin'].strftime('%d/%m')}"
                )
                self.stdout.write(
                    f"   Récolte: {dates['date_recolte_debut'].strftime('%d/%m')} - "
                    f"{dates['date_recolte_fin'].strftime('%d/%m')}"
                )
                
                # Petite pause pour éviter de surcharger les APIs
                time.sleep(0.5)
                
            except Exception as e:
                self.stdout.write(
                    self.style.ERROR(
                        f"❌ Erreur pour {code_culture} ({libelle_culture}): {str(e)}"
                    )
                )
                erreurs += 1
                continue
        
        # Résumé
        self.stdout.write("\n" + "="*60)
        self.stdout.write(self.style.SUCCESS(f"✅ Campagnes créées: {creees}"))
        self.stdout.write(self.style.SUCCESS(f"🔄 Campagnes mises à jour: {mises_a_jour}"))
        if avec_dates_generiques > 0:
            self.stdout.write(
                self.style.WARNING(
                    f"⚠️  Campagnes avec dates génériques (non spécifiques): {avec_dates_generiques}"
                )
            )
        if erreurs > 0:
            self.stdout.write(self.style.ERROR(f"❌ Erreurs: {erreurs}"))
        self.stdout.write("="*60)
