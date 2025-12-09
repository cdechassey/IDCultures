from django.core.management.base import BaseCommand
from django.conf import settings
from api.models import TuileSentinel
from PIL import Image
import os
from math import isfinite


class Command(BaseCommand):
    help = 'Corrige les métadonnées (bbox et dimensions) des tuiles Sentinel existantes'

    def add_arguments(self, parser):
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force la correction même si les métadonnées semblent correctes'
        )
        parser.add_argument(
            '--tuile-id',
            type=int,
            help='ID d\'une tuile spécifique à corriger (optionnel)'
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Affiche ce qui serait corrigé sans modifier la base de données'
        )

    def handle(self, *args, **options):
        force = options.get('force', False)
        tuile_id = options.get('tuile_id')
        dry_run = options.get('dry_run', False)
        
        if dry_run:
            self.stdout.write(self.style.WARNING('Mode DRY-RUN activé (aucune modification ne sera effectuée)'))
        
        # Récupérer les tuiles
        if tuile_id:
            try:
                tuiles = [TuileSentinel.objects.get(pk=tuile_id)]
            except TuileSentinel.DoesNotExist:
                self.stdout.write(
                    self.style.ERROR(f'Tuile {tuile_id} introuvable')
                )
                return
        else:
            tuiles = TuileSentinel.objects.filter(fichier__isnull=False).exclude(fichier='')
        
        if not tuiles.exists():
            self.stdout.write(
                self.style.WARNING('Aucune tuile trouvée')
            )
            return
        
        self.stdout.write(
            self.style.SUCCESS(f'\n=== Correction des tuiles ===')
        )
        self.stdout.write(f'Tuiles à traiter: {tuiles.count()}')
        self.stdout.write('')
        
        total_corrigees = 0
        total_erreurs = 0
        total_ignorees = 0
        
        for tuile in tuiles:
            try:
                resultat = self.corriger_tuile(tuile, force=force, dry_run=dry_run)
                
                if resultat['status'] == 'corrigee':
                    total_corrigees += 1
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"✓ Tuile {tuile.id}: {resultat['message']}"
                        )
                    )
                elif resultat['status'] == 'ignoree':
                    total_ignorees += 1
                    if force:
                        self.stdout.write(
                            f"  Tuile {tuile.id}: {resultat['message']}"
                        )
                elif resultat['status'] == 'erreur':
                    total_erreurs += 1
                    self.stdout.write(
                        self.style.ERROR(
                            f"✗ Tuile {tuile.id}: {resultat['message']}"
                        )
                    )
            except Exception as e:
                total_erreurs += 1
                self.stdout.write(
                    self.style.ERROR(f"✗ Tuile {tuile.id}: Erreur - {str(e)}")
                )
        
        self.stdout.write('')
        self.stdout.write(
            self.style.SUCCESS(
                f'\n=== Résumé ===\n'
                f'Corrigées: {total_corrigees}\n'
                f'Ignorées: {total_ignorees}\n'
                f'Erreurs: {total_erreurs}'
            )
        )

    def corriger_tuile(self, tuile, force=False, dry_run=False):
        """Corrige les métadonnées d'une tuile"""
        
        # Vérifier que le fichier existe
        if not tuile.fichier:
            return {
                'status': 'erreur',
                'message': 'Aucun fichier associé'
            }
        
        fichier_path = tuile.fichier.path
        
        if not os.path.exists(fichier_path):
            return {
                'status': 'erreur',
                'message': f'Fichier introuvable: {fichier_path}'
            }
        
        # Lire les dimensions réelles de l'image
        try:
            with Image.open(fichier_path) as img:
                actual_width, actual_height = img.size
        except Exception as e:
            return {
                'status': 'erreur',
                'message': f'Erreur lors de la lecture de l\'image: {str(e)}'
            }
        
        # Récupérer les métadonnées existantes
        metadata = tuile.metadata or {}
        bbox_existant = metadata.get('bbox')
        size_existant = metadata.get('size')
        resolution = metadata.get('resolution', 10)
        
        # Normaliser size_existant si c'est un tuple
        if size_existant and isinstance(size_existant, tuple):
            size_existant = list(size_existant)
        
        # Vérifier si la correction est nécessaire
        size_correct = (
            size_existant and 
            len(size_existant) == 2 and 
            size_existant[0] == actual_width and 
            size_existant[1] == actual_height
        )
        
        bbox_valide = (
            bbox_existant and 
            len(bbox_existant) == 4 and
            all(isinstance(x, (int, float)) and isfinite(x) for x in bbox_existant) and
            bbox_existant[0] < bbox_existant[2] and
            bbox_existant[1] < bbox_existant[3]
        )
        
        if size_correct and bbox_valide and not force:
            return {
                'status': 'ignoree',
                'message': 'Métadonnées déjà correctes'
            }
        
        # Recalculer le bbox depuis la géométrie de la parcelle si disponible
        bbox_corrige = None
        
        if tuile.analyse and tuile.analyse.parcelle and tuile.analyse.parcelle.geometry:
            try:
                # Obtenir le bbox depuis la géométrie de la parcelle
                extent = tuile.analyse.parcelle.geometry.extent  # [minx, miny, maxx, maxy]
                if extent and len(extent) == 4:
                    minx, miny, maxx, maxy = extent
                    
                    # Calculer la résolution spatiale en degrés par pixel
                    lon_span = maxx - minx
                    lat_span = maxy - miny
                    
                    # Calculer les degrés par pixel
                    lon_per_pixel = lon_span / actual_width if actual_width > 0 else 0
                    lat_per_pixel = lat_span / actual_height if actual_height > 0 else 0
                    
                    # Le bbox devrait correspondre exactement à la parcelle
                    # Mais on peut aussi ajuster si nécessaire
                    # Pour l'instant, on utilise le bbox de la parcelle directement
                    bbox_corrige = list(extent)
                    
                    # Si on a un bbox existant, on peut vérifier s'il est proche
                    if bbox_existant:
                        # Calculer le centre du bbox existant
                        center_lon_existant = (bbox_existant[0] + bbox_existant[2]) / 2
                        center_lat_existant = (bbox_existant[1] + bbox_existant[3]) / 2
                        
                        # Calculer le centre du bbox de la parcelle
                        center_lon_parcelle = (minx + maxx) / 2
                        center_lat_parcelle = (miny + maxy) / 2
                        
                        # Si les centres sont proches, on peut utiliser le bbox existant
                        # mais ajusté pour correspondre aux dimensions réelles
                        if abs(center_lon_existant - center_lon_parcelle) < 0.01 and \
                           abs(center_lat_existant - center_lat_parcelle) < 0.01:
                            # Ajuster le bbox existant pour correspondre aux dimensions réelles
                            lon_span_existant = bbox_existant[2] - bbox_existant[0]
                            lat_span_existant = bbox_existant[3] - bbox_existant[1]
                            
                            # Calculer les degrés par pixel du bbox existant
                            lon_per_pixel_existant = lon_span_existant / size_existant[0] if size_existant and size_existant[0] > 0 else lon_per_pixel
                            lat_per_pixel_existant = lat_span_existant / size_existant[1] if size_existant and size_existant[1] > 0 else lat_per_pixel
                            
                            # Nouveau bbox basé sur les dimensions réelles
                            new_lon_span = lon_per_pixel_existant * actual_width
                            new_lat_span = lat_per_pixel_existant * actual_height
                            
                            bbox_corrige = [
                                center_lon_existant - new_lon_span / 2,
                                center_lat_existant - new_lat_span / 2,
                                center_lon_existant + new_lon_span / 2,
                                center_lat_existant + new_lat_span / 2
                            ]
                        else:
                            # Utiliser le bbox de la parcelle
                            bbox_corrige = list(extent)
                    else:
                        # Pas de bbox existant, utiliser celui de la parcelle
                        bbox_corrige = list(extent)
            except Exception as e:
                self.stdout.write(
                    self.style.WARNING(
                        f"  Tuile {tuile.id}: Erreur lors du calcul du bbox depuis la parcelle: {str(e)}"
                    )
                )
        
        # Si on n'a pas pu calculer le bbox, essayer de le corriger depuis le bbox existant
        if not bbox_corrige and bbox_existant and size_existant:
            try:
                minx, miny, maxx, maxy = bbox_existant
                lon_span = maxx - minx
                lat_span = maxy - miny
                
                # Calculer les degrés par pixel
                old_width, old_height = size_existant[0], size_existant[1]
                lon_per_pixel = lon_span / old_width if old_width > 0 else 0
                lat_per_pixel = lat_span / old_height if old_height > 0 else 0
                
                # Ajuster le bbox pour correspondre aux dimensions réelles
                center_lon = (minx + maxx) / 2
                center_lat = (miny + maxy) / 2
                
                new_lon_span = lon_per_pixel * actual_width
                new_lat_span = lat_per_pixel * actual_height
                
                bbox_corrige = [
                    center_lon - new_lon_span / 2,
                    center_lat - new_lat_span / 2,
                    center_lon + new_lon_span / 2,
                    center_lat + new_lat_span / 2
                ]
            except Exception as e:
                return {
                    'status': 'erreur',
                    'message': f'Impossible de recalculer le bbox: {str(e)}'
                }
        
        if not bbox_corrige:
            return {
                'status': 'erreur',
                'message': 'Impossible de calculer le bbox corrigé'
            }
        
        # Valider le bbox corrigé
        if not all(isinstance(x, (int, float)) and isfinite(x) for x in bbox_corrige):
            return {
                'status': 'erreur',
                'message': 'Bbox corrigé contient des valeurs invalides'
            }
        
        if bbox_corrige[0] >= bbox_corrige[2] or bbox_corrige[1] >= bbox_corrige[3]:
            return {
                'status': 'erreur',
                'message': 'Bbox corrigé invalide (min >= max)'
            }
        
        # Mettre à jour les métadonnées
        metadata_corrigee = {
            'bbox': bbox_corrige,
            'size': [actual_width, actual_height],
            'resolution': resolution
        }
        
        if not dry_run:
            tuile.metadata = metadata_corrigee
            tuile.save()
        
        # Préparer le message
        changements = []
        if not size_correct:
            changements.append(f'size: {size_existant} -> [{actual_width}, {actual_height}]')
        if not bbox_valide or bbox_existant != bbox_corrige:
            changements.append(f'bbox: {bbox_existant} -> {bbox_corrige}')
        
        return {
            'status': 'corrigee',
            'message': f"Corrigé: {', '.join(changements)}"
        }

