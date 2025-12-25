"""
Service pour la génération et l'affichage des tuiles Leaflet depuis les TIFF Sentinel.

Centralise toute la logique de transformation de coordonnées et génération de tuiles.
"""
import os
import math
import json
import numpy as np
from typing import Optional, Tuple
from PIL import Image
from django.http import HttpResponse
from django.contrib.gis.geos import GEOSGeometry
import rasterio
from rasterio.mask import mask
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds
from .models import BandeSentinel
from .services_tiles import TileService
from .services import _normaliser_bande_adaptative


class TileDisplayService:
    """
    Service pour générer les tuiles Leaflet depuis les TIFF Sentinel.
    
    Centralise :
    - La génération de tuiles Leaflet (z, x, y)
    - Les transformations de coordonnées
    - La normalisation des bandes
    - Le découpage depuis les TIFF
    """
    
    def __init__(self):
        self.tile_service = TileService()
        # Configurer GDAL pour permettre l'ouverture de datasets en mémoire
        os.environ['GDAL_MEM_ENABLE_OPEN'] = 'YES'
        try:
            from osgeo import gdal
            gdal.SetConfigOption('GDAL_MEM_ENABLE_OPEN', 'YES')
        except ImportError:
            pass
    
    def normalize_coordinates(self, geom: GEOSGeometry, target_crs: int) -> GEOSGeometry:
        """
        Normalise les coordonnées d'une géométrie vers un CRS cible.
        
        Args:
            geom: Géométrie GEOSGeometry
            target_crs: Code EPSG du CRS cible
        
        Returns:
            Géométrie transformée
        """
        if not isinstance(geom, GEOSGeometry):
            return geom
        
        try:
            target_srid = int(target_crs)
        except (ValueError, TypeError):
            target_srid = 4326
        
        if geom.srid != target_srid:
            return geom.transform(target_srid, clone=True)
        
        return geom
    
    def get_tile_from_tiff(self, tiff_path: str, bande_name: str, 
                          parcelle_geom: Optional[GEOSGeometry] = None) -> Optional[np.ndarray]:
        """
        Extrait une bande depuis un TIFF avec découpage optionnel par parcelle.
        
        Args:
            tiff_path: Chemin du fichier TIFF
            bande_name: Nom de la bande (ex: 'B04')
            parcelle_geom: Géométrie de la parcelle pour découpage (optionnel)
        
        Returns:
            Array numpy de la bande ou None si erreur
        """
        if not os.path.exists(tiff_path):
            return None
        
        try:
            with rasterio.open(tiff_path) as src:
                # Trouver l'index de la bande
                band_idx = None
                for i in range(1, src.count + 1):
                    desc = src.descriptions[i - 1] if src.descriptions else None
                    if desc:
                        band_name_from_desc = desc.split(' - ')[0] if ' - ' in desc else f"BAND{i}"
                        if band_name_from_desc == bande_name:
                            band_idx = i - 1
                            break
                
                if band_idx is None:
                    return None
                
                # Si pas de parcelle, servir la bande complète
                if not parcelle_geom:
                    band_data = src.read(band_idx + 1)
                    if len(band_data.shape) == 3:
                        band_data = band_data[0]
                    return band_data
                
                # Découper selon la géométrie de la parcelle
                parcelle_geom_normalized = self.normalize_coordinates(
                    parcelle_geom,
                    src.crs.to_epsg() if src.crs and hasattr(src.crs, 'to_epsg') else 4326
                )
                
                geojson_geom = json.loads(parcelle_geom_normalized.geojson)
                
                # Découper avec rasterio.mask
                out_image, _ = mask(src, [geojson_geom], crop=True, all_touched=False)
                band_data = out_image[band_idx, :, :]
                
                return band_data
                
        except Exception as e:
            print(f"⚠ Erreur lors de l'extraction de la bande depuis le TIFF: {e}")
            return None
    
    def generate_leaflet_tile(self, bande: BandeSentinel, z: int, x: int, y: int) -> HttpResponse:
        """
        Génère une tuile Leaflet depuis le TIFF découpé par parcelle.
        
        Args:
            bande: Objet BandeSentinel
            z: Niveau de zoom Leaflet
            x: Coordonnée X de la tuile
            y: Coordonnée Y de la tuile
        
        Returns:
            HttpResponse avec l'image PNG de la tuile
        """
        # Vérifier les métadonnées nécessaires
        metadata = bande.metadata or {}
        tile_id = metadata.get('tile_id')
        date_reelle = bande.date_debut
        annee = bande.analyse.annee
        resolution = bande.resolution
        
        if not tile_id:
            # Retourner une tuile transparente si pas de tile_id
            empty_tile = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
            response = HttpResponse(content_type='image/png')
            empty_tile.save(response, format='PNG')
            return response
        
        # Trouver le TIFF correspondant
        tuile_path = self.tile_service.get_tile_path(tile_id, annee, date_reelle, resolution)
        
        if not tuile_path or not os.path.exists(tuile_path):
            # Retourner une tuile transparente si le TIFF n'existe pas
            empty_tile = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
            response = HttpResponse(content_type='image/png')
            empty_tile.save(response, format='PNG')
            return response
        
        try:
            with rasterio.open(tuile_path) as src:
                # Trouver l'index de la bande
                band_idx = None
                for i in range(1, src.count + 1):
                    desc = src.descriptions[i - 1] if src.descriptions else None
                    if desc:
                        band_name = desc.split(' - ')[0] if ' - ' in desc else f"BAND{i}"
                        if band_name == bande.nom_bande:
                            band_idx = i - 1
                            break
                
                if band_idx is None:
                    empty_tile = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
                    response = HttpResponse(content_type='image/png')
                    empty_tile.save(response, format='PNG')
                    return response
                
                # Obtenir la géométrie de la parcelle
                parcelle = bande.analyse.parcelle
                if not parcelle or not parcelle.geometry:
                    empty_tile = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
                    response = HttpResponse(content_type='image/png')
                    empty_tile.save(response, format='PNG')
                    return response
                
                # Normaliser les coordonnées
                target_srid = src.crs.to_epsg() if src.crs and hasattr(src.crs, 'to_epsg') else 4326
                parcelle_geom = self.normalize_coordinates(parcelle.geometry, target_srid)
                geojson_geom = json.loads(parcelle_geom.geojson)
                
                # Découper selon la géométrie de la parcelle
                out_image, out_transform = mask(src, [geojson_geom], crop=True, all_touched=False)
                band_data = out_image[band_idx, :, :]
                
                # Calculer les bounds de la tuile Leaflet en WGS84
                n = 2.0 ** z
                lon_min = x / n * 360.0 - 180.0
                lon_max = (x + 1) / n * 360.0 - 180.0
                lat_rad_min = math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n)))
                lat_rad_max = math.atan(math.sinh(math.pi * (1 - 2 * y / n)))
                lat_min = math.degrees(lat_rad_min)
                lat_max = math.degrees(lat_rad_max)
                
                tile_bbox_wgs84 = [lon_min, lat_min, lon_max, lat_max]
                
                # Obtenir les bounds du raster découpé
                height, width = out_image.shape[1], out_image.shape[2]
                corners = [
                    rasterio.transform.xy(out_transform, 0, 0),
                    rasterio.transform.xy(out_transform, 0, width),
                    rasterio.transform.xy(out_transform, height, width),
                    rasterio.transform.xy(out_transform, height, 0),
                ]
                lons = [c[0] for c in corners]
                lats = [c[1] for c in corners]
                raster_bounds = [min(lons), min(lats), max(lons), max(lats)]
                
                # Vérifier si la tuile intersecte avec le raster
                if (raster_bounds[2] < tile_bbox_wgs84[0] or raster_bounds[0] > tile_bbox_wgs84[2] or
                    raster_bounds[3] < tile_bbox_wgs84[1] or raster_bounds[1] > tile_bbox_wgs84[3]):
                    empty_tile = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
                    response = HttpResponse(content_type='image/png')
                    empty_tile.save(response, format='PNG')
                    return response
                
                # Transformer le bbox de la tuile vers le CRS du raster si nécessaire
                if src.crs and src.crs.to_epsg() != 4326:
                    tile_bbox_transformed = transform_bounds(
                        'EPSG:4326', src.crs, *tile_bbox_wgs84
                    )
                else:
                    tile_bbox_transformed = tile_bbox_wgs84
                
                # Calculer la fenêtre de lecture dans le raster découpé
                window = from_bounds(
                    tile_bbox_transformed[0], tile_bbox_transformed[1],
                    tile_bbox_transformed[2], tile_bbox_transformed[3],
                    out_transform
                )
                
                # Lire la région correspondant à la tuile
                window = window.round_lengths().round_offsets()
                if window.width <= 0 or window.height <= 0:
                    empty_tile = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
                    response = HttpResponse(content_type='image/png')
                    empty_tile.save(response, format='PNG')
                    return response
                
                # Extraire la région depuis le raster découpé
                row_start = max(0, int(window.row_off))
                row_end = min(band_data.shape[0], int(window.row_off + window.height))
                col_start = max(0, int(window.col_off))
                col_end = min(band_data.shape[1], int(window.col_off + window.width))
                
                if row_start >= row_end or col_start >= col_end:
                    empty_tile = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
                    response = HttpResponse(content_type='image/png')
                    empty_tile.save(response, format='PNG')
                    return response
                
                tile_data = band_data[row_start:row_end, col_start:col_end]
                
                # Normaliser avec normalisation adaptative
                if tile_data.dtype == np.float32 or tile_data.dtype == np.float64:
                    normalized = _normaliser_bande_adaptative(tile_data, gain_default=3.0, target_max=240)
                else:
                    normalized = tile_data.astype(np.uint8)
                
                # Redimensionner à 256x256 pour la tuile Leaflet
                img = Image.fromarray(normalized, 'L')
                img_resized = img.resize((256, 256), Image.Resampling.LANCZOS)
                
                # Convertir en RGBA pour permettre la transparence
                img_rgba = img_resized.convert('RGBA')
                
                # Servir directement
                response = HttpResponse(content_type='image/png')
                img_rgba.save(response, format='PNG')
                return response
                
        except Exception as e:
            import traceback
            traceback.print_exc()
            # Retourner une tuile transparente en cas d'erreur
            empty_tile = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
            response = HttpResponse(content_type='image/png')
            empty_tile.save(response, format='PNG')
            return response


