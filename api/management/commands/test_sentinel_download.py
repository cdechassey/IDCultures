"""
Script de test pour télécharger et vérifier les données Sentinel Hub
"""
import os
import sys
import django
from django.core.management.base import BaseCommand
from django.contrib.gis.geos import Polygon
import numpy as np
from datetime import date, timedelta

# Configuration Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from api.services import SentinelHubService


class Command(BaseCommand):
    help = 'Test le téléchargement Sentinel Hub et vérifie que les données sont valides'

    def add_arguments(self, parser):
        parser.add_argument(
            '--lon',
            type=float,
            default=2.787,
            help='Longitude du centre de la zone de test'
        )
        parser.add_argument(
            '--lat',
            type=float,
            default=49.210,
            help='Latitude du centre de la zone de test'
        )
        parser.add_argument(
            '--size',
            type=float,
            default=0.01,
            help='Taille de la zone de test en degrés (défaut: 0.01 = ~1km)'
        )
        parser.add_argument(
            '--date',
            type=str,
            default=None,
            help='Date de test (YYYY-MM-DD), défaut: il y a 30 jours'
        )

    def handle(self, *args, **options):
        lon = options['lon']
        lat = options['lat']
        size = options['size']
        test_date = options['date']
        
        # Date par défaut : il y a 30 jours
        if not test_date:
            test_date_obj = date.today() - timedelta(days=30)
            test_date = test_date_obj.strftime('%Y-%m-%d')
        
        # Créer une géométrie de test (petit carré)
        minx = lon - size / 2
        maxx = lon + size / 2
        miny = lat - size / 2
        maxy = lat + size / 2
        
        geometry = Polygon.from_bbox((minx, miny, maxx, maxy))
        
        self.stdout.write(self.style.SUCCESS(f'\n=== Test de téléchargement Sentinel Hub ==='))
        self.stdout.write(f'Zone de test:')
        self.stdout.write(f'  Centre: ({lon}, {lat})')
        self.stdout.write(f'  Bbox: [{minx:.6f}, {miny:.6f}, {maxx:.6f}, {maxy:.6f}]')
        self.stdout.write(f'  Date: {test_date}')
        self.stdout.write(f'  Taille: {size} degrés (~{size * 111} km)\n')
        
        # Initialiser le service Sentinel Hub
        service = SentinelHubService()
        
        if not service.is_configured:
            self.stdout.write(self.style.ERROR('❌ Sentinel Hub n\'est pas configuré!'))
            self.stdout.write('Vérifiez les variables d\'environnement SENTINELHUB_CLIENT_ID et SENTINELHUB_CLIENT_SECRET')
            return
        
        self.stdout.write(self.style.SUCCESS('✅ Sentinel Hub configuré\n'))
        
        # Test 1: Télécharger seulement les bandes de réflectance (sans CLP/SCL) avec date corrigée
        # D'abord trouver une date avec des images disponibles
        self.stdout.write(self.style.WARNING('\n--- Test 1: Recherche d\'une date avec images disponibles ---'))
        try:
            images = service.lister_images_disponibles(
                geometry=geometry,
                start_date=(date.today() - timedelta(days=60)).strftime('%Y-%m-%d'),
                end_date=date.today().strftime('%Y-%m-%d'),
                max_cloud_cover=100
            )
            
            if images:
                test_date = images[0].get('date')
                self.stdout.write(self.style.SUCCESS(f'✅ Utilisation de la date: {test_date}'))
            else:
                self.stdout.write(self.style.ERROR('❌ Aucune image disponible'))
                return
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'❌ Erreur: {e}'))
            return
        
        self.stdout.write(self.style.WARNING('\n--- Test 1b: Bandes réflectance uniquement (sans CLP/SCL) ---'))
        try:
            resultats = service.telecharger_toutes_bandes_sentinel(
                geometry=geometry,
                start_date=test_date,
                end_date=test_date,
                resolution=10,
                save_dir=None  # Ne pas sauvegarder, juste tester
            )
            
            if resultats:
                self.stdout.write(self.style.SUCCESS(f'✅ {len(resultats)} bande(s) téléchargée(s)'))
                # Vérifier les données
                for resultat in resultats[:3]:  # Vérifier les 3 premières
                    bande = resultat.get('bande')
                    file_path = resultat.get('file_path')
                    if file_path and os.path.exists(file_path):
                        self.stdout.write(f'  Bande {bande}: fichier existe')
                    else:
                        self.stdout.write(self.style.WARNING(f'  Bande {bande}: pas de fichier'))
            else:
                self.stdout.write(self.style.ERROR('❌ Aucune bande téléchargée'))
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'❌ Erreur: {e}'))
            import traceback
            traceback.print_exc()
        
        # Test 2: Vérifier les images disponibles
        self.stdout.write(self.style.WARNING('\n--- Test 2: Vérification des images disponibles ---'))
        try:
            images = service.lister_images_disponibles(
                geometry=geometry,
                start_date=(date.today() - timedelta(days=60)).strftime('%Y-%m-%d'),
                end_date=date.today().strftime('%Y-%m-%d'),
                max_cloud_cover=100
            )
            
            if images:
                self.stdout.write(self.style.SUCCESS(f'✅ {len(images)} image(s) disponible(s)'))
                self.stdout.write('Dernières images disponibles:')
                for img in images[:5]:
                    img_date = img.get('date')
                    cloud_cover = img.get('cloud_cover', 'N/A')
                    self.stdout.write(f'  - {img_date}: couverture nuageuse {cloud_cover}%')
                
                # Utiliser la date de la première image disponible
                if images:
                    test_date = images[0].get('date')
                    self.stdout.write(f'\nUtilisation de la date: {test_date}')
            else:
                self.stdout.write(self.style.ERROR('❌ Aucune image disponible pour cette zone'))
                return
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'❌ Erreur: {e}'))
            import traceback
            traceback.print_exc()
            return
        
        # Test 3: Vérifier directement les données brutes avec la bonne date
        self.stdout.write(self.style.WARNING('\n--- Test 3: Vérification des données brutes (date corrigée) ---'))
        try:
            from sentinelhub import SentinelHubRequest, DataCollection, MimeType, BBox, CRS
            from sentinelhub import bbox_to_dimensions
            
            bbox = BBox(bbox=[minx, miny, maxx, maxy], crs=CRS.WGS84)
            bbox_size = bbox_to_dimensions(bbox, resolution=10)
            
            # Test simple avec plusieurs bandes (B02, B03, B04, B08)
            evalscript = """
            //VERSION=3
            function setup() {
                return {
                    input: [{
                        bands: ["B02", "B03", "B04", "B08"],
                        units: "REFLECTANCE"
                    }],
                    output: {
                        bands: 4,
                        sampleType: "FLOAT32"
                    }
                };
            }
            
            function evaluatePixel(samples) {
                return [samples.B02, samples.B03, samples.B04, samples.B08];
            }
            """
            
            request = SentinelHubRequest(
                evalscript=evalscript,
                input_data=[
                    SentinelHubRequest.input_data(
                        data_collection=DataCollection.SENTINEL2_L2A,
                        time_interval=(test_date, test_date),
                        mosaicking_order='mostRecent'
                    )
                ],
                responses=[
                    SentinelHubRequest.output_response('default', MimeType.TIFF)
                ],
                bbox=bbox,
                size=bbox_size,
                config=service.config
            )
            
            self.stdout.write(f'Envoi de la requête Sentinel Hub pour la date {test_date}...')
            data = request.get_data()
            
            if data:
                image_data = data[0] if isinstance(data, list) else data
                if isinstance(image_data, np.ndarray):
                    total = image_data.size
                    nan_count = np.sum(np.isnan(image_data))
                    zero_count = np.sum(image_data == 0)
                    valid_count = np.sum((~np.isnan(image_data)) & (image_data > 0))
                    
                    self.stdout.write(f'Données reçues: shape={image_data.shape}, dtype={image_data.dtype}')
                    self.stdout.write(f'  Total pixels: {total}')
                    self.stdout.write(f'  NaN: {nan_count} ({100*nan_count/total:.1f}%)')
                    self.stdout.write(f'  Zéro: {zero_count} ({100*zero_count/total:.1f}%)')
                    self.stdout.write(f'  Valides (>0): {valid_count} ({100*valid_count/total:.1f}%)')
                    
                    if valid_count > 0:
                        min_val = np.nanmin(image_data)
                        max_val = np.nanmax(image_data)
                        mean_val = np.nanmean(image_data)
                        self.stdout.write(self.style.SUCCESS(f'  ✅ Données valides!'))
                        self.stdout.write(f'  Min: {min_val:.6f}, Max: {max_val:.6f}, Moyenne: {mean_val:.6f}')
                        
                        # Vérifier par bande
                        if len(image_data.shape) == 3:
                            self.stdout.write(f'\n  Analyse par bande:')
                            for i in range(image_data.shape[2]):
                                band_data = image_data[:, :, i]
                                band_valid = np.sum((~np.isnan(band_data)) & (band_data > 0))
                                band_nan = np.sum(np.isnan(band_data))
                                band_zero = np.sum(band_data == 0)
                                band_names = ['B02', 'B03', 'B04', 'B08']
                                band_name = band_names[i] if i < len(band_names) else f'B{i}'
                                self.stdout.write(f'    {band_name}: valides={band_valid}, NaN={band_nan}, zéro={band_zero}')
                    else:
                        self.stdout.write(self.style.ERROR(f'  ❌ Aucune donnée valide!'))
                        if nan_count == total:
                            self.stdout.write(self.style.ERROR('  Toutes les données sont NaN'))
                        elif zero_count == total:
                            self.stdout.write(self.style.ERROR('  Toutes les données sont à 0'))
                            self.stdout.write(self.style.WARNING('  Cela peut être normal si la zone est nuageuse ou si la date ne correspond pas'))
                else:
                    self.stdout.write(self.style.ERROR(f'Format de données inattendu: {type(image_data)}'))
            else:
                self.stdout.write(self.style.ERROR('Aucune donnée retournée'))
                
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'❌ Erreur: {e}'))
            import traceback
            traceback.print_exc()
        
        self.stdout.write(self.style.SUCCESS('\n=== Test terminé ===\n'))

