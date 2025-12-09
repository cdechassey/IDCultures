from django.core.management.base import BaseCommand
from django.contrib.gis.geos import GEOSGeometry
from api.models import TelepacParcelle
from api.utils import get_reference_year
import json
import csv


class Command(BaseCommand):
    help = 'Importe les données télépac depuis un fichier GeoJSON ou CSV'

    def add_arguments(self, parser):
        parser.add_argument('file', type=str, help='Chemin vers le fichier à importer')
        parser.add_argument(
            '--format',
            type=str,
            choices=['geojson', 'csv'],
            default='geojson',
            help='Format du fichier (geojson ou csv)'
        )

    def handle(self, *args, **options):
        file_path = options['file']
        file_format = options['format']

        try:
            if file_format == 'geojson':
                self.import_geojson(file_path)
            elif file_format == 'csv':
                self.import_csv(file_path)
            
            self.stdout.write(
                self.style.SUCCESS(f'Import réussi depuis {file_path}')
            )
        except Exception as e:
            self.stdout.write(
                self.style.ERROR(f'Erreur lors de l\'import: {str(e)}')
            )

    def import_geojson(self, file_path):
        """Import depuis un fichier GeoJSON"""
        with open(file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        features = data.get('features', [])
        count = 0
        reference_year = get_reference_year()
        
        for feature in features:
            properties = feature.get('properties', {})
            geometry = feature.get('geometry')
            
            if not geometry:
                continue
            
            # Adapter selon la structure de vos données télépac
            code_parcelle = properties.get('code_parcelle') or properties.get('id') or f"P{count}"
            annee = properties.get('annee') or properties.get('year') or reference_year
            code_culture = properties.get('code_culture') or properties.get('culture_code') or ''
            libelle_culture = properties.get('libelle_culture') or properties.get('culture') or 'Non spécifié'
            surface = properties.get('surface') or properties.get('area') or 0.0
            
            try:
                geom = GEOSGeometry(json.dumps(geometry))
                
                TelepacParcelle.objects.update_or_create(
                    code_parcelle=code_parcelle,
                    annee=annee,
                    defaults={
                        'code_culture': code_culture,
                        'libelle_culture': libelle_culture,
                        'surface': surface,
                        'geometry': geom
                    }
                )
                count += 1
            except Exception as e:
                self.stdout.write(
                    self.style.WARNING(f'Erreur pour la parcelle {code_parcelle}: {str(e)}')
                )
        
        self.stdout.write(f'{count} parcelles importées')

    def import_csv(self, file_path):
        """Import depuis un fichier CSV avec colonnes: code_parcelle, annee, code_culture, libelle_culture, surface, wkt"""
        with open(file_path, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            count = 0
            reference_year = get_reference_year()
            
            for row in reader:
                try:
                    code_parcelle = row.get('code_parcelle') or row.get('id')
                    annee = int(row.get('annee') or row.get('year') or reference_year)
                    code_culture = row.get('code_culture') or ''
                    libelle_culture = row.get('libelle_culture') or row.get('culture') or 'Non spécifié'
                    surface = float(row.get('surface') or row.get('area') or 0.0)
                    wkt = row.get('wkt') or row.get('geometry')
                    
                    if not wkt:
                        self.stdout.write(
                            self.style.WARNING(f'Pas de géométrie pour {code_parcelle}')
                        )
                        continue
                    
                    geom = GEOSGeometry(wkt)
                    
                    TelepacParcelle.objects.update_or_create(
                        code_parcelle=code_parcelle,
                        annee=annee,
                        defaults={
                            'code_culture': code_culture,
                            'libelle_culture': libelle_culture,
                            'surface': surface,
                            'geometry': geom
                        }
                    )
                    count += 1
                except Exception as e:
                    self.stdout.write(
                        self.style.WARNING(f'Erreur pour la ligne: {str(e)}')
                    )
            
            self.stdout.write(f'{count} parcelles importées')


