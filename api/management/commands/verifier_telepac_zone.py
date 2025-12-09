from django.core.management.base import BaseCommand
from api.models import ZoneAnalyse
from api.services import TelepacService
import json


class Command(BaseCommand):
    help = 'Vérifie la disponibilité des données Telepac pour une zone'

    def add_arguments(self, parser):
        parser.add_argument(
            'zone_id',
            type=int,
            help='ID de la zone à vérifier'
        )
        parser.add_argument(
            '--annee',
            type=int,
            help='Année spécifique à vérifier (optionnel)'
        )
        parser.add_argument(
            '--json',
            action='store_true',
            help='Affiche le résultat en format JSON'
        )

    def handle(self, *args, **options):
        zone_id = options['zone_id']
        annee = options.get('annee')
        format_json = options.get('json', False)
        
        service = TelepacService()
        resultat = service.verifier_disponibilite_zone(zone_id, annee)
        
        if 'erreur' in resultat:
            self.stdout.write(
                self.style.ERROR(f"Erreur: {resultat['erreur']}")
            )
            return
        
        if format_json:
            self.stdout.write(json.dumps(resultat, indent=2, ensure_ascii=False))
        else:
            self._afficher_resultat(resultat)
    
    def _afficher_resultat(self, resultat):
        """Affiche le résultat de manière lisible"""
        self.stdout.write(self.style.SUCCESS(f"\n=== Vérification Telepac pour la zone {resultat['zone_id']} ==="))
        self.stdout.write(f"Zone: {resultat['zone_nom']}")
        if resultat.get('annee'):
            self.stdout.write(f"Année: {resultat['annee']}")
        
        self.stdout.write(f"\n--- Données locales ---")
        parcelles_local = resultat['parcelles_local']
        self.stdout.write(f"Nombre de parcelles: {parcelles_local['nombre']}")
        
        if parcelles_local['nombre'] > 0:
            self.stdout.write("\nParcelles trouvées:")
            for parcelle in parcelles_local['parcelles']:
                self.stdout.write(
                    f"  - {parcelle['code_parcelle']} ({parcelle['annee']}): "
                    f"{parcelle['libelle_culture']} "
                    f"(couverture: {parcelle['pourcentage_couverture']}%)"
                )
        else:
            self.stdout.write(self.style.WARNING("  Aucune parcelle trouvée dans la base locale"))
        
        self.stdout.write(f"\n--- Données API Carto IGN (RPG) ---")
        parcelles_api = resultat['parcelles_api']
        api_source = parcelles_api.get('api_source', 'API Carto IGN')
        self.stdout.write(f"Source: {api_source}")
        self.stdout.write(f"Nombre de parcelles: {parcelles_api['nombre']}")
        
        if parcelles_api['nombre'] > 0:
            self.stdout.write("\nParcelles trouvées via l'API:")
            for parcelle in parcelles_api['parcelles']:
                self.stdout.write(
                    f"  - {parcelle.get('code_parcelle', 'N/A')} "
                    f"({parcelle.get('annee', 'N/A')}): "
                    f"{parcelle.get('libelle_culture', 'N/A')} "
                    f"(couverture: {parcelle.get('pourcentage_couverture', 0)}%)"
                )
        else:
            self.stdout.write(self.style.WARNING("  Aucune parcelle trouvée via l'API Carto IGN"))
        
        self.stdout.write(f"\n--- Résumé ---")
        self.stdout.write(f"Total parcelles: {resultat['total_parcelles']}")
        if resultat['donnees_disponibles']:
            self.stdout.write(self.style.SUCCESS("✓ Données disponibles"))
        else:
            self.stdout.write(self.style.ERROR("✗ Aucune donnée disponible"))

