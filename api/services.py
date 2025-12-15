from django.conf import settings
from .models import ZoneAnalyse, AnalyseCulture, TelepacParcelle, BandeSentinel, TuileZone, Campagne
from .utils import get_years_window
import numpy as np
import requests
import json
import time
import warnings
import hashlib
from math import isfinite
from datetime import datetime, timedelta, date
from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Polygon
import os
try:
    from shapely.geometry import shape, mapping
    from shapely.ops import transform
    import pyproj
    SHAPELY_AVAILABLE = True
except ImportError:
    SHAPELY_AVAILABLE = False

try:
    from sentinelhub import SHConfig, SentinelHubRequest, DataCollection, MimeType, bbox_to_dimensions
    from sentinelhub import BBox, CRS
    try:
        from sentinelhub import SentinelHubCatalog
        CATALOG_AVAILABLE = True
    except ImportError:
        CATALOG_AVAILABLE = False
    try:
        from sentinelhub.exceptions import SHRateLimitWarning
        SHRATE_LIMIT_WARNING_AVAILABLE = True
    except ImportError:
        SHRATE_LIMIT_WARNING_AVAILABLE = False
    SENTINELHUB_AVAILABLE = True
except ImportError:
    SENTINELHUB_AVAILABLE = False
    CATALOG_AVAILABLE = False
    SHRATE_LIMIT_WARNING_AVAILABLE = False


def _get_sentinel_config():
    """Récupère la configuration Sentinel Hub si disponible"""
    if not SENTINELHUB_AVAILABLE:
        return None
    
    client_id = getattr(settings, 'SENTINELHUB_CLIENT_ID', None)
    client_secret = getattr(settings, 'SENTINELHUB_CLIENT_SECRET', None)
    
    # Vérifier si les credentials sont disponibles
    if not client_id or not client_secret:
        return None
    
    # Créer la configuration selon la documentation Sentinel Hub
    # https://sentinelhub-py.readthedocs.io/en/latest/configure.html
    config = SHConfig()
    config.sh_client_id = client_id
    config.sh_client_secret = client_secret
    
    # Utiliser les valeurs par défaut de Sentinel Hub
    # sh_base_url et sh_auth_base_url sont déjà configurés par défaut
    
    return config


def _extraire_coordonnees_bbox(bbox, geometry=None):
    """
    Extrait les coordonnées d'un objet BBox Sentinel Hub.
    
    Args:
        bbox: Objet BBox de Sentinel Hub
        geometry: Géométrie Django optionnelle pour obtenir les coordonnées si le BBox échoue
    
    Returns:
        Liste [minx, miny, maxx, maxy] ou None si erreur
    """
    if not SENTINELHUB_AVAILABLE or bbox is None:
        # Si on a une géométrie, utiliser son extent
        if geometry is not None:
            try:
                extent = geometry.extent
                if extent and len(extent) == 4:
                    return list(extent)
            except Exception:
                pass
        return None
    
    try:
        # Essayer différentes méthodes pour obtenir les coordonnées
        # Méthode 1: Attribut lower_left et upper_right (API Sentinel Hub standard)
        if hasattr(bbox, 'lower_left') and hasattr(bbox, 'upper_right'):
            try:
                lower_left = bbox.lower_left
                upper_right = bbox.upper_right
                if lower_left and upper_right and len(lower_left) >= 2 and len(upper_right) >= 2:
                    return [lower_left[0], lower_left[1], upper_right[0], upper_right[1]]
            except (AttributeError, IndexError, TypeError):
                pass
        
        # Méthode 2: Méthodes get_lower_left() et get_upper_right()
        if hasattr(bbox, 'get_lower_left') and hasattr(bbox, 'get_upper_right'):
            try:
                lower_left = bbox.get_lower_left()
                upper_right = bbox.get_upper_right()
                if lower_left and upper_right:
                    return [lower_left[0], lower_left[1], upper_right[0], upper_right[1]]
            except Exception:
                pass
        
        # Méthode 3: Attributs min_x, min_y, max_x, max_y
        if hasattr(bbox, 'min_x') and hasattr(bbox, 'min_y') and hasattr(bbox, 'max_x') and hasattr(bbox, 'max_y'):
            try:
                return [bbox.min_x, bbox.min_y, bbox.max_x, bbox.max_y]
            except Exception:
                pass
        
        # Méthode 4: Conversion directe en liste/tuple
        try:
            coords = list(bbox)
            if len(coords) == 4:
                return coords
        except (TypeError, ValueError):
            pass
        
        # Méthode 5: Propriété bbox (ancienne API)
        if hasattr(bbox, 'bbox'):
            try:
                coords = list(bbox.bbox)
                if len(coords) == 4:
                    return coords
            except Exception:
                pass
        
        # Si toutes les méthodes échouent, essayer avec la géométrie
        if geometry is not None:
            try:
                extent = geometry.extent
                if extent and len(extent) == 4:
                    print(f"Utilisation de la géométrie pour obtenir les coordonnées du bbox")
                    return list(extent)
            except Exception:
                pass
        
        print(f"Impossible d'extraire les coordonnées du BBox: {type(bbox)}")
        return None
    except Exception as e:
        print(f"Erreur lors de l'extraction des coordonnées du BBox: {e}")
        # Dernier recours: utiliser la géométrie si disponible
        if geometry is not None:
            try:
                extent = geometry.extent
                if extent and len(extent) == 4:
                    return list(extent)
            except Exception:
                pass
        return None


def _normaliser_format_image(image_data, nombre_bandes_attendu=None):
    """
    Normalise le format d'image Sentinel Hub vers (bands, height, width).
    
    Sentinel Hub peut retourner soit (bands, height, width) soit (height, width, bands).
    Cette fonction détecte et normalise toujours vers (bands, height, width).
    
    Args:
        image_data: Array numpy de l'image
        nombre_bandes_attendu: Nombre de bandes attendu (optionnel, pour validation)
    
    Returns:
        Tuple (image_data_normalisee, num_bands, height, width) ou None si format invalide
    """
    if not isinstance(image_data, np.ndarray):
        return None
    
    if len(image_data.shape) == 3:
        # Détecter si c'est (height, width, bands) ou (bands, height, width)
        if nombre_bandes_attendu is not None:
            # Si on connaît le nombre de bandes attendu, on peut détecter précisément
            if image_data.shape[2] == nombre_bandes_attendu:
                # Format (height, width, bands) -> transposer vers (bands, height, width)
                image_data = np.transpose(image_data, (2, 0, 1))
                print(f"Image transposée de (H, W, C) vers (C, H, W)")
            elif image_data.shape[0] != nombre_bandes_attendu:
                print(f"Format d'image inattendu: shape {image_data.shape}, attendu ({nombre_bandes_attendu}, height, width) ou (height, width, {nombre_bandes_attendu})")
                return None
        else:
            # Heuristique: si la dernière dimension est petite (<= 4) et la première est grande (> 4),
            # c'est probablement (H, W, C)
            if image_data.shape[2] <= 4 and image_data.shape[0] > 4:
                image_data = np.transpose(image_data, (2, 0, 1))
                print(f"Image transposée de (H, W, C) vers (C, H, W)")
        
        num_bands, height, width = image_data.shape
        return (image_data, num_bands, height, width)
    elif len(image_data.shape) == 2:
        # Single-band: (height, width)
        height, width = image_data.shape
        return (image_data, 1, height, width)
    else:
        print(f"Format d'image non supporté: shape {image_data.shape}")
        return None


# Bandes Sentinel-2 L2A disponibles avec leurs résolutions
SENTINEL2_BANDS = {
    'B01': {'name': 'Coastal aerosol', 'resolution': 60},
    'B02': {'name': 'Blue', 'resolution': 10},
    'B03': {'name': 'Green', 'resolution': 10},
    'B04': {'name': 'Red', 'resolution': 10},
    'B05': {'name': 'Vegetation red edge', 'resolution': 20},
    'B06': {'name': 'Vegetation red edge', 'resolution': 20},
    'B07': {'name': 'Vegetation red edge', 'resolution': 20},
    'B08': {'name': 'NIR', 'resolution': 10},
    # Alias B8A dans Sentinel Hub
    'B08A': {'name': 'Vegetation red edge (B8A)', 'resolution': 20},
    'B8A': {'name': 'Vegetation red edge (B8A)', 'resolution': 20},
    'B09': {'name': 'Water vapour', 'resolution': 60},
    'B11': {'name': 'SWIR', 'resolution': 20},
    'B12': {'name': 'SWIR', 'resolution': 20},
    # Produits nuages
    'CLP': {'name': 'Cloud probability', 'resolution': 20},
    'SCL': {'name': 'Scene classification', 'resolution': 20},
}


def _executer_avec_retry(func, max_retries=5, initial_delay=0.01, max_delay=60.0, backoff_factor=0.01):
    """
    Exécute une fonction avec retry et backoff exponentiel en cas d'erreur de rate limit
    
    Args:
        func: Fonction à exécuter (sans arguments)
        max_retries: Nombre maximum de tentatives (défaut: 5)
        initial_delay: Délai initial en secondes (défaut: 2.0)
        max_delay: Délai maximum en secondes (défaut: 60.0)
        backoff_factor: Facteur de multiplication pour le backoff (défaut: 2.0)
    
    Returns:
        Résultat de la fonction ou None en cas d'échec
    """
    delay = initial_delay
    
    for attempt in range(max_retries):
        try:
            # Filtrer temporairement les warnings de rate limit pour les capturer
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                result = func()
                
                # Vérifier s'il y a eu des warnings de rate limit
                rate_limit_hit = False
                for warning in w:
                    warning_str = str(warning.message).lower()
                    category_str = str(warning.category).lower()
                    # Détecter les warnings de rate limit Sentinel Hub
                    if ('rate limit' in warning_str or 
                        'shratelimitwarning' in category_str or 
                        'download rate limit hit' in warning_str):
                        rate_limit_hit = True
                        print(f"⚠ Warning de rate limit détecté: {warning.message}")
                        break
                
                if rate_limit_hit:
                    if attempt < max_retries - 1:
                        print(f"⚠ Rate limit détecté, attente de {delay:.1f}s avant retry {attempt + 1}/{max_retries}")
                        time.sleep(delay)
                        delay = min(delay * backoff_factor, max_delay)
                        continue
                    else:
                        print(f"⚠ Rate limit: nombre maximum de tentatives atteint")
                        return None
                
                # Si pas de rate limit, retourner le résultat
                return result
                
        except Exception as e:
            error_str = str(e).lower()
            # Vérifier si c'est une erreur de rate limit
            if 'rate limit' in error_str or '429' in error_str or 'too many requests' in error_str:
                if attempt < max_retries - 1:
                    print(f"⚠ Rate limit erreur détectée, attente de {delay:.1f}s avant retry {attempt + 1}/{max_retries}")
                    time.sleep(delay)
                    delay = min(delay * backoff_factor, max_delay)
                    continue
                else:
                    print(f"⚠ Rate limit: nombre maximum de tentatives atteint")
                    return None
            else:
                # Autre erreur, la propager
                raise
    
    return None


class SentinelHubService:
    """Service pour récupérer les données Sentinel Hub"""
    
    def __init__(self):
        self.config = _get_sentinel_config()
        self.is_configured = self.config is not None

    def get_bbox_from_geometry(self, geometry):
        """Convertit une geometry Django en BBox Sentinel Hub"""
        if not SENTINELHUB_AVAILABLE:
            return None
        bbox = geometry.extent  # [minx, miny, maxx, maxy]
        return BBox(bbox=bbox, crs=CRS.WGS84)
    
    def lister_images_disponibles(self, geometry, start_date, end_date, max_cloud_cover=100):
        """
        Liste toutes les images Sentinel-2 L2A disponibles pour une zone et une période
        
        Args:
            geometry: Géométrie Django (Polygon, etc.)
            start_date: Date de début (str 'YYYY-MM-DD' ou date)
            end_date: Date de fin (str 'YYYY-MM-DD' ou date)
            max_cloud_cover: Couverture nuageuse maximale en pourcentage (défaut: 100)
        
        Returns:
            Liste de dictionnaires avec les métadonnées de chaque image disponible
            Chaque dictionnaire contient: 'date', 'cloud_cover', 'tile_id', etc.
        """
        if not self.is_configured or not SENTINELHUB_AVAILABLE:
            return []
        
        # Si le catalog n'est pas disponible, on retourne une liste vide
        # et on utilisera une méthode alternative
        if not CATALOG_AVAILABLE:
            print("Catalog API non disponible, utilisation de la méthode alternative")
            return []
        
        try:
            bbox = self.get_bbox_from_geometry(geometry)
            if not bbox:
                return []
            
            # Créer une instance du catalog
            catalog = SentinelHubCatalog(config=self.config)
            
            # Rechercher les images Sentinel-2 L2A
            search_iterator = catalog.search(
                collection=DataCollection.SENTINEL2_L2A,
                bbox=bbox,
                time=(start_date, end_date),
                filter=f"eo:cloud_cover<{max_cloud_cover}"
            )
            
            images = []
            for item in search_iterator:
                # Extraire les métadonnées de l'image
                properties = item.get('properties', {})
                date_acquisition = properties.get('datetime')
                cloud_cover = properties.get('eo:cloud_cover', 0)
                tile_id = properties.get('s2:mgrs_tile', '')
                
                if date_acquisition:
                    # Convertir la date ISO en objet date
                    if isinstance(date_acquisition, str):
                        date_acquisition = datetime.fromisoformat(date_acquisition.replace('Z', '+00:00'))
                    
                    images.append({
                        'date': date_acquisition.date() if isinstance(date_acquisition, datetime) else date_acquisition,
                        'datetime': date_acquisition,
                        'cloud_cover': cloud_cover,
                        'tile_id': tile_id,
                        'item_id': item.get('id', ''),
                        'properties': properties
                    })
            
            # Trier par date
            images.sort(key=lambda x: x['date'])
            
            print(f"Trouvé {len(images)} image(s) Sentinel-2 disponible(s) entre {start_date} et {end_date}")
            return images
            
        except Exception as e:
            print(f"Erreur lors de la recherche d'images dans le catalog: {e}")
            import traceback
            traceback.print_exc()
            return []

    def get_sentinel_data(self, geometry, start_date, end_date):
        """Récupère les données Sentinel-2 pour une zone et une période"""
        if not self.is_configured or not SENTINELHUB_AVAILABLE:
            return None
        
        try:
            bbox = self.get_bbox_from_geometry(geometry)
            resolution = 10
            bbox_size = bbox_to_dimensions(bbox, resolution=resolution)
            
            evalscript = """
            //VERSION=3
            function setup() {
                return {
                    input: [{
                        bands: ["B02", "B03", "B04", "B08", "B11", "B12"],
                        units: "DN"
                    }],
                    output: {
                        bands: 6,
                        sampleType: "UINT16"
                    }
                };
            }
            
            function evaluatePixel(sample) {
                return [sample.B02, sample.B03, sample.B04, sample.B08, sample.B11, sample.B12];
            }
            """
            
            request = SentinelHubRequest(
                evalscript=evalscript,
                input_data=[
                    SentinelHubRequest.input_data(
                        data_collection=DataCollection.SENTINEL2_L2A,
                        time_interval=(start_date, end_date),
                    )
                ],
                responses=[
                    SentinelHubRequest.output_response('default', MimeType.TIFF)
                ],
                bbox=bbox,
                size=bbox_size,
                config=self.config
            )
            
            # Obtenir les données avec retry en cas de rate limit
            def _get_data():
                return request.get_data()
            
            data = _executer_avec_retry(_get_data, max_retries=5, initial_delay=3.0, max_delay=120.0)
            
            if data is None:
                print(f"⚠ Impossible d'obtenir les données après plusieurs tentatives")
                return None
            
            return data[0] if data else None
        except Exception as e:
            print(f"Erreur lors de la récupération des données Sentinel: {e}")
            return None

    def telecharger_tuile_sentinel(self, geometry, start_date, end_date, format_image='PNG', save_path=None, 
                                    resolution=10, type_tuile='rgb', evalscript=None):
        """
        Télécharge une tuile Sentinel Hub et retourne le chemin du fichier sauvegardé
        
        Args:
            geometry: Géométrie Django (Polygon, etc.)
            start_date: Date de début (str 'YYYY-MM-DD' ou date)
            end_date: Date de fin (str 'YYYY-MM-DD' ou date)
            format_image: Format de sortie ('PNG' ou 'TIFF')
            save_path: Chemin où sauvegarder le fichier
            resolution: Résolution en mètres (défaut: 10)
            type_tuile: Type de tuile ('rgb', 'ndvi', etc.) pour le nom de fichier
            evalscript: Script d'évaluation personnalisé (optionnel)
        """
        if not self.is_configured or not SENTINELHUB_AVAILABLE:
            return None
        
        try:
            bbox = self.get_bbox_from_geometry(geometry)
            if not bbox:
                print("Erreur: Impossible de créer le bbox depuis la géométrie")
                return None
            
            # Calculer les dimensions selon la résolution
            # bbox_to_dimensions retourne (width, height) en pixels
            bbox_size = bbox_to_dimensions(bbox, resolution=resolution)
            
            # S'assurer que bbox_size est un tuple (width, height)
            if not isinstance(bbox_size, tuple) or len(bbox_size) != 2:
                print(f"Erreur: Dimensions invalides: {bbox_size}")
                return None
            
            width, height = bbox_size
            print(f"Dimensions calculées pour résolution {resolution}m: {width}x{height} pixels")
            
            # Evalscript par défaut pour RGB si non fourni
            if not evalscript:
                if type_tuile == 'rgb':
                    evalscript = """
                    //VERSION=3
                    function setup() {
                        return {
                            input: [{
                                bands: ["B04", "B03", "B02"],
                                units: "REFLECTANCE"
                            }],
                            output: {
                                bands: 3,
                                sampleType: "UINT8"
                            }
                        };
                    }
                    
                    function evaluatePixel(sample) {
                        // Convertir la réflectance (0-1) en RGB (0-255)
                        // Gain pour améliorer la visibilité
                        let gain = 3.0;
                        
                        // Clamp les valeurs entre 0 et 255
                        return [
                            Math.min(Math.max(sample.B04 * gain * 255, 0), 255),
                            Math.min(Math.max(sample.B03 * gain * 255, 0), 255),
                            Math.min(Math.max(sample.B02 * gain * 255, 0), 255)
                        ];
                    }
                    """
                elif type_tuile == 'ndvi':
                    evalscript = """
                    //VERSION=3
                    function setup() {
                        return {
                            input: [{
                                bands: ["B04", "B08"],
                                units: "REFLECTANCE"
                            }],
                            output: {
                                bands: 1,
                                sampleType: "UINT8"
                            }
                        };
                    }
                    
                    function evaluatePixel(sample) {
                        let ndvi = (sample.B08 - sample.B04) / (sample.B08 + sample.B04);
                        // Convertir NDVI (-1 à 1) en 0-255
                        return [Math.min(Math.max((ndvi + 1) * 127.5, 0), 255)];
                    }
                    """
                else:
                    # Par défaut RGB
                    evalscript = """
                    //VERSION=3
                    function setup() {
                        return {
                            input: [{
                                bands: ["B04", "B03", "B02"],
                                units: "REFLECTANCE"
                            }],
                            output: {
                                bands: 3,
                                sampleType: "UINT8"
                            }
                        };
                    }
                    
                    function evaluatePixel(sample) {
                        let gain = 3.0;
                        return [
                            Math.min(Math.max(sample.B04 * gain * 255, 0), 255),
                            Math.min(Math.max(sample.B03 * gain * 255, 0), 255),
                            Math.min(Math.max(sample.B02 * gain * 255, 0), 255)
                        ];
                    }
                    """
            
            # Utiliser TIFF pour obtenir des arrays numpy, puis convertir en PNG
            # Le paramètre size doit être un tuple (width, height) selon la doc Sentinel Hub
            request = SentinelHubRequest(
                evalscript=evalscript,
                input_data=[
                    SentinelHubRequest.input_data(
                        data_collection=DataCollection.SENTINEL2_L2A,
                        time_interval=(start_date, end_date),
                    )
                ],
                responses=[
                    SentinelHubRequest.output_response('default', MimeType.TIFF)
                ],
                bbox=bbox,
                size=bbox_size,  # Tuple (width, height) en pixels
                config=self.config
            )
            
            # Obtenir les données avec retry en cas de rate limit
            def _get_data():
                return request.get_data()
            
            data = _executer_avec_retry(_get_data, max_retries=5, initial_delay=3.0, max_delay=120.0)
            
            if data is None:
                print(f"⚠ Impossible d'obtenir les données après plusieurs tentatives pour la période {start_date} à {end_date}")
                return None
            
            if not data:
                print(f"Aucune donnée retournée pour la période {start_date} à {end_date}")
                return None
            
            image_data = data[0] if isinstance(data, list) else data
            
            # Vérifier que les données ne sont pas vides
            if isinstance(image_data, np.ndarray):
                if image_data.size == 0:
                    print(f"Avertissement: Image vide (size=0) pour la période {start_date} à {end_date}")
                    return None
                
                # Vérifier si l'image est entièrement noire (toutes les valeurs à 0)
                if np.all(image_data == 0):
                    print(f"Avertissement: Image entièrement noire pour la période {start_date} à {end_date}")
                    # Ne pas retourner None ici, car une image noire peut être valide (pas de données disponibles)
                
                # Normaliser le format des données vers (bands, height, width)
                resultat_normalisation = _normaliser_format_image(image_data)
                if resultat_normalisation is None:
                    return None
                
                image_data, num_bands, actual_height, actual_width = resultat_normalisation
                
                # Le bbox doit correspondre exactement aux dimensions demandées
                # Sentinel Hub retourne toujours les dimensions demandées, donc on utilise le bbox original
                bbox_coords = _extraire_coordonnees_bbox(bbox, geometry)  # [minx, miny, maxx, maxy] en WGS84
                if bbox_coords is None:
                    print("Erreur: Impossible d'extraire les coordonnées du bbox")
                    return None
                
                # Vérifier que les dimensions correspondent
                calculated_width, calculated_height = bbox_size
                if actual_width != calculated_width or actual_height != calculated_height:
                    print(f"ATTENTION: Dimensions réelles ({actual_width}x{actual_height}) diffèrent des dimensions calculées ({calculated_width}x{calculated_height})")
                    print(f"Sentinel Hub a peut-être ajusté les dimensions. Utilisation des dimensions réelles pour le bbox.")
                    
                    # Recalculer le bbox pour correspondre aux dimensions réelles
                    minx, miny, maxx, maxy = bbox_coords
                    lon_span = maxx - minx
                    lat_span = maxy - miny
                    
                    # Calculer les degrés par pixel
                    lon_per_pixel = lon_span / calculated_width if calculated_width > 0 else 0
                    lat_per_pixel = lat_span / calculated_height if calculated_height > 0 else 0
                    
                    # Nouveau bbox basé sur les dimensions réelles
                    center_lon = (minx + maxx) / 2
                    center_lat = (miny + maxy) / 2
                    
                    new_lon_span = lon_per_pixel * actual_width
                    new_lat_span = lat_per_pixel * actual_height
                    
                    bbox_coords = [
                        center_lon - new_lon_span / 2,
                        center_lat - new_lat_span / 2,
                        center_lon + new_lon_span / 2,
                        center_lat + new_lat_span / 2
                    ]
                    print(f"Bbox recalculé: {bbox_coords}")
                else:
                    print(f"Dimensions correspondent: {actual_width}x{actual_height}")
                
                # Vérifier les statistiques de l'image
                print(f"Image reçue - shape: {image_data.shape}, dimensions: {actual_width}x{actual_height}, "
                      f"bands: {num_bands}, dtype: {image_data.dtype}, "
                      f"min: {np.min(image_data)}, max: {np.max(image_data)}, mean: {np.mean(image_data):.2f}")
            else:
                print(f"Avertissement: Format de données inattendu: {type(image_data)}")
                return None
            
            # Sauvegarder la tuile si un chemin est fourni
            if save_path:
                import os
                from PIL import Image
                
                # Créer le répertoire si nécessaire
                os.makedirs(os.path.dirname(save_path), exist_ok=True)
                
                # Convertir les données numpy en image PIL et sauvegarder
                if isinstance(image_data, np.ndarray):
                    # Les données sont déjà en UINT8 grâce à l'evalscript
                    if image_data.dtype != np.uint8:
                        # Normaliser si nécessaire (devrait déjà être UINT8)
                        image_data = np.clip(image_data, 0, 255).astype(np.uint8)
                    
                    # Créer l'image PIL
                    if len(image_data.shape) == 3:
                        # Format Sentinel Hub: (bands, height, width) -> (height, width, bands)
                        if image_data.shape[0] == 3:
                            # RGB: transpose de (3, H, W) à (H, W, 3)
                            img = Image.fromarray(image_data.transpose(1, 2, 0), 'RGB')
                        else:
                            # Autre format: prendre les 3 premières bandes
                            img = Image.fromarray(image_data[:3].transpose(1, 2, 0), 'RGB')
                    elif len(image_data.shape) == 2:
                        # Grayscale
                        img = Image.fromarray(image_data, 'L')
                    else:
                        print(f"Format d'image non supporté: shape {image_data.shape}")
                        return None
                    
                    img.save(save_path, format='PNG')
                    print(f"Tuile sauvegardée: {save_path} ({actual_width}x{actual_height} pixels, {num_bands} bandes)")
                
                # Retourner les métadonnées avec le bbox et les dimensions réelles
                return {
                    'file_path': save_path,
                    'bbox': bbox_coords,  # Bbox correspondant aux dimensions réelles
                    'size': (actual_width, actual_height),  # Dimensions réelles en pixels
                    'resolution': resolution,  # Résolution demandée en mètres
                    'type_tuile': type_tuile,
                    'date_debut': start_date,
                    'date_fin': end_date,
                    'num_bands': num_bands
                }
            else:
                # Retourner les métadonnées sans sauvegarder
                return {
                    'data': image_data,
                    'bbox': bbox_coords,
                    'size': (actual_width, actual_height),
                    'resolution': resolution,
                    'type_tuile': type_tuile,
                    'date_debut': start_date,
                    'date_fin': end_date,
                    'num_bands': num_bands
                }
        except Exception as e:
            print(f"Erreur lors du téléchargement de la tuile Sentinel: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def _decouper_image_parcelle_data(self, image_data, bbox_coords, parcelle_geometry):
        """
        Découpe une image selon la géométrie de la parcelle et retourne uniquement les données.
        Version sans sauvegarde de fichier pour éviter la création de millions de fichiers.
        
        Args:
            image_data: Données de l'image (numpy array 2D)
            bbox_coords: Coordonnées du bbox [minx, miny, maxx, maxy]
            parcelle_geometry: Géométrie de la parcelle (GEOSGeometry)
        
        Returns:
            Array numpy des données découpées ou None en cas d'erreur
        """
        if not SHAPELY_AVAILABLE:
            return None
        
        try:
            from PIL import Image, ImageDraw
            import numpy as np
            
            minx, miny, maxx, maxy = bbox_coords
            height, width = image_data.shape
            
            # Convertir la géométrie GEOS en format GeoJSON pour shapely
            if isinstance(parcelle_geometry, GEOSGeometry):
                geojson_geom = json.loads(parcelle_geometry.geojson)
            else:
                geojson_geom = parcelle_geometry
            
            # Créer une géométrie shapely
            geom_shapely = shape(geojson_geom)
            
            # Créer une image PIL pour le masque
            mask_img = Image.new('L', (width, height), 0)  # 0 = masqué (noir)
            draw = ImageDraw.Draw(mask_img)
            
            # Convertir les coordonnées géographiques en coordonnées pixel
            if geom_shapely.geom_type == 'Polygon':
                exterior_coords = geom_shapely.exterior.coords
                pixel_coords = []
                
                for lon, lat in exterior_coords:
                    x = int(((lon - minx) / (maxx - minx)) * width)
                    y = int(((maxy - lat) / (maxy - miny)) * height)
                    x = max(0, min(width - 1, x))
                    y = max(0, min(height - 1, y))
                    pixel_coords.append((x, y))
                
                draw.polygon(pixel_coords, fill=255)
                
                # Gérer les trous (interior rings)
                for interior in geom_shapely.interiors:
                    hole_coords = []
                    for lon, lat in interior.coords:
                        x = int(((lon - minx) / (maxx - minx)) * width)
                        y = int(((maxy - lat) / (maxy - miny)) * height)
                        x = max(0, min(width - 1, x))
                        y = max(0, min(height - 1, y))
                        hole_coords.append((x, y))
                    draw.polygon(hole_coords, fill=0)
            
            # Convertir le masque PIL en array numpy
            mask_array = np.array(mask_img, dtype=np.uint8)
            
            # Vérifier que le masque contient des pixels visibles
            mask_visible_count = np.sum(mask_array == 255)
            image_valid_count = np.sum(image_data > 0)
            
            if mask_visible_count == 0 or image_valid_count == 0:
                # Essayer avec le bbox de la parcelle si disponible
                try:
                    parcelle_extent = parcelle_geometry.extent if hasattr(parcelle_geometry, 'extent') else None
                    if parcelle_extent and len(parcelle_extent) == 4:
                        parcelle_bbox = list(parcelle_extent)
                        minx, miny, maxx, maxy = parcelle_bbox
                        
                        if geom_shapely.geom_type == 'Polygon':
                            exterior_coords = geom_shapely.exterior.coords
                            pixel_coords_corrected = []
                            for lon, lat in exterior_coords:
                                x = int(((lon - minx) / (maxx - minx)) * width)
                                y = int(((maxy - lat) / (maxy - miny)) * height)
                                x = max(0, min(width - 1, x))
                                y = max(0, min(height - 1, y))
                                pixel_coords_corrected.append((x, y))
                            
                            mask_img_corrected = Image.new('L', (width, height), 0)
                            draw_corrected = ImageDraw.Draw(mask_img_corrected)
                            draw_corrected.polygon(pixel_coords_corrected, fill=255)
                            mask_array = np.array(mask_img_corrected, dtype=np.uint8)
                            mask_visible_count = np.sum(mask_array == 255)
                            
                            if mask_visible_count == 0:
                                return None
                except Exception:
                    return None
            
            # Appliquer le masque aux données
            masked_data = np.where(mask_array == 255, image_data, 0).astype(np.float32)
            
            return masked_data
            
        except Exception as e:
            print(f"⚠️ Erreur lors du découpage des données: {e}")
            return None
    
    def _decouper_image_parcelle(self, image_data, bbox_coords, parcelle_geometry, output_path):
        """
        Découpe une image selon la géométrie de la parcelle
        Utilise une approche pure numpy/shapely sans rasterio pour éviter les problèmes de datasets mémoire
        
        Args:
            image_data: Données de l'image (numpy array 2D)
            bbox_coords: Coordonnées du bbox [minx, miny, maxx, maxy]
            parcelle_geometry: Géométrie de la parcelle (GEOSGeometry)
            output_path: Chemin de sortie pour l'image découpée
        
        Returns:
            Chemin du fichier sauvegardé ou None en cas d'erreur
        """
        if not SHAPELY_AVAILABLE:
            print("Shapely non disponible, impossible de découper l'image")
            return None
        
        try:
            from PIL import Image, ImageDraw
            import numpy as np
            
            minx, miny, maxx, maxy = bbox_coords
            height, width = image_data.shape
            
            # Convertir la géométrie GEOS en format GeoJSON pour shapely
            if isinstance(parcelle_geometry, GEOSGeometry):
                geojson_geom = json.loads(parcelle_geometry.geojson)
            else:
                geojson_geom = parcelle_geometry
            
            # Créer une géométrie shapely
            geom_shapely = shape(geojson_geom)
            
            # Créer une image PIL pour le masque
            mask_img = Image.new('L', (width, height), 0)  # 0 = masqué (noir)
            draw = ImageDraw.Draw(mask_img)
            
            # Convertir les coordonnées géographiques en coordonnées pixel
            # Pour chaque point de la géométrie, convertir en coordonnées pixel
            if geom_shapely.geom_type == 'Polygon':
                # Récupérer les coordonnées du polygone extérieur
                exterior_coords = geom_shapely.exterior.coords
                pixel_coords = []
                
                for lon, lat in exterior_coords:
                    # Conversion de coordonnées géographiques vers pixels
                    # Clamper les coordonnées pour éviter les valeurs hors limites
                    x = int(((lon - minx) / (maxx - minx)) * width)
                    y = int(((maxy - lat) / (maxy - miny)) * height)
                    # Clamper entre 0 et width/height-1
                    x = max(0, min(width - 1, x))
                    y = max(0, min(height - 1, y))
                    pixel_coords.append((x, y))
                
                # Dessiner le polygone rempli en blanc (visible)
                draw.polygon(pixel_coords, fill=255)  # 255 = visible (blanc)
                
                # Gérer les trous (interior rings)
                for interior in geom_shapely.interiors:
                    hole_coords = []
                    for lon, lat in interior.coords:
                        x = int(((lon - minx) / (maxx - minx)) * width)
                        y = int(((maxy - lat) / (maxy - miny)) * height)
                        # Clamper entre 0 et width/height-1
                        x = max(0, min(width - 1, x))
                        y = max(0, min(height - 1, y))
                        hole_coords.append((x, y))
                    # Dessiner les trous en noir (masqué)
                    draw.polygon(hole_coords, fill=0)
            
            # Convertir le masque PIL en array numpy
            mask_array = np.array(mask_img, dtype=np.uint8)
            
            # Vérifier que le masque contient des pixels visibles
            mask_visible_count = np.sum(mask_array == 255)
            image_valid_count = np.sum(image_data > 0)
            image_total = image_data.size
            
            print(f"Découpage image: dimensions={width}x{height}")
            print(f"  Bbox utilisé: [{minx:.6f}, {miny:.6f}, {maxx:.6f}, {maxy:.6f}]")
            print(f"  Géométrie parcelle bounds: {geom_shapely.bounds}")
            print(f"  Masque: pixels visibles={mask_visible_count}/{image_total} ({100*mask_visible_count/image_total:.1f}%)")
            print(f"  Image avant masque: min={np.min(image_data)}, max={np.max(image_data)}, mean={np.mean(image_data):.2f}, "
                  f"pixels non-nuls={image_valid_count}/{image_total} ({100*image_valid_count/image_total:.1f}%)")
            
            if mask_visible_count == 0:
                print(f"⚠️ ATTENTION: Le masque ne contient aucun pixel visible! La géométrie ne correspond peut-être pas au bbox.")
                print(f"  Bbox: [{minx}, {miny}, {maxx}, {maxy}]")
                print(f"  Géométrie type: {geom_shapely.geom_type}, bounds: {geom_shapely.bounds}")
                return None
            
            if image_valid_count == 0:
                print(f"⚠️ ATTENTION: L'image ne contient aucun pixel non-nul avant masquage!")
                print(f"  Cela signifie que Sentinel Hub a retourné des données vides pour cette zone.")
                print(f"  Bbox utilisé: [{minx}, {miny}, {maxx}, {maxy}]")
                # Ne pas appliquer le masque si les données sont déjà toutes à 0
                return None
            
            # Debug: vérifier l'alignement masque/image
            mask_visible_indices = np.where(mask_array == 255)
            if len(mask_visible_indices[0]) > 0:
                # Échantillonner quelques pixels du masque pour voir leurs valeurs dans l'image
                sample_indices = min(10, len(mask_visible_indices[0]))
                sample_y = mask_visible_indices[0][:sample_indices]
                sample_x = mask_visible_indices[1][:sample_indices]
                sample_values = image_data[sample_y, sample_x]
                print(f"  Debug masque: {sample_indices} pixels visibles du masque ont des valeurs image: min={np.min(sample_values)}, max={np.max(sample_values)}, mean={np.mean(sample_values):.2f}")
            
            # Appliquer le masque aux données (1 = visible, 0 = masqué)
            # IMPORTANT: Conserver le type float32 pour préserver les valeurs, ne pas convertir en uint8 trop tôt
            masked_data = np.where(mask_array == 255, image_data, 0).astype(np.float32)
            
            # Vérifier le résultat après masquage
            masked_valid_count = np.sum(masked_data > 0)
            print(f"Image après masque: min={np.min(masked_data)}, max={np.max(masked_data)}, mean={np.mean(masked_data):.2f}, pixels non-nuls={masked_valid_count}")
            
            if masked_valid_count == 0:
                print(f"⚠️ ATTENTION: Après masquage, tous les pixels sont à 0! Problème de correspondance masque/image.")
                print(f"  Debug: pixels masque visibles={mask_visible_count}, pixels image non-nuls avant masque={image_valid_count}")
                intersection_count = np.sum((mask_array == 255) & (image_data > 0))
                print(f"  Debug: intersection masque/image non-nuls={intersection_count}")
                # Si le masque et l'image ont des pixels valides mais pas d'intersection, c'est un problème d'alignement
                if mask_visible_count > 0 and image_valid_count > 0 and intersection_count == 0:
                    print(f"  ⚠️ Le masque et l'image ont des pixels valides mais ne se chevauchent pas!")
                    print(f"  Cela suggère un problème d'alignement géographique.")
                    print(f"  Tentative de correction: utiliser le bbox de la parcelle au lieu du bbox de l'image")
                    
                    # Essayer avec le bbox de la parcelle au lieu du bbox de l'image
                    try:
                        parcelle_extent = parcelle_geometry.extent if hasattr(parcelle_geometry, 'extent') else None
                        if parcelle_extent and len(parcelle_extent) == 4:
                            parcelle_bbox = list(parcelle_extent)
                            print(f"  Nouveau bbox (parcelle): {parcelle_bbox}")
                            # Réessayer avec le bbox de la parcelle
                            minx, miny, maxx, maxy = parcelle_bbox
                            # Recalculer le masque avec le nouveau bbox
                            if geom_shapely.geom_type == 'Polygon':
                                exterior_coords = geom_shapely.exterior.coords
                                pixel_coords_corrected = []
                                for lon, lat in exterior_coords:
                                    x = int(((lon - minx) / (maxx - minx)) * width)
                                    y = int(((maxy - lat) / (maxy - miny)) * height)
                                    x = max(0, min(width - 1, x))
                                    y = max(0, min(height - 1, y))
                                    pixel_coords_corrected.append((x, y))
                                
                                mask_img_corrected = Image.new('L', (width, height), 0)
                                draw_corrected = ImageDraw.Draw(mask_img_corrected)
                                draw_corrected.polygon(pixel_coords_corrected, fill=255)
                                mask_array_corrected = np.array(mask_img_corrected, dtype=np.uint8)
                                
                                masked_data_corrected = np.where(mask_array_corrected == 255, image_data, 0).astype(np.uint8)
                                masked_valid_count_corrected = np.sum(masked_data_corrected > 0)
                                
                                if masked_valid_count_corrected > 0:
                                    print(f"  ✅ Correction réussie avec bbox parcelle: {masked_valid_count_corrected} pixels valides")
                                    masked_data = masked_data_corrected
                                    masked_valid_count = masked_valid_count_corrected
                                    # Mettre à jour bbox_coords pour les métadonnées
                                    bbox_coords = parcelle_bbox
                                else:
                                    print(f"  ❌ Correction échouée, toujours 0 pixels valides")
                                    return None
                            else:
                                return None
                        else:
                            return None
                    except Exception as e:
                        print(f"  ⚠️ Erreur lors de la tentative de correction: {e}")
                        return None
                
                if masked_valid_count == 0:
                    return None
            
            # Convertir en uint8 si nécessaire pour l'affichage PNG
            # IMPORTANT: Ne pas convertir trop tôt pour préserver les valeurs float
            # Les valeurs Sentinel sont normalisées entre 0 et 1, donc on multiplie par 255
            if masked_data.dtype != np.uint8:
                # Normaliser les valeurs entre 0 et 255 pour l'affichage
                # Les valeurs Sentinel sont déjà entre 0 et 1 généralement
                masked_data_normalized = np.clip(masked_data * 255, 0, 255).astype(np.uint8)
                masked_data = masked_data_normalized
            
            # Créer un masque pour la transparence (pixels à 0 = transparent)
            alpha = np.where(mask_array == 255, 255, 0).astype(np.uint8)
            
            # Créer l'image RGBA avec transparence
            img_rgba = Image.fromarray(
                np.stack([masked_data, masked_data, masked_data, alpha], axis=-1),
                'RGBA'
            )
            
            # Sauvegarder en PNG avec transparence
            img_rgba.save(output_path, format='PNG')
            
            return output_path
            
        except Exception as e:
            print(f"Erreur lors du découpage de l'image: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def telecharger_toutes_bandes_sentinel(self, geometry, start_date, end_date, resolution=10, save_dir=None, parcelle_geometry=None):
        """
        Télécharge toutes les bandes spectrales disponibles de Sentinel-2 L2A
        OPTIMISÉ: Combine toutes les bandes (10m + 20m + CLP + SCL) dans une seule requête Sentinel Hub
        OPTIMISÉ: Cache intelligent pour éviter les re-téléchargements
        
        Args:
            geometry: Géométrie Django (Polygon, etc.)
            start_date: Date de début (str 'YYYY-MM-DD' ou date)
            end_date: Date de fin (str 'YYYY-MM-DD' ou date)
            resolution: Résolution cible en mètres (10, 20, ou 60) - utilisé comme résolution minimale
            save_dir: Répertoire où sauvegarder les fichiers (optionnel)
            parcelle_geometry: Géométrie de parcelle pour découpage (None = pas de découpage)
        
        Returns:
            Liste de dictionnaires avec les métadonnées de chaque bande téléchargée
        """
        print(f"🔵 [telecharger_toutes_bandes_sentinel] Début (OPTIMISÉ)")
        print(f"   Période: {start_date} - {end_date}")
        print(f"   Résolution: {resolution}m")
        print(f"   Save dir: {save_dir}")
        print(f"   Parcelle geometry: {'Oui' if parcelle_geometry else 'Non'}")
        
        if not self.is_configured or not SENTINELHUB_AVAILABLE:
            print(f"❌ [telecharger_toutes_bandes_sentinel] Service non configuré ou SentinelHub non disponible")
            print(f"   is_configured={self.is_configured}, SENTINELHUB_AVAILABLE={SENTINELHUB_AVAILABLE}")
            return []
        
        # OPTIMISATION: Cache intelligent - vérifier si un TIFF existe déjà
        if save_dir:
            import hashlib
            import os
            
            # Créer un hash de la géométrie + dates + résolution comme clé de cache
            geometry_wkt = geometry.wkt if hasattr(geometry, 'wkt') else str(geometry)
            cache_key_data = f"{geometry_wkt}_{start_date}_{end_date}_{resolution}"
            cache_hash = hashlib.md5(cache_key_data.encode()).hexdigest()
            
            # Chercher un TIFF existant avec ce hash dans le nom ou les métadonnées
            # Format attendu: toutes_bandes_{resolution}m_{start_date}_{end_date}.tif
            tiff_filename = f"toutes_bandes_{resolution}m_{start_date}_{end_date}.tif"
            tiff_path = os.path.join(save_dir, tiff_filename)
            
            if os.path.exists(tiff_path):
                print(f"✅ [CACHE] TIFF trouvé: {tiff_filename}")
                print(f"   Réutilisation du fichier existant (évite re-téléchargement)")
                
                # Lire les métadonnées du TIFF pour reconstruire les résultats
                try:
                    import rasterio
                    bbox_coords = _extraire_coordonnees_bbox(self.get_bbox_from_geometry(geometry), geometry)
                    
                    with rasterio.open(tiff_path) as src:
                        num_bands = src.count
                        width = src.width
                        height = src.height
                        
                        # Lire les descriptions des bandes depuis le TIFF
                        bandes_in_tiff = []
                        bande_index_map = {}
                        for i in range(1, num_bands + 1):
                            desc = src.descriptions[i - 1] if src.descriptions else None
                            # Extraire le nom de la bande depuis la description (format: "B02 - Blue")
                            if desc:
                                band_name = desc.split(' - ')[0].strip()
                                bandes_in_tiff.append(band_name)
                                bande_index_map[band_name] = i - 1
                            else:
                                # Fallback: utiliser les indices
                                bandes_in_tiff.append(f"BAND_{i}")
                                bande_index_map[f"BAND_{i}"] = i - 1
                    
                    # Reconstruire les résultats depuis le cache
                    resultats_combines = []
                    resultats_combines.append({
                        'bande': 'ALL',
                        'nom': f'Toutes les bandes ({resolution}m)',
                        'file_path': tiff_path,
                        'bbox': bbox_coords,
                        'size': (width, height),
                        'resolution': resolution,
                        'num_bands': num_bands,
                        'bandes': bandes_in_tiff,
                        'bande_index_map': bande_index_map
                    })
                    
                    # Créer des résultats individuels pour chaque bande
                    for band_name, band_index in bande_index_map.items():
                        if band_name.startswith('BAND_'):
                            continue  # Ignorer les bandes sans nom
                        resultats_combines.append({
                            'bande': band_name,
                            'nom': SENTINEL2_BANDS.get(band_name, {}).get('name', band_name),
                            'resolution_native': SENTINEL2_BANDS.get(band_name, {}).get('resolution', resolution),
                            'resolution': resolution,
                            'file_path': tiff_path,
                            'bbox': bbox_coords,
                            'size': (width, height),
                            'bande_index': band_index,
                            'tiff_file_path': tiff_path
                        })
                    
                    print(f"✅ [CACHE] {len(resultats_combines)} résultat(s) reconstruit(s) depuis le cache")
                    return resultats_combines
                except Exception as e:
                    print(f"⚠️ [CACHE] Erreur lors de la lecture du TIFF en cache: {e}")
                    print(f"   Téléchargement normal...")
                    # Continuer avec le téléchargement normal
        
        # Définir les bandes nécessaires pour le modèle ML avec leur résolution optimale
        # Bandes à 10m : B02, B03, B04, B08
        # Bandes à 20m : B05, B06, B07, B08A (alias B8A), B11, B12
        bandes_ml = {
            'B02': 10, 'B03': 10, 'B04': 10, 'B08': 10,  # 10m
            'B05': 20, 'B06': 20, 'B07': 20, 'B08A': 20, 'B11': 20, 'B12': 20  # 20m
        }
        
        # Filtrer selon la résolution minimale demandée
        bandes_a_telecharger = []
        for band, res_optimale in bandes_ml.items():
            if res_optimale >= resolution:  # Télécharger si la résolution optimale est >= résolution demandée
                bandes_a_telecharger.append((band, res_optimale))
        
        if not bandes_a_telecharger:
            print(f"Aucune bande disponible pour la résolution minimale {resolution}m")
            return []
        
        print(f"Téléchargement de {len(bandes_a_telecharger)} bandes avec résolutions optimales:")
        for band, res in bandes_a_telecharger:
            print(f"  - {band} à {res}m")
        
        # Normaliser les noms pour Sentinel Hub (B08A -> B8A)
        def _sentinel_band_name(band_name):
            return 'B8A' if band_name == 'B08A' else band_name
        
        # Extraire toutes les bandes de réflectance (10m et 20m seront téléchargées à 10m)
        bandes_refl = [_sentinel_band_name(band) for band, _ in bandes_a_telecharger]
        
        # Utiliser la résolution la plus fine (10m) pour télécharger toutes les bandes
        # Sentinel Hub upscalera automatiquement les bandes 20m à 10m
        resolution_finale = min(res for _, res in bandes_a_telecharger)
        
        try:
            print(f"🔵 [telecharger_toutes_bandes_sentinel] Création du bbox depuis la géométrie...")
            bbox = self.get_bbox_from_geometry(geometry)
            if not bbox:
                print(f"❌ [telecharger_toutes_bandes_sentinel] Erreur: Impossible de créer le bbox depuis la géométrie")
                return []
            
            print(f"✅ [telecharger_toutes_bandes_sentinel] Bbox créé: {bbox}")
            
            # Calculer les dimensions à la résolution finale (10m)
            bbox_size = bbox_to_dimensions(bbox, resolution=resolution_finale)
            
            if not isinstance(bbox_size, tuple) or len(bbox_size) != 2:
                print(f"Erreur: Dimensions invalides pour résolution {resolution_finale}m: {bbox_size}")
                return []
            
            width, height = bbox_size
            print(f"Dimensions: {width}x{height} pixels (résolution {resolution_finale}m)")
            
            # OPTIMISATION: Deux requêtes séparées mais exécutées en parallèle pour combiner toutes les bandes
            # Requête 1: Toutes les bandes de réflectance
            bandes_refl_js = '["' + '", "'.join(bandes_refl) + '"]'
            
            evalscript_refl = f"""
//VERSION=3
function setup() {{
    return {{
        input: [{{
            bands: {bandes_refl_js},
            units: "REFLECTANCE"
        }}],
        output: {{
            bands: {len(bandes_refl)},
            sampleType: "FLOAT32"
        }}
    }};
}}

function evaluatePixel(samples) {{
    return [
        {', '.join([f'samples.{b}' for b in bandes_refl])}
    ];
}}
"""
            
            # Requête 2: CLP et SCL en DN
            evalscript_clouds = f"""
//VERSION=3
function setup() {{
    return {{
        input: [{{
            bands: ["CLP", "SCL"],
            units: "DN"
        }}],
        output: {{
            bands: 2,
            sampleType: "FLOAT32"
        }}
    }};
}}

function evaluatePixel(samples) {{
    return [samples.CLP, samples.SCL];
}}
"""
            
            print(f"🔵 [telecharger_toutes_bandes_sentinel] Création des requêtes Sentinel Hub...")
            print(f"   Bbox: {bbox}")
            print(f"   Dimensions: {width}x{height}")
            print(f"   Période: {start_date} - {end_date}")
            print(f"   Bandes réflectance: {bandes_refl}")
            print(f"   Bandes nuages: CLP, SCL")
            print(f"   Résolution: {resolution_finale}m")
            
            request_refl = SentinelHubRequest(
                evalscript=evalscript_refl,
                input_data=[
                    SentinelHubRequest.input_data(
                        data_collection=DataCollection.SENTINEL2_L2A,
                        time_interval=(start_date, end_date),
                        mosaicking_order='mostRecent'
                    )
                ],
                responses=[
                    SentinelHubRequest.output_response('default', MimeType.TIFF)
                ],
                bbox=bbox,
                size=bbox_size,
                config=self.config
            )
            
            request_clouds = SentinelHubRequest(
                evalscript=evalscript_clouds,
                input_data=[
                    SentinelHubRequest.input_data(
                        data_collection=DataCollection.SENTINEL2_L2A,
                        time_interval=(start_date, end_date),
                        mosaicking_order='mostRecent'
                    )
                ],
                responses=[
                    SentinelHubRequest.output_response('default', MimeType.TIFF)
                ],
                bbox=bbox,
                size=bbox_size,
                config=self.config
            )
            
            # Exécuter les deux requêtes en parallèle
            from concurrent.futures import ThreadPoolExecutor, as_completed
            
            def _get_data_refl():
                try:
                    result = request_refl.get_data()
                    print(f"  ✅ Données réflectance reçues de Sentinel Hub")
                    return result
                except Exception as e:
                    print(f"  ❌ Erreur lors de la requête réflectance: {e}")
                    raise
            
            def _get_data_clouds():
                try:
                    result = request_clouds.get_data()
                    print(f"  ✅ Données CLP/SCL reçues de Sentinel Hub")
                    return result
                except Exception as e:
                    print(f"  ⚠ Erreur lors de la requête CLP/SCL (continuons sans): {e}")
                    return None  # Ne pas bloquer si CLP/SCL échoue
            
            print(f"🔵 [telecharger_toutes_bandes_sentinel] Exécution des requêtes en parallèle...")
            
            # Exécuter les deux requêtes en parallèle
            from concurrent.futures import ThreadPoolExecutor
            
            def _execute_refl_with_retry():
                return _executer_avec_retry(_get_data_refl, max_retries=5, initial_delay=3.0, max_delay=120.0)
            
            def _execute_clouds_with_retry():
                return _executer_avec_retry(_get_data_clouds, max_retries=3, initial_delay=2.0, max_delay=60.0)
            
            with ThreadPoolExecutor(max_workers=2) as executor:
                future_refl = executor.submit(_execute_refl_with_retry)
                future_clouds = executor.submit(_execute_clouds_with_retry)
                
                data_refl = future_refl.result()
                data_clouds = future_clouds.result()
            
            if data_refl is None or not data_refl:
                print(f"❌ [telecharger_toutes_bandes_sentinel] Impossible d'obtenir les données réflectance pour la période {start_date} à {end_date}")
                return []
            
            print(f"✅ [telecharger_toutes_bandes_sentinel] Données réflectance obtenues: type={type(data_refl)}, shape={data_refl.shape if hasattr(data_refl, 'shape') else 'N/A'}")
            
            image_data_refl = data_refl[0] if isinstance(data_refl, list) else data_refl
            
            if not isinstance(image_data_refl, np.ndarray):
                print(f"Format de données réflectance inattendu: {type(image_data_refl)}")
                return []
            
            # Normaliser le format des données réflectance vers (bands, height, width)
            resultat_normalisation = _normaliser_format_image(image_data_refl, len(bandes_refl))
            if resultat_normalisation is None:
                print(f"❌ Erreur lors de la normalisation des données réflectance")
                return []
            
            image_data_refl_norm, num_bands_refl, actual_height, actual_width = resultat_normalisation
            
            # Traiter les données CLP/SCL si disponibles
            clp_data = None
            scl_data = None
            if data_clouds is not None and data_clouds:
                image_data_clouds = data_clouds[0] if isinstance(data_clouds, list) else data_clouds
                if isinstance(image_data_clouds, np.ndarray):
                    # Normaliser le format CLP/SCL
                    resultat_clouds = _normaliser_format_image(image_data_clouds, 2)
                    if resultat_clouds:
                        image_data_clouds_norm, num_bands_clouds, h_clouds, w_clouds = resultat_clouds
                        # Vérifier que les dimensions correspondent
                        if h_clouds == actual_height and w_clouds == actual_width:
                            clp_data = image_data_clouds_norm[0, :, :]  # CLP
                            scl_data = image_data_clouds_norm[1, :, :]  # SCL
                            # CLP est en 0-100, normaliser à 0-1
                            clp_data = clp_data / 100.0
                            print(f"  ✅ CLP/SCL extraits: shape CLP={clp_data.shape}, SCL={scl_data.shape}")
                        else:
                            print(f"  ⚠ Dimensions CLP/SCL ne correspondent pas: ({h_clouds}, {w_clouds}) vs ({actual_height}, {actual_width})")
            
            # Fusionner les données: réflectance + CLP + SCL
            if clp_data is not None and scl_data is not None:
                # Concaténer les bandes: [réflectance..., CLP, SCL]
                image_data_norm = np.concatenate([
                    image_data_refl_norm,
                    clp_data[np.newaxis, :, :],
                    scl_data[np.newaxis, :, :]
                ], axis=0)
                num_bands_actual = num_bands_refl + 2
            else:
                # Utiliser seulement les données de réflectance
                image_data_norm = image_data_refl_norm
                num_bands_actual = num_bands_refl
            
            # Calculer les cloud ratios
            cloud_ratio_clp = None
            cloud_ratio_scl = None
            
            if clp_data is not None and clp_data.size > 0:
                if parcelle_geometry:
                    # Calculer sur la parcelle découpée (sera fait plus tard lors du découpage)
                    pass
                else:
                    cloud_ratio_clp = float(np.mean(clp_data >= 0.4))
                    print(f"  Cloud ratio CLP (zone): {cloud_ratio_clp:.2%} (seuil 0.4)")
            
            if scl_data is not None and scl_data.size > 0:
                if parcelle_geometry:
                    # Calculer sur la parcelle découpée (sera fait plus tard lors du découpage)
                    pass
                else:
                    scl_mask = np.isin(scl_data.astype(np.int32), [3, 8, 9, 10, 11])
                    cloud_ratio_scl = float(np.mean(scl_mask))
                    print(f"  Cloud ratio SCL (zone): {cloud_ratio_scl:.2%} (classes nuages)")
            
            print(f"Données reçues: {num_bands_actual} bandes, dimensions {actual_width}x{actual_height}")
            
            # Obtenir le bbox
            bbox_coords = _extraire_coordonnees_bbox(bbox, geometry)  # [minx, miny, maxx, maxy]
            if bbox_coords is None:
                print("Erreur: Impossible d'extraire les coordonnées du bbox")
                return []
            
            resultats_combines = []
            
            if save_dir:
                import os
                import rasterio
                from rasterio.transform import from_bounds
                
                os.makedirs(save_dir, exist_ok=True)
                
                print(f"💾 [telecharger_toutes_bandes_sentinel] Sauvegarde du TIFF multi-bandes dans {save_dir}")
                
                # Créer le mapping des bandes dans le TIFF
                bandes_in_tiff = bandes_refl + ['CLP', 'SCL']
                bande_index_map = {}  # Mapping nom_bande -> index dans le TIFF
                for idx, band_sh in enumerate(bandes_refl):
                    # Trouver le nom original de la bande
                    band_original = None
                    for band, _ in bandes_a_telecharger:
                        if _sentinel_band_name(band) == band_sh:
                            band_original = band
                            break
                    if band_original:
                        bande_index_map[band_original] = idx
                bande_index_map['CLP'] = len(bandes_refl)
                bande_index_map['SCL'] = len(bandes_refl) + 1
                
                # Sauvegarder le TIFF multi-bandes
                tiff_filename = f"toutes_bandes_{resolution_finale}m_{start_date}_{end_date}.tif"
                tiff_path = os.path.join(save_dir, tiff_filename)
                
                # Créer le transform pour le géoréférencement
                minx, miny, maxx, maxy = bbox_coords
                transform = from_bounds(minx, miny, maxx, maxy, actual_width, actual_height)
                
                # Sauvegarder en TIFF avec géoréférencement
                with rasterio.open(
                    tiff_path,
                    'w',
                    driver='GTiff',
                    height=actual_height,
                    width=actual_width,
                    count=num_bands_actual,
                    dtype=image_data_norm.dtype,
                    crs='EPSG:4326',
                    transform=transform,
                    compress='lzw'
                ) as dst:
                    for idx, band_name in enumerate(bandes_in_tiff):
                        dst.write(image_data_norm[idx, :, :], idx + 1)
                        if band_name in SENTINEL2_BANDS:
                            desc = f"{band_name} - {SENTINEL2_BANDS[band_name]['name']}"
                        elif band_name == 'CLP':
                            desc = "CLP - Cloud probability"
                        elif band_name == 'SCL':
                            desc = "SCL - Scene classification"
                        else:
                            desc = band_name
                        dst.set_band_description(idx + 1, desc)
                
                print(f"✅ Fichier TIFF multi-bandes sauvegardé: {tiff_path}")
                
                # Créer un résultat pour le TIFF avec métadonnées
                resultats_combines.append({
                    'bande': 'ALL',
                    'nom': f'Toutes les bandes ({resolution_finale}m)',
                    'file_path': tiff_path,
                    'bbox': bbox_coords,
                    'size': (actual_width, actual_height),
                    'resolution': resolution_finale,
                    'num_bands': num_bands_actual,
                    'bandes': bandes_in_tiff,
                    'bande_index_map': bande_index_map,  # Mapping pour retrouver l'index de chaque bande
                    'cloud_ratio': cloud_ratio_clp if cloud_ratio_clp is not None else cloud_ratio_scl,
                    'cloud_ratio_clp': cloud_ratio_clp,
                    'cloud_ratio_scl': cloud_ratio_scl
                })
                
                # Créer des résultats individuels pour chaque bande (référençant le TIFF)
                for band, res_optimale in bandes_a_telecharger:
                    band_index = bande_index_map.get(band)
                    if band_index is not None:
                        resultats_combines.append({
                            'bande': band,
                            'nom': SENTINEL2_BANDS[band]['name'],
                            'resolution_native': res_optimale,
                            'resolution': resolution_finale,  # Résolution effective du TIFF
                            'file_path': tiff_path,  # Référence au TIFF
                            'bbox': bbox_coords,
                            'size': (actual_width, actual_height),
                            'bande_index': band_index,  # Index dans le TIFF
                            'tiff_file_path': tiff_path,  # Chemin du TIFF
                            'cloud_ratio': cloud_ratio_clp if cloud_ratio_clp is not None else cloud_ratio_scl,
                            'cloud_ratio_clp': cloud_ratio_clp,
                            'cloud_ratio_scl': cloud_ratio_scl
                        })
                
                # Ajouter CLP et SCL comme résultats individuels
                if clp_data is not None:
                    resultats_combines.append({
                        'bande': 'CLP',
                        'nom': SENTINEL2_BANDS['CLP']['name'],
                        'resolution_native': resolution_finale,
                        'resolution': resolution_finale,
                        'file_path': tiff_path,
                        'bbox': bbox_coords,
                        'size': (actual_width, actual_height),
                        'bande_index': len(bandes_refl),
                        'tiff_file_path': tiff_path,
                        'cloud_ratio': cloud_ratio_clp,
                        'cloud_ratio_clp': cloud_ratio_clp,
                        'cloud_ratio_scl': cloud_ratio_scl
                    })
                
                if scl_data is not None:
                    resultats_combines.append({
                        'bande': 'SCL',
                        'nom': SENTINEL2_BANDS['SCL']['name'],
                        'resolution_native': resolution_finale,
                        'resolution': resolution_finale,
                        'file_path': tiff_path,
                        'bbox': bbox_coords,
                        'size': (actual_width, actual_height),
                        'bande_index': len(bandes_refl) + 1,
                        'tiff_file_path': tiff_path,
                        'cloud_ratio': cloud_ratio_scl,
                        'cloud_ratio_clp': cloud_ratio_clp,
                        'cloud_ratio_scl': cloud_ratio_scl
                    })
            
            print(f"✅ [telecharger_toutes_bandes_sentinel] Téléchargement terminé: {len(resultats_combines)} résultat(s)")
            return resultats_combines
            
        except Exception as e:
            print(f"❌ [telecharger_toutes_bandes_sentinel] Erreur lors du téléchargement de toutes les bandes: {e}")
            import traceback
            traceback.print_exc()
            return []


class TelepacService:
    """Service pour interroger l'API Carto IGN (RPG) et vérifier les données disponibles"""
    
    def __init__(self):
        # API Carto IGN - Module RPG (publique, pas de clé nécessaire)
        self.api_base_url = 'https://apicarto.ign.fr/api/rpg/v1'
        self.is_configured = True  # API publique, toujours disponible

    def _make_valid(self, geom):
        """Rend une géométrie valide quand c'est possible (make_valid sinon buffer(0))."""
        if geom is None:
            return None
        try:
            if hasattr(geom, "valid") and not geom.valid:
                try:
                    return geom.make_valid()
                except Exception:
                    return geom.buffer(0)
            return geom
        except Exception:
            return geom
    
    def chercher_parcelles_local(self, zone, annee=None):
        """Cherche les parcelles Telepac dans la base de données locale qui intersectent avec la zone"""
        zone_geom = self._make_valid(zone.geometry)
        parcelles = TelepacParcelle.objects.filter(geometry__intersects=zone_geom)
        
        if annee:
            parcelles = parcelles.filter(annee=annee)
        
        resultats = []
        for parcelle in parcelles:
            parcelle_geom = self._make_valid(parcelle.geometry)
            zone_geom_to_use = zone_geom or zone.geometry
            try:
                # Essayer l'intersection normale
                intersection = zone_geom_to_use.intersection(parcelle_geom)
                surface_intersection = intersection.area if intersection else 0
            except Exception as e:
                # Si l'intersection échoue (géométrie invalide), essayer de corriger les géométries
                print(f"⚠️ Erreur lors de l'intersection pour la parcelle {parcelle.code_parcelle}: {e}")
                try:
                    # Corriger les géométries invalides avec buffer(0)
                    zone_geom_corrected = self._make_valid(zone_geom_to_use)
                    parcelle_geom_corrected = self._make_valid(parcelle_geom)
                    
                    # Réessayer l'intersection avec les géométries corrigées
                    intersection = zone_geom_corrected.intersection(parcelle_geom_corrected)
                    surface_intersection = intersection.area if intersection else 0
                    print(f"✅ Intersection réussie après correction des géométries pour {parcelle.code_parcelle}")
                except Exception as e2:
                    # Si la correction échoue aussi, utiliser une approximation
                    print(f"⚠️ Impossible de corriger les géométries pour {parcelle.code_parcelle}: {e2}")
                    # Utiliser la surface de la parcelle comme approximation si elle est contenue dans la zone
                    try:
                        if zone.geometry.contains(parcelle.geometry):
                            surface_intersection = parcelle.surface
                        else:
                            # Utiliser une estimation basée sur le bbox
                            zone_bbox = zone.geometry.extent
                            parcelle_bbox = parcelle.geometry.extent
                            # Calculer l'intersection des bbox
                            bbox_intersection = (
                                max(zone_bbox[0], parcelle_bbox[0]),
                                max(zone_bbox[1], parcelle_bbox[1]),
                                min(zone_bbox[2], parcelle_bbox[2]),
                                min(zone_bbox[3], parcelle_bbox[3])
                            )
                            if bbox_intersection[0] < bbox_intersection[2] and bbox_intersection[1] < bbox_intersection[3]:
                                # Estimation approximative de la surface d'intersection
                                surface_intersection = parcelle.surface * 0.5  # Estimation conservatrice
                            else:
                                surface_intersection = 0
                    except Exception as e3:
                        print(f"⚠️ Impossible d'estimer l'intersection pour {parcelle.code_parcelle}: {e3}")
                        surface_intersection = 0
            
            try:
                surface_zone = zone.geometry.area
            except Exception:
                # Si le calcul de l'aire de la zone échoue, utiliser une valeur par défaut
                surface_zone = 1.0
            
            pourcentage = (surface_intersection / surface_zone * 100) if surface_zone > 0 else 0
            
            try:
                geometry_json = json.loads(parcelle.geometry.geojson)
            except Exception:
                # Si la conversion GeoJSON échoue, utiliser None
                geometry_json = None
            
            resultats.append({
                'code_parcelle': parcelle.code_parcelle,
                'annee': parcelle.annee,
                'code_culture': parcelle.code_culture,
                'libelle_culture': parcelle.libelle_culture,
                'surface_parcelle': parcelle.surface,
                'surface_intersection': surface_intersection,
                'pourcentage_couverture': round(pourcentage, 2),
                'source': 'local',
                'geometry': geometry_json  # Ajouter la géométrie
            })
        
        return resultats
    
    def chercher_parcelles_api(self, zone, annee=None):
        """Cherche les parcelles RPG via l'API Carto IGN (publique)"""
        try:
            # L'API Carto utilise une requête POST avec geom et annee dans le body
            # Format attendu : géométrie GeoJSON en WGS84
            geometry_data = json.loads(zone.geometry.geojson)
            
            # Construire le body de la requête
            # L'API Carto attend 'geom' et optionnellement 'annee' (format string ou int selon la version)
            body = {
                'geom': geometry_data
            }
            
            # Filtrer par année si spécifiée (format string pour l'API)
            if annee:
                body['annee'] = str(annee)
            
            # Pas de clé API nécessaire pour l'API Carto IGN
            headers = {
                'Content-Type': 'application/json'
            }
            
            response = requests.post(
                self.api_base_url,
                json=body,
                headers=headers,
                timeout=30
            )
            
            if response.status_code == 200:
                data = response.json()
                # L'API Carto retourne un FeatureCollection GeoJSON
                features = data.get('features', [])
                
                resultats = []
                for feature in features:
                    props = feature.get('properties', {})
                    geom = feature.get('geometry')
                    
                    # Calculer la surface d'intersection
                    if geom:
                        try:
                            feature_geom = GEOSGeometry(json.dumps(geom))
                            intersection = zone.geometry.intersection(feature_geom)
                            surface_intersection = intersection.area if intersection else 0
                            surface_zone = zone.geometry.area
                            pourcentage = (surface_intersection / surface_zone * 100) if surface_zone > 0 else 0
                        except:
                            surface_intersection = 0
                            pourcentage = 0
                    else:
                        surface_intersection = 0
                        pourcentage = 0
                    
                    # Extraire les propriétés selon le format de l'API Carto IGN
                    id_parcel = props.get('id_parcel') or props.get('id_parcelle') or f"RPG_{len(resultats)}"
                    code_cultu = props.get('code_cultu') or props.get('code_culture') or ''
                    culture_d1 = props.get('culture_d1') or ''
                    culture_d2 = props.get('culture_d2') or ''
                    # Construire le libellé complet
                    libelle_culture = ' '.join(filter(None, [culture_d1, culture_d2])) or code_cultu or 'Non spécifié'
                    surf_parc = props.get('surf_parc') or props.get('surface') or 0.0
                    
                    annee_parcelle = annee or props.get('campagne') or props.get('annee')
                    
                    resultats.append({
                        'code_parcelle': id_parcel,
                        'annee': annee_parcelle,
                        'code_culture': code_cultu,
                        'libelle_culture': libelle_culture,
                        'surface_parcelle': surf_parc,
                        'surface_intersection': surface_intersection,
                        'pourcentage_couverture': round(pourcentage, 2),
                        'source': 'api_ign',
                        'geometry': geom,  # Ajouter la géométrie pour l'affichage
                        'properties_completes': props  # Garder toutes les propriétés pour référence
                    })
                
                return resultats
            else:
                print(f"Erreur API Carto IGN: {response.status_code} - {response.text}")
                return []
                
        except Exception as e:
            print(f"Erreur lors de l'appel à l'API Carto IGN: {e}")
            import traceback
            traceback.print_exc()
            return []
    
    def chercher_parcelles(self, zone, annee=None, utiliser_api=True):
        """Cherche les parcelles RPG (local + API Carto IGN)"""
        print(f"🔍 [chercher_parcelles] Recherche locale pour zone {zone.id}, année {annee}")
        resultats = self.chercher_parcelles_local(zone, annee)
        print(f"📊 [chercher_parcelles] {len(resultats)} parcelle(s) trouvée(s) localement")
        
        if utiliser_api:
            print(f"🌐 [chercher_parcelles] Recherche via API Carto IGN pour zone {zone.id}, année {annee}")
            try:
                resultats_api = self.chercher_parcelles_api(zone, annee)
                print(f"📊 [chercher_parcelles] {len(resultats_api)} parcelle(s) trouvée(s) via API")
                resultats.extend(resultats_api)
            except Exception as e:
                print(f"⚠️ [chercher_parcelles] Erreur lors de la recherche API: {e}")
                import traceback
                traceback.print_exc()
        
        print(f"✅ [chercher_parcelles] Total: {len(resultats)} parcelle(s) trouvée(s)")
        return resultats
    
    def enregistrer_parcelles_depuis_liste(self, zone, parcelles_trouvees, forcer_mise_a_jour=False):
        """Enregistre directement les parcelles depuis une liste déjà trouvée (évite une nouvelle recherche)"""
        print(f"💾 [enregistrer_parcelles_depuis_liste] Enregistrement de {len(parcelles_trouvees)} parcelle(s)")
        parcelles_enregistrees = []
        parcelles_mises_a_jour = []
        
        for parcelle_data in parcelles_trouvees:
                # Construire un code unique pour la parcelle
                code_parcelle = parcelle_data.get('code_parcelle')
                annee_parcelle = parcelle_data.get('annee')
                
                if not annee_parcelle:
                    print(f"⚠️ Parcelle {code_parcelle} sans année, ignorée")
                    continue
                
                # Si la parcelle vient de l'API, créer un code unique
                if parcelle_data.get('source') == 'api_ign':
                    # Utiliser l'ID de la zone + l'ID de la parcelle + l'année pour créer un code unique
                    code_parcelle_unique = f"RPG_{zone.id}_{code_parcelle}_{annee_parcelle}"
                else:
                    code_parcelle_unique = code_parcelle
                
                # Récupérer la géométrie
                geometry = None
                if parcelle_data.get('geometry'):
                    try:
                        geometry = GEOSGeometry(json.dumps(parcelle_data['geometry']))
                        
                        # Convertir MultiPolygon en Polygon si nécessaire
                        if isinstance(geometry, MultiPolygon):
                            # Prendre le polygone avec la plus grande surface
                            largest_polygon = None
                            largest_area = 0
                            for polygon in geometry:
                                area = polygon.area
                                if area > largest_area:
                                    largest_area = area
                                    largest_polygon = polygon
                            
                            if largest_polygon:
                                geometry = largest_polygon
                            else:
                                # Si aucun polygone valide, prendre le premier
                                geometry = geometry[0] if len(geometry) > 0 else None
                        
                        # Vérifier que c'est bien un Polygon
                        if not isinstance(geometry, Polygon):
                            print(f"Géométrie non supportée pour {code_parcelle}: {type(geometry)}")
                            continue
                            
                    except Exception as e:
                        print(f"Erreur lors de la conversion de la géométrie pour {code_parcelle}: {e}")
                        # Si pas de géométrie dans les données, essayer de la récupérer depuis la base locale
                        try:
                            parcelle_existante = TelepacParcelle.objects.get(
                                code_parcelle=code_parcelle,
                                annee=annee_parcelle
                            )
                            geometry = parcelle_existante.geometry
                        except TelepacParcelle.DoesNotExist:
                            continue
                else:
                    # Si pas de géométrie dans les données, essayer de la récupérer depuis la base locale
                    try:
                        parcelle_existante = TelepacParcelle.objects.get(
                            code_parcelle=code_parcelle,
                            annee=annee_parcelle
                        )
                        geometry = parcelle_existante.geometry
                    except TelepacParcelle.DoesNotExist:
                        continue
                
                if not geometry or not isinstance(geometry, Polygon):
                    continue
                
                # Créer ou mettre à jour la parcelle avec les données RPG
                code_culture = parcelle_data.get('code_culture', '')
                libelle_culture = parcelle_data.get('libelle_culture', 'Non spécifié')
                surface = parcelle_data.get('surface_parcelle', 0.0)
                
                # Log des données RPG avant enregistrement
                print(f"📋 Données RPG pour {code_parcelle} (année {annee_parcelle}): code_culture='{code_culture}', libelle='{libelle_culture}', surface={surface}")
                
                # Vérifier que les données RPG sont présentes
                if not code_culture and not libelle_culture:
                    print(f"⚠️ Parcelle {code_parcelle} sans données RPG (code_culture ou libelle_culture), utilisation des valeurs par défaut")
                    print(f"   Données complètes reçues: {parcelle_data}")
                
                # Vérifier si la parcelle existe déjà
                try:
                    parcelle_existante = TelepacParcelle.objects.get(
                        code_parcelle=code_parcelle_unique,
                        annee=annee_parcelle
                    )
                    # Parcelle existe déjà
                    created = False
                    # Si forcer_mise_a_jour, mettre à jour même les données RPG
                    if forcer_mise_a_jour:
                        parcelle_existante.code_culture = code_culture
                        parcelle_existante.libelle_culture = libelle_culture
                        parcelle_existante.surface = surface
                        parcelle_existante.geometry = geometry
                        parcelle_existante.save()
                        parcelle = parcelle_existante
                    else:
                        # Ne pas écraser les données RPG existantes si elles sont présentes
                        # Mettre à jour seulement si les données RPG sont vides
                        if not parcelle_existante.code_culture and code_culture:
                            parcelle_existante.code_culture = code_culture
                        if not parcelle_existante.libelle_culture or parcelle_existante.libelle_culture == 'Non spécifié':
                            if libelle_culture and libelle_culture != 'Non spécifié':
                                parcelle_existante.libelle_culture = libelle_culture
                        # Toujours mettre à jour la géométrie et la surface
                        parcelle_existante.geometry = geometry
                        parcelle_existante.surface = surface
                        parcelle_existante.save()
                        parcelle = parcelle_existante
                except TelepacParcelle.DoesNotExist:
                    # Créer une nouvelle parcelle
                    parcelle = TelepacParcelle.objects.create(
                        code_parcelle=code_parcelle_unique,
                        annee=annee_parcelle,
                        code_culture=code_culture,
                        libelle_culture=libelle_culture,
                        surface=surface,
                        geometry=geometry
                    )
                    created = True
                
                # Vérifier que les données RPG sont bien sauvegardées
                parcelle.refresh_from_db()
                
                # Log des données RPG enregistrées
                if created:
                    print(f"✅ Parcelle créée: {parcelle.code_parcelle} (année {parcelle.annee}) - Culture: {parcelle.libelle_culture} ({parcelle.code_culture})")
                    print(f"   Données RPG sauvegardées: code_culture='{parcelle.code_culture}', libelle='{parcelle.libelle_culture}', surface={parcelle.surface}")
                elif forcer_mise_a_jour:
                    print(f"🔄 Parcelle mise à jour: {parcelle.code_parcelle} (année {parcelle.annee}) - Culture: {parcelle.libelle_culture} ({parcelle.code_culture})")
                    print(f"   Données RPG sauvegardées: code_culture='{parcelle.code_culture}', libelle='{parcelle.libelle_culture}', surface={parcelle.surface}")
                else:
                    # Parcelle existante, vérifier que les données RPG sont présentes
                    if not parcelle.code_culture and not parcelle.libelle_culture:
                        print(f"⚠️ Parcelle existante {parcelle.code_parcelle} sans données RPG !")
                    else:
                        print(f"ℹ️ Parcelle existante: {parcelle.code_parcelle} (année {parcelle.annee}) - Culture: {parcelle.libelle_culture} ({parcelle.code_culture})")
                
                if created:
                    parcelles_enregistrees.append(parcelle)
                elif forcer_mise_a_jour:
                    parcelles_mises_a_jour.append(parcelle)
        
        print(f"💾 [enregistrer_parcelles_depuis_liste] Terminé: {len(parcelles_enregistrees)} créée(s), {len(parcelles_mises_a_jour)} mise(s) à jour")
        return {
            'enregistrees': parcelles_enregistrees,
            'mises_a_jour': parcelles_mises_a_jour,
            'total': len(parcelles_enregistrees) + len(parcelles_mises_a_jour)
        }
    
    def enregistrer_parcelles_zone(self, zone, annees=None, forcer_mise_a_jour=False):
        """Enregistre toutes les parcelles trouvées pour une zone sur plusieurs années"""
        if annees is None:
            annees = get_years_window()  # Années par défaut basées sur l'année de référence
        
        parcelles_enregistrees = []
        parcelles_mises_a_jour = []
        
        for annee in annees:
            parcelles_trouvees = self.chercher_parcelles(zone, annee, utiliser_api=True)
            
            # Utiliser la méthode optimisée qui prend directement la liste
            resultats = self.enregistrer_parcelles_depuis_liste(zone, parcelles_trouvees, forcer_mise_a_jour)
            parcelles_enregistrees.extend(resultats['enregistrees'])
            parcelles_mises_a_jour.extend(resultats['mises_a_jour'])
        
        return {
            'enregistrees': parcelles_enregistrees,
            'mises_a_jour': parcelles_mises_a_jour,
            'total': len(parcelles_enregistrees) + len(parcelles_mises_a_jour)
        }
    
    def verifier_disponibilite_zone(self, zone_id, annee=None):
        """Vérifie la disponibilité des données Telepac pour une zone"""
        try:
            zone = ZoneAnalyse.objects.get(pk=zone_id)
        except ZoneAnalyse.DoesNotExist:
            return {
                'zone_id': zone_id,
                'erreur': f'Zone {zone_id} introuvable'
            }
        
        parcelles_local = self.chercher_parcelles_local(zone, annee)
        parcelles_api = self.chercher_parcelles_api(zone, annee)
        
        return {
            'zone_id': zone_id,
            'zone_nom': zone.nom or f'Zone {zone_id}',
            'annee': annee,
            'parcelles_local': {
                'nombre': len(parcelles_local),
                'parcelles': parcelles_local
            },
            'parcelles_api': {
                'nombre': len(parcelles_api),
                'parcelles': parcelles_api,
                'api_configuree': True,
                'api_source': 'API Carto IGN (publique)'
            },
            'total_parcelles': len(parcelles_local) + len(parcelles_api),
            'donnees_disponibles': len(parcelles_local) > 0 or len(parcelles_api) > 0
        }


class CultureIdentificationService:
    """Service pour identifier les cultures à partir des données satellites"""
    
    def __init__(self):
        self.sentinel_service = SentinelHubService()
        self.telepac_service = TelepacService()
        # Service de prédiction ML (chargé à la demande)
        self._ml_predictor = None

    # --- Fenêtre temporelle basée sur les Campagnes (semis -> récolte) ---
    def _safe_date(self, year, month, day):
        """Remplace l'année en gérant les années non bissextiles."""
        try:
            return date(year, month, day)
        except ValueError:
            # Ex: 29 février -> 28 février
            if month == 2 and day == 29:
                return date(year, 2, 28)
            raise

    def _get_campagne_window(self, annee):
        """
        Calcule la fenêtre de téléchargement:
        - début: min semis (année annee-1)
        - fin: max récolte (année annee+1)
        Si aucune campagne: année civile.
        """
        campagnes = list(Campagne.objects.all())
        if not campagnes:
            return date(annee, 1, 1), date(annee, 12, 31)

        # Min semis sur toutes les campagnes (début/fin)
        semis_dates = []
        for c in campagnes:
            semis_dates.append(c.date_semis_debut)
            semis_dates.append(c.date_semis_fin)
        semis_min = min(semis_dates)

        # Max récolte sur toutes les campagnes (début/fin)
        recolte_dates = []
        for c in campagnes:
            recolte_dates.append(c.date_recolte_debut)
            recolte_dates.append(c.date_recolte_fin)
        recolte_max = max(recolte_dates)

        start = self._safe_date(annee - 1, semis_min.month, semis_min.day)
        end = self._safe_date(annee + 1, recolte_max.month, recolte_max.day)

        # Ne pas dépasser aujourd'hui pour la fin
        from datetime import date as _today_date
        end = min(end, _today_date.today())

        # Sécurité si start > end
        if start > end:
            start = date(annee, 1, 1)
            end = date(annee, 12, 31)

        return start, end

    def analyser_zone(self, zone, annee, force=False, utiliser_api=True, resume=False, parcelles_traitees=None, task_callback=None):
        """
        Analyse une zone : trouve les parcelles et les analyse
        
        Flux simplifié :
        1. Télécharger les parcelles via le RPG (pour toutes les années)
        2. Pour chaque année :
           - Télécharger les tuiles complètes de la zone
           - Créer immédiatement les objets AnalyseCulture pour chaque parcelle de cette année
        
        Le découpage des tuiles pour les parcelles individuelles se fera à la volée dans le dataset ML.
        
        Args:
            zone: ZoneAnalyse à analyser
            annee: Année d'analyse (année de référence)
            force: Force la réanalyse même si l'analyse existe déjà
            utiliser_api: Utiliser l'API Carto IGN pour chercher les parcelles
            resume: Si True, reprend l'analyse là où elle s'est arrêtée
            parcelles_traitees: Set d'IDs de parcelles déjà traitées (pour reprise)
            task_callback: Fonction callback pour mettre à jour la progression (etape, current, total, meta)
        """
        # Étape 1: Télécharger les parcelles RPG pour toutes les années
        annees_rpg = get_years_window()  # Les 5 dernières années par défaut
        print(f"📥 Étape 1: Téléchargement des RPG pour les {len(annees_rpg)} dernières années: {annees_rpg}")
        
        toutes_parcelles_trouvees = {}
        zone_etendue_geometrie = zone.geometry  # Commencer avec la zone de base
        
        for annee_rpg in annees_rpg:
            print(f"🔍 Recherche des parcelles pour la zone {zone.id}, année {annee_rpg}, utiliser_api={utiliser_api}")
            parcelles_annee = self.telepac_service.chercher_parcelles(zone, annee_rpg, utiliser_api=utiliser_api)
            print(f"📊 Année {annee_rpg}: {len(parcelles_annee) if parcelles_annee else 0} parcelle(s) trouvée(s)")
            
            if parcelles_annee:
                toutes_parcelles_trouvees[annee_rpg] = parcelles_annee
                
                # Étendre la zone avec les géométries des parcelles trouvées
                for parcelle_data in parcelles_annee:
                    if parcelle_data.get('geometry'):
                        try:
                            from django.contrib.gis.geos import GEOSGeometry
                            import json
                            geom_parcelle = GEOSGeometry(json.dumps(parcelle_data['geometry']))
                            zone_etendue_geometrie = zone_etendue_geometrie.union(geom_parcelle)
                        except Exception as e:
                            print(f"⚠️ Erreur lors de l'union de la géométrie de la parcelle: {e}")
                            continue
        
        print(f"✅ Zone étendue calculée (union de la zone + toutes les parcelles des {len(annees_rpg)} années)")
        
        # Enregistrer toutes les parcelles trouvées pour toutes les années
        # IMPORTANT: Stocker les objets TelepacParcelle créés pour les utiliser directement
        parcelles_enregistrees_par_annee = {}  # {annee: [TelepacParcelle, ...]}
        total_parcelles_enregistrees = 0
        
        for annee_rpg, parcelles_annee in toutes_parcelles_trouvees.items():
            if parcelles_annee:
                print(f"💾 Enregistrement des parcelles pour l'année {annee_rpg}: {len(parcelles_annee)} parcelle(s)")
                # IMPORTANT: S'assurer que toutes les parcelles ont bien l'année correcte
                # Corriger les années manquantes ou incorrectes avant l'enregistrement
                parcelles_a_enregistrer = []
                for p_data in parcelles_annee:
                    p_data_copy = p_data.copy()
                    # Forcer l'année à être celle de la clé du dictionnaire
                    if p_data_copy.get('annee') != annee_rpg:
                        print(f"   🔧 Correction de l'année pour parcelle {p_data_copy.get('code_parcelle')}: {p_data_copy.get('annee')} → {annee_rpg}")
                        p_data_copy['annee'] = annee_rpg
                    parcelles_a_enregistrer.append(p_data_copy)
                
                resultats = self.telepac_service.enregistrer_parcelles_depuis_liste(zone, parcelles_a_enregistrer, forcer_mise_a_jour=False)
                total_parcelles_enregistrees += resultats.get('total', 0)
                
                # IMPORTANT: Récupérer les objets TelepacParcelle créés/mis à jour
                # pour les utiliser directement sans avoir à les rechercher
                parcelles_objets = resultats.get('enregistrees', []) + resultats.get('mises_a_jour', [])
                parcelles_enregistrees_par_annee[annee_rpg] = parcelles_objets
                
                # Mettre à jour toutes_parcelles_trouvees avec les données corrigées
                toutes_parcelles_trouvees[annee_rpg] = parcelles_a_enregistrer
                
                print(f"✅ {len(parcelles_objets)} parcelle(s) enregistrée(s)/mise(s) à jour pour l'année {annee_rpg}")
            else:
                print(f"⚠️ Aucune parcelle détectée pour l'année {annee_rpg} avant analyse (zone {zone.id})")
                parcelles_enregistrees_par_annee[annee_rpg] = []
        
        print(f"✅ Total: {total_parcelles_enregistrees} parcelle(s) enregistrée(s) pour toutes les années")
        
        # IMPORTANT: Forcer un commit explicite pour s'assurer que les parcelles sont disponibles
        from django.db import transaction
        transaction.commit()
        
        # Vérifier que les parcelles sont bien disponibles après le commit
        for annee_rpg, parcelles_annee in toutes_parcelles_trouvees.items():
            if parcelles_annee:
                # Vérifier quelques parcelles pour confirmer qu'elles sont bien enregistrées
                sample_parcelle = parcelles_annee[0]
                code_sample = sample_parcelle.get('code_parcelle')
                annee_sample = sample_parcelle.get('annee', annee_rpg)
                if sample_parcelle.get('source') == 'api_ign':
                    code_unique_sample = f"RPG_{zone.id}_{code_sample}_{annee_sample}"
                else:
                    code_unique_sample = code_sample
                
                try:
                    parcelle_verif = TelepacParcelle.objects.get(
                        code_parcelle=code_unique_sample,
                        annee=annee_sample
                    )
                    print(f"✅ Vérification: Parcelle {code_unique_sample} (année {annee_sample}) bien enregistrée")
                except TelepacParcelle.DoesNotExist:
                    print(f"⚠️ Vérification: Parcelle {code_unique_sample} (année {annee_sample}) NON trouvée après commit!")
                    print(f"   Données de la parcelle: {sample_parcelle}")
        
        # Étape 2 et 3 combinées: Télécharger les tuiles et créer les analyses pour chaque année
        print(f"🚀 Étape 2-3: Téléchargement des tuiles et création des analyses pour les {len(annees_rpg)} dernières années")
        resultats_tuiles_toutes_annees = {}
        analyses = []
        
        # Identifier la dernière année RPG disponible (année maximale avec des parcelles trouvées)
        annees_avec_parcelles = [a for a in annees_rpg if toutes_parcelles_trouvees.get(a)]
        derniere_annee_rpg = max(annees_rpg) if annees_rpg else None
        parcelles_derniere_annee = toutes_parcelles_trouvees.get(derniere_annee_rpg, []) if derniere_annee_rpg else []
        
        if derniere_annee_rpg and parcelles_derniere_annee:
            print(f"📌 Dernière année RPG disponible: {derniere_annee_rpg} ({len(parcelles_derniere_annee)} parcelle(s))")
        
        for annee_rpg in annees_rpg:
            print(f"\n📥 Téléchargement des tuiles pour l'année {annee_rpg}")
            parcelles_annee = toutes_parcelles_trouvees.get(annee_rpg, [])
            
            # Pour les années entre l'année de référence et la dernière année RPG,
            # utiliser les parcelles de la dernière année RPG pour calculer les dates
            if annee_rpg > annee and parcelles_derniere_annee:
                print(f"📋 Année {annee_rpg} > année de référence {annee}: utilisation des parcelles de {derniere_annee_rpg}")
                parcelles_pour_dates = parcelles_derniere_annee
            else:
                # Pour les années <= année de référence, utiliser les parcelles de l'année courante
                parcelles_pour_dates = parcelles_annee
            
            # Calculer les dates basées sur les Campagnes des parcelles
            date_debut_campagne, date_fin_campagne = self._calculer_dates_campagnes(parcelles_pour_dates, annee_rpg)
            
            # Pour le téléchargement, toujours utiliser la zone étendue
            # Mais pour les années > année de référence, on télécharge la même zone avec les dates de la dernière année RPG
            # Activer automatiquement le découpage des parcelles pour relier les bandes aux analyses
            resultats_tuiles = self.telecharger_tuiles_completes_zone(
                zone, annee_rpg, resolution=10, force=force,
                parcelles_trouvees=parcelles_annee if parcelles_annee else None,
                zone_etendue=zone_etendue_geometrie,  # Utiliser la zone étendue
                date_debut=date_debut_campagne,  # Dates basées sur les Campagnes (de la dernière année si annee_rpg > annee)
                date_fin=date_fin_campagne,
                decouper_parcelles_auto=True  # Découper automatiquement toutes les parcelles et relier les bandes aux analyses
            )
            resultats_tuiles_toutes_annees[annee_rpg] = resultats_tuiles
            total_tuiles = sum(resultats_tuiles.values())
            print(f"✅ Année {annee_rpg}: {total_tuiles} tuile(s) téléchargée(s) pour {len(resultats_tuiles)} date(s)")
            
            # Créer immédiatement les analyses pour cette année dès que les tuiles sont téléchargées
            # Utiliser directement les objets TelepacParcelle enregistrés (pas besoin de les rechercher)
            parcelles_objets_annee = parcelles_enregistrees_par_annee.get(annee_rpg, [])
            
            if parcelles_objets_annee:
                print(f"📊 Création des analyses pour l'année {annee_rpg}: {len(parcelles_objets_annee)} parcelle(s)")
                analyses_annee = self._creer_analyses_depuis_parcelles(
                    zone, annee_rpg, parcelles_objets_annee, force, resume, parcelles_traitees, task_callback
                )
                analyses.extend(analyses_annee)
                print(f"✅ Année {annee_rpg}: {len(analyses_annee)} analyse(s) créée(s) ou récupérée(s)")
            elif annee_rpg > annee:
                # Pour les années > année de référence sans parcelles propres, créer des analyses avec les parcelles de la dernière année
                # Utiliser directement les objets TelepacParcelle de la dernière année
                parcelles_objets_derniere_annee = parcelles_enregistrees_par_annee.get(derniere_annee_rpg, [])
                
                if parcelles_objets_derniere_annee:
                    print(f"📊 Création des analyses pour l'année {annee_rpg} avec les parcelles de {derniere_annee_rpg}: {len(parcelles_objets_derniere_annee)} parcelle(s)")
                    print(f"   ⚠️ Ces analyses seront marquées comme 'culture inconnue' (année {annee_rpg} sans données RPG)")
                    
                    analyses_annee = self._creer_analyses_depuis_parcelles(
                        zone, annee_rpg, parcelles_objets_derniere_annee, force, resume, parcelles_traitees, task_callback,
                        culture_inconnue=True  # Marquer comme culture inconnue
                    )
                    analyses.extend(analyses_annee)
                    print(f"✅ Année {annee_rpg}: {len(analyses_annee)} analyse(s) créée(s) ou récupérée(s) (culture inconnue)")
        
        # Calculer le total de toutes les tuiles téléchargées
        total_tuiles_toutes_annees = sum(sum(r.values()) for r in resultats_tuiles_toutes_annees.values())
        print(f"\n🎉 Total général: {total_tuiles_toutes_annees} tuile(s) téléchargée(s) pour toutes les années")
        print(f"✅ Total analyses créées: {len(analyses)} analyse(s)")
        
        return analyses
    
    def _calculer_dates_campagnes(self, parcelles_trouvees, annee):
        """
        Calcule les dates min/max de téléchargement basées sur les Campagnes des parcelles.
        
        Args:
            parcelles_trouvees: Liste de dictionnaires de parcelles trouvées (avec code_culture)
            annee: Année pour laquelle calculer les dates
        
        Returns:
            Tuple (date_debut, date_fin) ou (None, None) si aucune campagne trouvée
        """
        if not parcelles_trouvees:
            return None, None
        
        # Récupérer tous les codes_culture uniques des parcelles
        codes_culture = set()
        for parcelle_data in parcelles_trouvees:
            code_culture = parcelle_data.get('code_culture')
            if code_culture:
                codes_culture.add(code_culture)
        
        if not codes_culture:
            print(f"⚠️ Aucun code_culture trouvé dans les parcelles pour l'année {annee}")
            return None, None
        
        # Récupérer les Campagnes correspondantes
        campagnes = Campagne.objects.filter(code_culture__in=codes_culture)
        
        if not campagnes.exists():
            print(f"⚠️ Aucune Campagne trouvée pour les codes: {codes_culture}")
            return None, None
        
        print(f"📅 Calcul des dates pour {campagnes.count()} campagne(s) sur l'année {annee}")
        
        dates_debut = []
        dates_fin = []
        
        for campagne in campagnes:
            # Extraire mois et jour des dates de semis et récolte (ignorer l'année)
            mois_semis_debut = campagne.date_semis_debut.month
            jour_semis_debut = campagne.date_semis_debut.day
            mois_semis_fin = campagne.date_semis_fin.month
            jour_semis_fin = campagne.date_semis_fin.day
            
            mois_recolte_debut = campagne.date_recolte_debut.month
            jour_recolte_debut = campagne.date_recolte_debut.day
            mois_recolte_fin = campagne.date_recolte_fin.month
            jour_recolte_fin = campagne.date_recolte_fin.day
            
            # Si mois semis > mois récolte, alors la culture s'étend sur deux années calendaires
            # Date semis = mois semis / année - 1
            if mois_semis_debut > mois_recolte_fin:
                # Culture qui s'étend sur deux années : semis en année-1, récolte en année
                date_semis_debut = date(annee - 1, mois_semis_debut, jour_semis_debut)
                date_semis_fin = date(annee - 1, mois_semis_fin, jour_semis_fin)
            else:
                # Culture dans la même année calendaire
                date_semis_debut = date(annee, mois_semis_debut, jour_semis_debut)
                date_semis_fin = date(annee, mois_semis_fin, jour_semis_fin)
            
            # Dates de récolte toujours dans l'année courante
            date_recolte_debut = date(annee, mois_recolte_debut, jour_recolte_debut)
            date_recolte_fin = date(annee, mois_recolte_fin, jour_recolte_fin)
            
            # Prendre le min des dates de semis et le max des dates de récolte
            dates_debut.append(date_semis_debut)
            dates_fin.append(date_recolte_fin)
            
            print(f"   - {campagne.code_culture} ({campagne.libelle_culture}): "
                  f"semis {date_semis_debut} - {date_semis_fin}, "
                  f"récolte {date_recolte_debut} - {date_recolte_fin}")
        
        # Calculer les dates min/max globales
        date_debut_min = min(dates_debut) if dates_debut else None
        date_fin_max = max(dates_fin) if dates_fin else None
        
        if date_debut_min and date_fin_max:
            print(f"✅ Dates calculées pour l'année {annee}: {date_debut_min} - {date_fin_max}")
        else:
            print(f"⚠️ Impossible de calculer les dates pour l'année {annee}")
        
        return date_debut_min, date_fin_max
    
    def _creer_analyses_depuis_parcelles(self, zone, annee, parcelles_objets, force=False, resume=False, parcelles_traitees=None, task_callback=None, culture_inconnue=False):
        """
        Crée les objets AnalyseCulture directement depuis les objets TelepacParcelle.
        Cette méthode évite de rechercher les parcelles dans la base de données.
        OPTIMISÉ: Utilise bulk_create et bulk_update pour réduire les requêtes DB.
        
        Args:
            zone: ZoneAnalyse
            annee: Année pour laquelle créer les analyses
            parcelles_objets: Liste d'objets TelepacParcelle (déjà enregistrés)
            force: Force la réanalyse même si l'analyse existe déjà
            resume: Si True, reprend l'analyse là où elle s'est arrêtée
            parcelles_traitees: Set d'IDs de parcelles déjà traitées (pour reprise)
            task_callback: Fonction callback pour mettre à jour la progression
            culture_inconnue: Si True, marque les analyses avec "culture inconnue" (pour années sans RPG)
        
        Returns:
            Liste des analyses créées ou récupérées
        """
        analyses = []
        
        if not parcelles_objets:
            return analyses
        
        # Mettre à jour la progression : étape de traitement des parcelles
        if task_callback:
            task_callback('traitement_parcelles', 0, len(parcelles_objets), {'total_parcelles': len(parcelles_objets), 'annee': annee})
        
        # OPTIMISATION: Précharger toutes les analyses existantes en une seule requête
        parcelle_ids = [p.id for p in parcelles_objets]
        analyses_existantes_qs = AnalyseCulture.objects.filter(
            parcelle_id__in=parcelle_ids,
            annee=annee
        ).select_related('parcelle', 'zone')
        
        # Créer un dictionnaire pour accès rapide: parcelle_id -> analyse
        analyses_existantes_dict = {a.parcelle_id: a for a in analyses_existantes_qs}
        
        # Filtrer les parcelles selon resume et force
        parcelles_a_traiter = []
        for parcelle in parcelles_objets:
            analyse_existante = analyses_existantes_dict.get(parcelle.id)
            
            # Si on reprend une analyse, sauter les parcelles déjà traitées
            if resume and parcelles_traitees is not None:
                if parcelle.id in parcelles_traitees:
                    if analyse_existante:
                        analyses.append(analyse_existante)
                    continue
            
            # Si analyse existe et pas de force, l'utiliser
            if analyse_existante and not force:
                analyses.append(analyse_existante)
                continue
            
            # Parcelle à traiter
            parcelles_a_traiter.append((parcelle, analyse_existante))
        
        if not parcelles_a_traiter:
            # Mettre à jour la progression finale
            if task_callback:
                task_callback('traitement_parcelles', len(parcelles_objets), len(parcelles_objets), {'annee': annee})
            return analyses
        
        # Séparer les analyses à créer et celles à mettre à jour
        analyses_a_creer = []
        analyses_a_mettre_a_jour = []
        
        for parcelle, analyse_existante in parcelles_a_traiter:
            if analyse_existante:
                # Mettre à jour l'analyse existante
                if zone and analyse_existante.zone != zone:
                    analyse_existante.zone = zone
                
                # Initialiser avec les données RPG si disponibles
                if culture_inconnue:
                    analyse_existante.libelle_culture = "Culture inconnue"
                    analyse_existante.code_culture = None
                    analyse_existante.confiance = None
                elif parcelle.libelle_culture:
                    analyse_existante.libelle_culture = parcelle.libelle_culture
                    analyse_existante.code_culture = parcelle.code_culture
                    analyse_existante.confiance = 1.0
                
                analyses_a_mettre_a_jour.append(analyse_existante)
            else:
                # Créer une nouvelle analyse
                nouvelle_analyse = AnalyseCulture(
                    parcelle=parcelle,
                    zone=zone,
                    annee=annee
                )
                
                # Initialiser avec les données RPG si disponibles
                if culture_inconnue:
                    nouvelle_analyse.libelle_culture = "Culture inconnue"
                    nouvelle_analyse.code_culture = None
                    nouvelle_analyse.confiance = None
                elif parcelle.libelle_culture:
                    nouvelle_analyse.libelle_culture = parcelle.libelle_culture
                    nouvelle_analyse.code_culture = parcelle.code_culture
                    nouvelle_analyse.confiance = 1.0
                
                analyses_a_creer.append(nouvelle_analyse)
        
        # OPTIMISATION: Bulk create pour les nouvelles analyses
        if analyses_a_creer:
            from django.db import transaction
            with transaction.atomic():
                AnalyseCulture.objects.bulk_create(analyses_a_creer, batch_size=100)
                # Recharger les analyses créées pour les ajouter à la liste de retour
                parcelle_ids_crees = [a.parcelle_id for a in analyses_a_creer]
                analyses_crees = AnalyseCulture.objects.filter(
                    parcelle_id__in=parcelle_ids_crees,
                    annee=annee
                ).select_related('parcelle', 'zone')
                analyses.extend(analyses_crees)
                print(f"✅ {len(analyses_a_creer)} analyse(s) créée(s) en bulk pour l'année {annee}")
        
        # OPTIMISATION: Bulk update pour les analyses existantes
        if analyses_a_mettre_a_jour:
            from django.db import transaction
            with transaction.atomic():
                AnalyseCulture.objects.bulk_update(
                    analyses_a_mettre_a_jour,
                    ['zone', 'libelle_culture', 'code_culture', 'confiance'],
                    batch_size=100
                )
                analyses.extend(analyses_a_mettre_a_jour)
                print(f"✅ {len(analyses_a_mettre_a_jour)} analyse(s) mise(s) à jour en bulk pour l'année {annee}")
        
        # Marquer les parcelles comme traitées dans la progression si resume
        if task_callback and resume:
            parcelles_traitees_ids = [p.id for p, _ in parcelles_a_traiter]
            if parcelles_traitees_ids:
                if not zone.analyse_progress:
                    zone.analyse_progress = {}
                if str(annee) not in zone.analyse_progress:
                    zone.analyse_progress[str(annee)] = {'parcelles_traitees': []}
                for parcelle_id in parcelles_traitees_ids:
                    if parcelle_id not in zone.analyse_progress[str(annee)].get('parcelles_traitees', []):
                        zone.analyse_progress[str(annee)].setdefault('parcelles_traitees', []).append(parcelle_id)
                zone.save()
        
        # Mettre à jour la progression finale
        if task_callback:
            task_callback('traitement_parcelles', len(parcelles_objets), len(parcelles_objets), {'annee': annee})
        
        return analyses
    
    def _creer_analyses_pour_annee(self, zone, annee, parcelles_data, force=False, resume=False, parcelles_traitees=None, task_callback=None, culture_inconnue=False):
        """
        Crée les objets AnalyseCulture pour les parcelles d'une année donnée.
        
        Args:
            zone: ZoneAnalyse
            annee: Année pour laquelle créer les analyses
            parcelles_data: Liste de dictionnaires de parcelles trouvées
            force: Force la réanalyse même si l'analyse existe déjà
            resume: Si True, reprend l'analyse là où elle s'est arrêtée
            parcelles_traitees: Set d'IDs de parcelles déjà traitées (pour reprise)
            task_callback: Fonction callback pour mettre à jour la progression
            culture_inconnue: Si True, marque les analyses avec "culture inconnue" (pour années sans RPG)
        
        Returns:
            Liste des analyses créées ou récupérées
        """
        analyses = []
        
        # Mettre à jour la progression : étape de traitement des parcelles
        if task_callback:
            task_callback('traitement_parcelles', 0, len(parcelles_data), {'total_parcelles': len(parcelles_data), 'annee': annee})
        
        for idx, parcelle_data in enumerate(parcelles_data):
            code_parcelle = parcelle_data['code_parcelle']
            # IMPORTANT: Utiliser l'année de la parcelle depuis les données, pas l'année courante
            # Car on peut utiliser des parcelles d'une autre année pour créer des analyses
            annee_parcelle = parcelle_data.get('annee')
            if not annee_parcelle:
                # Si pas d'année dans les données, utiliser l'année courante comme fallback
                annee_parcelle = annee
                print(f"⚠️ Parcelle {code_parcelle} sans année dans les données, utilisation de l'année courante {annee}")
            
            # Construire le code unique comme dans enregistrer_parcelles_zone
            if parcelle_data.get('source') == 'api_ign':
                code_parcelle_unique = f"RPG_{zone.id}_{code_parcelle}_{annee_parcelle}"
            else:
                code_parcelle_unique = code_parcelle
            
            # Récupérer la parcelle depuis la base de données (elle a été enregistrée ci-dessus)
            # Utiliser l'année de la parcelle (annee_parcelle), pas l'année courante (annee)
            print(f"🔍 Recherche de la parcelle: code={code_parcelle_unique}, annee={annee_parcelle}, source={parcelle_data.get('source')}")
            parcelle = None
            
            # Essayer plusieurs stratégies de recherche
            strategies = [
                # Stratégie 1: Code unique exact avec année exacte
                (code_parcelle_unique, annee_parcelle, "code_unique + année_parcelle"),
                # Stratégie 2: Code original avec année exacte
                (code_parcelle, annee_parcelle, "code_original + année_parcelle"),
                # Stratégie 3: Code unique avec année courante
                (code_parcelle_unique, annee, "code_unique + année_courante"),
                # Stratégie 4: Code original avec année courante
                (code_parcelle, annee, "code_original + année_courante"),
            ]
            
            for code_recherche, annee_recherche, description in strategies:
                try:
                    parcelle = TelepacParcelle.objects.get(
                        code_parcelle=code_recherche,
                        annee=annee_recherche
                    )
                    print(f"   ✅ Parcelle trouvée avec stratégie: {description} (code={code_recherche}, annee={annee_recherche})")
                    break
                except TelepacParcelle.DoesNotExist:
                    continue
            
            # Si toujours pas trouvée, chercher toutes les variantes possibles
            if not parcelle:
                print(f"   ⚠️ Parcelle non trouvée avec les stratégies standards")
                # Chercher toutes les parcelles avec ce code unique (toutes années)
                parcelles_code_unique = TelepacParcelle.objects.filter(code_parcelle=code_parcelle_unique)
                if parcelles_code_unique.exists():
                    annees_trouvees = [f"{p.annee}" for p in parcelles_code_unique]
                    print(f"   📋 Parcelle {code_parcelle_unique} existe avec les années: {', '.join(annees_trouvees)}")
                    # Prendre la première trouvée
                    parcelle = parcelles_code_unique.first()
                    print(f"   ✅ Utilisation de la parcelle trouvée (année {parcelle.annee})")
                else:
                    # Chercher avec le code original
                    parcelles_code_original = TelepacParcelle.objects.filter(code_parcelle=code_parcelle)
                    if parcelles_code_original.exists():
                        annees_trouvees = [f"{p.annee}" for p in parcelles_code_original]
                        print(f"   📋 Parcelle {code_parcelle} existe avec les années: {', '.join(annees_trouvees)}")
                        # Prendre la première trouvée
                        parcelle = parcelles_code_original.first()
                        print(f"   ✅ Utilisation de la parcelle trouvée (année {parcelle.annee})")
                    else:
                        # Dernière tentative: chercher par code partiel (sans préfixe RPG_)
                        if code_parcelle_unique.startswith('RPG_'):
                            # Extraire le code de base (avant-dernière partie après les underscores)
                            # Format: RPG_{zone_id}_{code_base}_{annee}
                            parts = code_parcelle_unique.split('_')
                            if len(parts) >= 4:
                                code_base = parts[-2]  # Avant-dernière partie (le code de base, ex: 4741393)
                                code_sans_prefixe = code_base
                                print(f"   🔍 Extraction du code de base depuis '{code_parcelle_unique}': '{code_base}'")
                            else:
                                # Fallback: essayer de retirer le préfixe RPG_{zone.id}_
                                code_sans_prefixe = code_parcelle_unique.replace(f'RPG_{zone.id}_', '')
                                # Si ça contient encore l'année, la retirer
                                if code_sans_prefixe.endswith(f'_{annee_parcelle}'):
                                    code_sans_prefixe = code_sans_prefixe[:-len(f'_{annee_parcelle}')]
                            
                            # Chercher toutes les parcelles qui contiennent ce code de base
                            # Essayer d'abord avec le code exact en fin de chaîne
                            parcelles_partiel = TelepacParcelle.objects.filter(code_parcelle__endswith=f'_{code_sans_prefixe}_{annee_parcelle}')
                            if not parcelles_partiel.exists():
                                # Si pas trouvé, chercher avec contains
                                parcelles_partiel = TelepacParcelle.objects.filter(code_parcelle__contains=code_sans_prefixe)
                            if parcelles_partiel.exists():
                                print(f"   📋 Parcelles trouvées avec code partiel '{code_sans_prefixe}': {parcelles_partiel.count()} parcelle(s)")
                                for p in parcelles_partiel[:10]:  # Afficher les 10 premières
                                    print(f"      - {p.code_parcelle} (année {p.annee})")
                                
                                # Prendre celle qui correspond le mieux (même année si possible)
                                parcelle_candidate = parcelles_partiel.filter(annee=annee_parcelle).first()
                                if not parcelle_candidate:
                                    parcelle_candidate = parcelles_partiel.filter(annee=annee).first()
                                if not parcelle_candidate:
                                    # Si aucune avec la bonne année, prendre la première avec le code exact
                                    parcelle_candidate = parcelles_partiel.filter(code_parcelle__endswith=f'_{code_sans_prefixe}_{annee_parcelle}').first()
                                if not parcelle_candidate:
                                    # Dernière tentative: prendre la première trouvée
                                    parcelle_candidate = parcelles_partiel.first()
                                
                                if parcelle_candidate:
                                    parcelle = parcelle_candidate
                                    print(f"   ✅ Utilisation de la parcelle {parcelle.code_parcelle} (année {parcelle.annee})")
                        
                        if not parcelle:
                            # Dernière vérification: chercher toutes les parcelles qui contiennent le code de base
                            code_base = code_parcelle if not code_parcelle.startswith('RPG_') else code_parcelle.split('_')[-1] if '_' in code_parcelle else code_parcelle
                            parcelles_similaires = TelepacParcelle.objects.filter(code_parcelle__contains=code_base)
                            if parcelles_similaires.exists():
                                print(f"   📋 Parcelles similaires trouvées avec code_base '{code_base}': {parcelles_similaires.count()} parcelle(s)")
                                for p in parcelles_similaires[:10]:  # Afficher les 10 premières
                                    print(f"      - {p.code_parcelle} (année {p.annee}, zone_id dans code: {'RPG_' in p.code_parcelle})")
                            
                            print(f"   ❌ Parcelle {code_parcelle_unique} ou {code_parcelle} n'existe pas dans la base de données")
                            print(f"   📋 Données de la parcelle: {parcelle_data}")
                            print(f"   🔍 Zone ID utilisée: {zone.id}, Année recherchée: {annee_parcelle}, Année courante: {annee}")
                            continue
            
            if not parcelle:
                print(f"   ❌ Impossible de récupérer la parcelle {code_parcelle_unique}")
                print(f"   🔍 Zone ID: {zone.id}, Code parcelle: {code_parcelle}, Année: {annee_parcelle}")
                continue
            
            # Si on reprend une analyse, sauter les parcelles déjà traitées
            if resume and parcelles_traitees is not None:
                if parcelle.id in parcelles_traitees:
                    print(f"⏭️ Parcelle {parcelle.code_parcelle} (ID: {parcelle.id}) déjà traitée, on passe")
                    # Récupérer l'analyse existante
                    analyse_existante = AnalyseCulture.objects.filter(
                        parcelle=parcelle,
                        annee=annee_parcelle
                    ).first()
                    if analyse_existante:
                        analyses.append(analyse_existante)
                    if task_callback:
                        task_callback('traitement_parcelles', idx + 1, len(parcelles_data), {'annee': annee})
                    continue
            
            # Vérifier si une analyse existe déjà pour cette parcelle
            # Utiliser l'année courante (annee) et non l'année de la parcelle (annee_parcelle)
            # car on peut créer une analyse pour une année sans RPG en utilisant une parcelle d'une autre année
            analyse_existante = AnalyseCulture.objects.filter(
                parcelle=parcelle,
                annee=annee  # Utiliser l'année courante, pas l'année de la parcelle
            ).first()
            
            if analyse_existante and not force:
                # Une analyse existe déjà et on ne force pas, l'utiliser
                print(f"✅ Parcelle {parcelle.code_parcelle}: analyse existante trouvée pour l'année {annee}")
                analyses.append(analyse_existante)
                if task_callback:
                    task_callback('traitement_parcelles', idx + 1, len(parcelles_data), {'annee': annee})
                continue
            
            # Créer ou mettre à jour l'objet AnalyseCulture directement (sans appeler analyser_parcelle)
            # Utiliser l'année courante (annee) et non l'année de la parcelle (annee_parcelle)
            analyse, created = AnalyseCulture.objects.get_or_create(
                parcelle=parcelle,
                annee=annee,  # Utiliser l'année courante, pas l'année de la parcelle
                defaults={'zone': zone}
            )
            
            # Mettre à jour la zone si nécessaire
            if zone and analyse.zone != zone:
                analyse.zone = zone
            
            # Initialiser avec les données RPG si disponibles
            if culture_inconnue:
                # Pour les années sans RPG, marquer comme "culture inconnue"
                analyse.libelle_culture = "Culture inconnue"
                analyse.code_culture = None
                analyse.confiance = None
                print(f"   ⚠️ Parcelle {parcelle.code_parcelle}: marquée comme culture inconnue (année {annee} sans RPG)")
            elif parcelle.libelle_culture:
                # Utiliser les données RPG officielles
                analyse.libelle_culture = parcelle.libelle_culture
                analyse.code_culture = parcelle.code_culture
                analyse.confiance = 1.0  # Confiance maximale car données officielles
            
            analyse.save()
            analyses.append(analyse)
            
            # Marquer la parcelle comme traitée dans la progression si resume
            if task_callback and resume:
                if not zone.analyse_progress:
                    zone.analyse_progress = {}
                if str(annee) not in zone.analyse_progress:
                    zone.analyse_progress[str(annee)] = {'parcelles_traitees': []}
                if parcelle.id not in zone.analyse_progress[str(annee)].get('parcelles_traitees', []):
                    zone.analyse_progress[str(annee)].setdefault('parcelles_traitees', []).append(parcelle.id)
                    zone.save()
            
            # Mettre à jour la progression
            if task_callback:
                task_callback('traitement_parcelles', idx + 1, len(parcelles_data), {'annee': annee})
        
        return analyses

    def analyser_parcelle(self, parcelle, zone=None, annee=None, force=False, telecharger_tuiles_auto=True):
        """
        Analyse une parcelle télépac spécifique
        
        Args:
            parcelle: TelepacParcelle à analyser
            zone: ZoneAnalyse associée (optionnel)
            annee: Année d'analyse (optionnel, utilise parcelle.annee par défaut)
            force: Force la réanalyse même si l'analyse existe déjà
            telecharger_tuiles_auto: Si True, télécharge automatiquement les tuiles depuis 5 ans
        """
        if annee is None:
            annee = parcelle.annee
        
        # Vérifier si l'analyse existe déjà
        analyse, created = AnalyseCulture.objects.get_or_create(
            parcelle=parcelle,
            annee=annee,
            defaults={'zone': zone}
        )
        
        # Si l'analyse existe déjà et qu'on ne force pas, retourner l'analyse existante
        if not created and analyse.libelle_culture and not force:
            return analyse
        
        # Mettre à jour la zone si nécessaire
        if zone and analyse.zone != zone:
            analyse.zone = zone
        
        # Définir la période (année complète)
        start_date = f"{annee}-01-01"
        end_date = f"{annee}-12-31"
        
        # Récupérer les données Sentinel pour la parcelle
        sentinel_data = self.sentinel_service.get_sentinel_data(
            parcelle.geometry,
            start_date,
            end_date
        )
        
        # Utiliser les données télépac comme référence principale
        # MAIS seulement si ce n'est pas une prédiction ML (probable)
        donnees = analyse.donnees_sentinel or {}
        is_prediction = donnees.get('probable', False) or donnees.get('prediction_ml_requise', False)
        
        if not is_prediction:
            analyse.libelle_culture = parcelle.libelle_culture
            analyse.code_culture = parcelle.code_culture
            analyse.confiance = 1.0  # Confiance maximale car données officielles
        # Si c'est une prédiction, ne pas utiliser la culture RPG - elle sera prédite par le ML
        
        # Enregistrer les données Sentinel si disponibles
        if sentinel_data is not None:
            analyse.donnees_sentinel = {
                'shape': list(sentinel_data.shape) if hasattr(sentinel_data, 'shape') else None,
                'mean': float(np.mean(sentinel_data)) if sentinel_data is not None else None,
            }
            
            # Optionnel : calculer NDVI pour validation
            mean_ndvi = self._calculer_ndvi(sentinel_data)
            if mean_ndvi is not None:
                if 'validation' not in analyse.donnees_sentinel:
                    analyse.donnees_sentinel['validation'] = {}
                analyse.donnees_sentinel['validation']['ndvi'] = float(mean_ndvi)
        
        analyse.save()
        
        # Télécharger automatiquement toutes les tuiles depuis 5 ans pour cette parcelle
        # Seulement si c'est une nouvelle analyse ou si on force, et si le téléchargement auto est activé
        # Le téléchargement se fait via Celery en arrière-plan
        if telecharger_tuiles_auto and (created or force):
            try:
                # Vérifier si une tâche est déjà en cours pour cette parcelle pour éviter les doublons
                from config import celery_app
                from .tasks import telecharger_bandes_parcelle_5_ans_task
                
                # Inspecter les tâches actives pour éviter les doublons
                inspect = celery_app.control.inspect()
                active_tasks = inspect.active()
                task_already_running = False
                
                if active_tasks:
                    for worker_name, tasks in active_tasks.items():
                        for task in tasks:
                            task_name = task.get('name', '')
                            task_args = task.get('args', [])
                            # Vérifier si c'est la même tâche pour la même parcelle
                            if (task_name == 'api.tasks.telecharger_bandes_parcelle_5_ans' and 
                                len(task_args) > 0 and task_args[0] == parcelle.id):
                                task_already_running = True
                                print(f"⚠️ Une tâche de téléchargement est déjà en cours pour la parcelle {parcelle.id}, on ne crée pas de doublon")
                                break
                        if task_already_running:
                            break
                
                if not task_already_running:
                    # Lancer le téléchargement via Celery
                    task = telecharger_bandes_parcelle_5_ans_task.delay(parcelle.id, resolution=10)
                    parcelle_code = parcelle.code_parcelle if parcelle else f"parcelle_id_{parcelle.id if parcelle else 'None'}"
                    print(f"Téléchargement automatique des bandes lancé via Celery (task_id: {task.id}) pour la parcelle {parcelle_code}")
            except Exception as e:
                # Loguer l'erreur mais ne pas faire échouer l'analyse
                # Si Celery n'est pas disponible, essayer avec threading en fallback
                parcelle_code = parcelle.code_parcelle if parcelle else f"parcelle_id_{parcelle.id if parcelle else 'None'}"
                print(f"Erreur lors du lancement du téléchargement via Celery pour la parcelle {parcelle_code}: {e}")
                try:
                    import threading
                    thread = threading.Thread(
                        target=self.telecharger_bandes_parcelle_5_ans,
                        args=(parcelle,),
                        kwargs={'resolution': 10},
                        daemon=True
                    )
                    thread.start()
                    parcelle_code = parcelle.code_parcelle if parcelle else f"parcelle_id_{parcelle.id if parcelle else 'None'}"
                    print(f"Téléchargement automatique des bandes lancé en arrière-plan (threading) pour la parcelle {parcelle_code}")
                except Exception as e2:
                    print(f"Erreur lors du lancement du téléchargement automatique des tuiles (fallback): {e2}")
                    import traceback
                    traceback.print_exc()
        
        return analyse
    
    def telecharger_bandes_parcelle_5_ans(self, parcelle, resolution=10):
        """
        Télécharge toutes les bandes Sentinel Hub pour une parcelle sur les 5 dernières années
        
        Args:
            parcelle: TelepacParcelle à traiter
            resolution: Résolution en mètres (10, 20, ou 60)
        """
        from datetime import date

        # Utiliser la fenêtre d'années définie par l'année de référence,
        # mais ne pas dépasser l'année courante pour éviter une plage vide.
        annees = get_years_window()
        annee_courante = date.today().year
        annees = [a for a in annees if a <= annee_courante]
        if not annees:
            annees = [annee_courante]
        
        parcelle_code = parcelle.code_parcelle if parcelle else f"parcelle_id_{parcelle.id if parcelle else 'None'}"
        print(f"Téléchargement automatique des bandes pour la parcelle {parcelle_code} sur {len(annees)} années: {annees}")
        
        for annee in annees:
            # Récupérer ou créer l'analyse pour cette année (sans déclencher le téléchargement auto)
            analyse, created = AnalyseCulture.objects.get_or_create(
                parcelle=parcelle,
                annee=annee,
                defaults={'zone': None}
            )
            
            # Si l'analyse n'a pas de libelle_culture, l'initialiser avec les données de la parcelle
            # MAIS seulement si ce n'est pas une prédiction ML (probable)
            donnees = analyse.donnees_sentinel or {}
            is_prediction = donnees.get('probable', False) or donnees.get('prediction_ml_requise', False)
            
            if not analyse.libelle_culture and parcelle.libelle_culture and not is_prediction:
                analyse.libelle_culture = parcelle.libelle_culture
                analyse.code_culture = parcelle.code_culture
                analyse.confiance = 1.0
                analyse.save()
            elif is_prediction and not analyse.libelle_culture:
                # Pour les prédictions, mettre un libellé temporaire
                analyse.libelle_culture = "Prédiction ML en cours..."
                analyse.code_culture = None
                analyse.confiance = None
                analyse.save()
            
            # Télécharger toutes les bandes disponibles pour cette année
            # On continue même en cas d'erreur pour ne pas bloquer le processus
            try:
                bandes = self.telecharger_bandes_analyse(
                    analyse,
                    resolution=resolution
                )
                print(f"  Année {annee}: {len(bandes)} bande(s) téléchargée(s)")
            except Exception as e:
                print(f"  ⚠ Erreur lors du téléchargement pour l'année {annee}: {e}")
                # On continue avec les autres années même en cas d'erreur
                import traceback
                traceback.print_exc()
                continue

    def telecharger_bandes_zone_optimise(self, zone, annee, resolution=10):
        """
        OPTIMISATION: Télécharge les bandes une seule fois pour toutes les parcelles d'une zone,
        puis découpe les images selon chaque parcelle.
        
        Cette méthode réduit le nombre de requêtes à Sentinel Hub en téléchargeant une seule
        grande image pour toute la zone, puis en découpant selon chaque parcelle.
        
        Args:
            zone: ZoneAnalyse
            annee: Année d'analyse
            resolution: Résolution en mètres (10, 20, ou 60)
        
        Returns:
            Dict avec le nombre de bandes créées par parcelle
        """
        from django.contrib.gis.geos import MultiPolygon
        
        # Récupérer toutes les parcelles de cette zone pour cette année
        parcelles = TelepacParcelle.objects.filter(
            annee=annee,
            geometry__intersects=zone.geometry
        )
        
        if not parcelles.exists():
            print(f"⚠️ Aucune parcelle trouvée pour la zone {zone.id} et l'année {annee}")
            return {}
        
        print(f"📦 Mode optimisé: {parcelles.count()} parcelle(s) trouvée(s) pour la zone {zone.id}")
        
        # Calculer une bbox englobante pour toutes les parcelles
        geometries_parcelles = [p.geometry for p in parcelles if p.geometry]
        if not geometries_parcelles:
            print(f"⚠️ Aucune géométrie valide pour les parcelles")
            return {}
        
        # Créer une union de toutes les géométries pour obtenir la bbox englobante
        geometry_union = geometries_parcelles[0]
        for geom in geometries_parcelles[1:]:
            try:
                geometry_union = geometry_union.union(geom)
            except Exception as e:
                print(f"⚠️ Erreur lors de l'union des géométries: {e}")
                continue
        
        # Extraire la bbox de l'union des parcelles
        bbox_union_parcelles = geometry_union.extent  # (minx, miny, maxx, maxy)
        
        # Extraire la bbox de la zone dessinée
        bbox_zone = zone.geometry.extent  # (minx, miny, maxx, maxy)
        
        # Calculer les dimensions de la zone et de l'union des parcelles
        zone_minx, zone_miny, zone_maxx, zone_maxy = bbox_zone
        zone_width = zone_maxx - zone_minx
        zone_height = zone_maxy - zone_miny
        
        union_minx, union_miny, union_maxx, union_maxy = bbox_union_parcelles
        union_width = union_maxx - union_minx
        union_height = union_maxy - union_miny
        
        # Vérifier si la zone est plus petite que l'union des parcelles
        # Si c'est le cas, utiliser au moins la taille de l'union des parcelles
        bbox_union = bbox_union_parcelles  # Par défaut, utiliser l'union des parcelles
        
        # Si la zone est plus petite que l'union des parcelles, utiliser l'union des parcelles
        if zone_width < union_width or zone_height < union_height:
            print(f"⚠️ La zone dessinée est plus petite que l'union des parcelles")
            print(f"   Zone: {zone_width:.6f}° x {zone_height:.6f}°")
            print(f"   Union parcelles: {union_width:.6f}° x {union_height:.6f}°")
            print(f"   Utilisation du bbox de l'union des parcelles comme minimum")
            bbox_union = bbox_union_parcelles
        else:
            # La zone est plus grande, mais on doit quand même s'assurer qu'on couvre toutes les parcelles
            # Utiliser l'union de la zone et de toutes les parcelles
            try:
                geometry_union_with_zone = zone.geometry.union(geometry_union)
                bbox_union = geometry_union_with_zone.extent
                print(f"✅ Bbox calculé comme union de la zone et des parcelles")
            except Exception as e:
                print(f"⚠️ Erreur lors de l'union zone/parcelles, utilisation de l'union des parcelles: {e}")
                bbox_union = bbox_union_parcelles
        
        # Ajouter un buffer autour de la bbox pour s'assurer que le téléchargement dépasse des parcelles
        # Buffer de 500 mètres (environ 0.0045 degrés à la latitude de la France)
        # Calculer un buffer proportionnel à la taille de la bbox
        minx, miny, maxx, maxy = bbox_union
        width = maxx - minx
        height = maxy - miny
        
        # Buffer de 5% de la taille de la bbox, avec un minimum de 500m (~0.0045 degrés)
        buffer_lon = max(width * 0.05, 0.0045)
        buffer_lat = max(height * 0.05, 0.0045)
        
        # Étendre la bbox avec le buffer
        bbox_union_buffered = (
            minx - buffer_lon,
            miny - buffer_lat,
            maxx + buffer_lon,
            maxy + buffer_lat
        )
        
        bbox_polygon = Polygon.from_bbox(bbox_union_buffered)
        
        print(f"✅ Bbox englobante calculée: {bbox_union}")
        print(f"✅ Bbox avec buffer (5% min 500m): {bbox_union_buffered}")
        print(f"   Buffer appliqué: lon={buffer_lon:.6f}°, lat={buffer_lat:.6f}°")
        
        # Définir la période pour l'année
        date_debut_annee = date(annee, 1, 1)
        from datetime import date as _today_date
        date_fin_theorique = date(annee, 12, 31)
        date_fin_annee = min(date_fin_theorique, _today_date.today())
        
        # Lister les images disponibles
        images_disponibles = self.sentinel_service.lister_images_disponibles(
            bbox_polygon,
            date_debut_annee.strftime('%Y-%m-%d'),
            date_fin_annee.strftime('%Y-%m-%d'),
            max_cloud_cover=100
        )
        images_disponibles.sort(key=lambda img: img.get('date'), reverse=True)
        
        print(f"📥 {len(images_disponibles)} image(s) disponible(s) pour la bbox englobante")
        
        if not images_disponibles:
            print(f"⚠️ Aucune image disponible, utilisation de la méthode par périodes hebdomadaires")
            periodes = list(reversed(self._generer_periodes_hebdomadaires(annee)))
            # Pour simplifier, on utilise la méthode classique par période
            # TODO: Implémenter le téléchargement optimisé par période
            return {}
        
        resultats_par_parcelle = {}
        import os
        from django.conf import settings
        
        # Créer un répertoire temporaire pour les images brutes (sans découpage)
        temp_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel', f"zone_{zone.id}_{annee}_temp")
        os.makedirs(temp_dir, exist_ok=True)
        
        # Télécharger les bandes pour chaque image disponible
        for idx, image_info in enumerate(images_disponibles):
            image_date = image_info['date']
            
            if idx > 0:
                delay = 0.01
                print(f"Attente de {delay}s avant le téléchargement suivant...")
                time.sleep(delay)
            
            # Utiliser une fenêtre de ±1 jour autour de la date de l'image
            date_debut_image = image_date - timedelta(days=1)
            date_fin_image = image_date + timedelta(days=1)
            
            print(f"\n📥 Téléchargement optimisé pour l'image du {image_date}")
            
            # Télécharger toutes les bandes pour cette image (SANS découpage)
            resultats_bandes = self.sentinel_service.telecharger_toutes_bandes_sentinel(
                bbox_polygon,
                date_debut_image.strftime('%Y-%m-%d'),
                date_fin_image.strftime('%Y-%m-%d'),
                resolution=resolution,
                save_dir=temp_dir,
                parcelle_geometry=None  # Pas de découpage à ce stade
            )
            
            if not resultats_bandes:
                print(f"⚠️ Aucune bande téléchargée pour l'image du {image_date}")
                continue
            
            # Séparer les bandes de réflectance et les bandes CLP/SCL
            bandes_reflectance = [r for r in resultats_bandes if r['bande'] not in ['ALL', 'CLP', 'SCL']]
            bande_clp = next((r for r in resultats_bandes if r['bande'] == 'CLP'), None)
            bande_scl = next((r for r in resultats_bandes if r['bande'] == 'SCL'), None)
            
            # Pour chaque parcelle, découper les images téléchargées
            for parcelle in parcelles:
                if not parcelle.geometry:
                    continue
                
                # Récupérer ou créer l'analyse pour cette parcelle
                analyse, _ = AnalyseCulture.objects.get_or_create(
                    parcelle=parcelle,
                    annee=annee,
                    defaults={'zone': zone}
                )
                
                # Créer le répertoire de destination pour cette parcelle
                save_dir_parcelle = os.path.join(
                    settings.MEDIA_ROOT, 
                    'bandes_sentinel', 
                    f"{parcelle.code_parcelle}_{annee}"
                )
                os.makedirs(save_dir_parcelle, exist_ok=True)
                
                # IMPORTANT: Calculer les cloud_ratio sur la parcelle découpée
                cloud_ratio_clp_parcelle = None
                cloud_ratio_scl_parcelle = None
                
                # Découper CLP et SCL pour cette parcelle et calculer les cloud_ratio
                if bande_clp:
                    try:
                        from PIL import Image
                        import numpy as np
                        
                        clp_path_brut = bande_clp['file_path']
                        clp_img_brute = Image.open(clp_path_brut)
                        # CLP est normalisé 0-1, charger comme float puis multiplier par 255 pour avoir 0-255
                        clp_array = np.array(clp_img_brute.convert('L'), dtype=np.float32) / 255.0
                        
                        bbox_coords_clp = bande_clp.get('bbox')
                        if bbox_coords_clp:
                            # Créer un masque pour la parcelle
                            minx, miny, maxx, maxy = bbox_coords_clp
                            height, width = clp_array.shape
                            
                            if SHAPELY_AVAILABLE:
                                from shapely.geometry import shape
                                geojson_geom = json.loads(parcelle.geometry.geojson)
                                geom_shapely = shape(geojson_geom)
                                
                                # Créer un masque pour la parcelle
                                mask_array = np.zeros((height, width), dtype=np.uint8)
                                if geom_shapely.geom_type == 'Polygon':
                                    exterior_coords = geom_shapely.exterior.coords
                                    pixel_coords = []
                                    for lon, lat in exterior_coords:
                                        x = int(((lon - minx) / (maxx - minx)) * width)
                                        y = int(((maxy - lat) / (maxy - miny)) * height)
                                        pixel_coords.append((x, y))
                                    
                                    # Remplir le masque
                                    from PIL import Image, ImageDraw
                                    mask_img = Image.new('L', (width, height), 0)
                                    draw = ImageDraw.Draw(mask_img)
                                    draw.polygon(pixel_coords, fill=255)
                                    mask_array = np.array(mask_img, dtype=np.uint8)
                                
                                # Calculer cloud_ratio_clp sur la partie découpée
                                clp_masked = np.where(mask_array == 255, clp_array, np.nan)
                                clp_valid = clp_masked[~np.isnan(clp_masked)]
                                if clp_valid.size > 0:
                                    cloud_ratio_clp_parcelle = float(np.mean(clp_valid >= 0.4))
                                    print(f"  Cloud ratio CLP (parcelle {parcelle.code_parcelle}): {cloud_ratio_clp_parcelle:.2%}")
                    except Exception as e:
                        print(f"⚠️ Erreur lors du calcul CLP pour la parcelle {parcelle.code_parcelle}: {e}")
                
                if bande_scl:
                    try:
                        from PIL import Image
                        import numpy as np
                        
                        scl_path_brut = bande_scl['file_path']
                        scl_img_brute = Image.open(scl_path_brut)
                        # SCL est en valeurs 0-11, charger directement
                        scl_array = np.array(scl_img_brute.convert('L'), dtype=np.int32)
                        
                        bbox_coords_scl = bande_scl.get('bbox')
                        if bbox_coords_scl:
                            # Créer un masque pour la parcelle
                            minx, miny, maxx, maxy = bbox_coords_scl
                            height, width = scl_array.shape
                            
                            if SHAPELY_AVAILABLE:
                                from shapely.geometry import shape
                                geojson_geom = json.loads(parcelle.geometry.geojson)
                                geom_shapely = shape(geojson_geom)
                                
                                # Créer un masque pour la parcelle
                                mask_array = np.zeros((height, width), dtype=np.uint8)
                                if geom_shapely.geom_type == 'Polygon':
                                    exterior_coords = geom_shapely.exterior.coords
                                    pixel_coords = []
                                    for lon, lat in exterior_coords:
                                        x = int(((lon - minx) / (maxx - minx)) * width)
                                        y = int(((maxy - lat) / (maxy - miny)) * height)
                                        pixel_coords.append((x, y))
                                    
                                    # Remplir le masque
                                    from PIL import Image, ImageDraw
                                    mask_img = Image.new('L', (width, height), 0)
                                    draw = ImageDraw.Draw(mask_img)
                                    draw.polygon(pixel_coords, fill=255)
                                    mask_array = np.array(mask_img, dtype=np.uint8)
                                
                                # Calculer cloud_ratio_scl sur la partie découpée
                                scl_masked = np.where(mask_array == 255, scl_array, -1)
                                scl_valid = scl_masked[scl_masked >= 0]
                                if scl_valid.size > 0:
                                    scl_mask_clouds = np.isin(scl_valid, [3, 8, 9, 10, 11])
                                    cloud_ratio_scl_parcelle = float(np.mean(scl_mask_clouds))
                                    print(f"  Cloud ratio SCL (parcelle {parcelle.code_parcelle}): {cloud_ratio_scl_parcelle:.2%}")
                    except Exception as e:
                        print(f"⚠️ Erreur lors du calcul SCL pour la parcelle {parcelle.code_parcelle}: {e}")
                
                # Utiliser les cloud_ratio calculés sur la parcelle (ou None si non disponibles)
                cloud_ratio_parcelle = cloud_ratio_clp_parcelle if cloud_ratio_clp_parcelle is not None else cloud_ratio_scl_parcelle
                
                # Découper chaque bande de réflectance selon la géométrie de la parcelle
                for resultat_bande in bandes_reflectance:
                    nom_bande = resultat_bande['bande']
                    file_path_brut = resultat_bande['file_path']
                    
                    # Nom du fichier découpé
                    date_debut_str = date_debut_image.strftime('%Y-%m-%d')
                    date_fin_str = date_fin_image.strftime('%Y-%m-%d')
                    nom_fichier_decoupe = f"bande_{nom_bande}_{date_debut_str}_{date_fin_str}.png"
                    file_path_decoupe = os.path.join(save_dir_parcelle, nom_fichier_decoupe)
                    
                    # Charger l'image brute et la découper
                    try:
                        from PIL import Image
                        import numpy as np
                        
                        # Charger l'image brute
                        img_brute = Image.open(file_path_brut)
                        img_array = np.array(img_brute.convert('L'), dtype=np.uint8)
                        
                        # Vérifier les dimensions de l'image
                        expected_size = resultat_bande.get('size')  # (width, height)
                        actual_size = (img_array.shape[1], img_array.shape[0])  # (width, height)
                        
                        print(f"  Image brute chargée: {file_path_brut}")
                        print(f"  Dimensions attendues: {expected_size}, dimensions réelles: {actual_size}")
                        
                        # Découper selon la géométrie de la parcelle
                        bbox_coords = resultat_bande.get('bbox')
                        if bbox_coords:
                            # Vérifier que la géométrie de la parcelle intersecte avec le bbox
                            from django.contrib.gis.geos import Polygon as GeoPolygon
                            bbox_polygon = GeoPolygon.from_bbox(bbox_coords)
                            if not parcelle.geometry.intersects(bbox_polygon):
                                print(f"⚠️ La géométrie de la parcelle {parcelle.code_parcelle} n'intersecte pas avec le bbox de l'image")
                                print(f"  Bbox image: {bbox_coords}")
                                print(f"  Bbox parcelle: {parcelle.geometry.extent}")
                                continue
                            
                            # Vérifier que les dimensions de l'image correspondent au bbox
                            # Le bbox devrait correspondre aux dimensions de l'image téléchargée
                            expected_size = resultat_bande.get('size')  # (width, height)
                            if expected_size:
                                expected_width, expected_height = expected_size
                                actual_width, actual_height = img_array.shape[1], img_array.shape[0]
                                if expected_width != actual_width or expected_height != actual_height:
                                    print(f"⚠️ Dimensions inattendues: attendu {expected_width}x{expected_height}, réel {actual_width}x{actual_height}")
                                    print(f"  Le bbox pourrait ne pas correspondre à l'image téléchargée")
                            
                            clipped_path = self.sentinel_service._decouper_image_parcelle(
                                img_array,
                                bbox_coords,
                                parcelle.geometry,
                                file_path_decoupe
                            )
                            
                            if clipped_path:
                                # Créer l'enregistrement BandeSentinel avec les cloud_ratio calculés sur la parcelle
                                resultat_decoupe = {
                                    'bande': nom_bande,
                                    'file_path': clipped_path,
                                    'bbox': bbox_coords,
                                    'size': resultat_bande.get('size'),
                                    'resolution': resolution,
                                    'cloud_ratio': cloud_ratio_parcelle,
                                    'cloud_ratio_clp': cloud_ratio_clp_parcelle,
                                    'cloud_ratio_scl': cloud_ratio_scl_parcelle
                                }
                                
                                bande = self._creer_bande_sentinel(
                                    analyse,
                                    parcelle,
                                    resultat_decoupe,
                                    image_date,
                                    image_date,
                                    resolution,
                                    metadata_extra={
                                        'cloud_cover': image_info.get('cloud_cover'),
                                        'tile_id': image_info.get('tile_id'),
                                        'item_id': image_info.get('item_id'),
                                        'cloud_ratio': cloud_ratio_parcelle,
                                        'cloud_ratio_clp': cloud_ratio_clp_parcelle,
                                        'cloud_ratio_scl': cloud_ratio_scl_parcelle,
                                        'telecharge_mode': 'optimise'
                                    },
                                    geometry=parcelle.geometry
                                )
                                
                                if bande:
                                    if parcelle.id not in resultats_par_parcelle:
                                        resultats_par_parcelle[parcelle.id] = 0
                                    resultats_par_parcelle[parcelle.id] += 1
                    except Exception as e:
                        print(f"⚠️ Erreur lors du découpage pour la parcelle {parcelle.code_parcelle}, bande {nom_bande}: {e}")
                        import traceback
                        traceback.print_exc()
                        continue
        
        # Nettoyer le répertoire temporaire
        try:
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)
            print(f"✅ Répertoire temporaire nettoyé: {temp_dir}")
        except Exception as e:
            print(f"⚠️ Erreur lors du nettoyage du répertoire temporaire: {e}")
        
        print(f"✅ Téléchargement optimisé terminé: {sum(resultats_par_parcelle.values())} bande(s) créée(s) au total")
        return resultats_par_parcelle
    
    def telecharger_bandes_zone_optimise_n1(self, zone, annee, parcelles_n1, resolution=10):
        """
        OPTIMISATION: Télécharge les bandes une seule fois pour toutes les parcelles n-1 d'une zone,
        puis découpe les images selon chaque parcelle n-1.
        
        Similaire à telecharger_bandes_zone_optimise mais pour les parcelles n-1 :
        - Utilise les géométries des parcelles n-1 pour le découpage
        - Télécharge les bandes pour l'année n (pas n-1)
        
        Args:
            zone: ZoneAnalyse
            annee: Année d'analyse (année n)
            parcelles_n1: QuerySet des parcelles de l'année n-1
            resolution: Résolution en mètres (10, 20, ou 60)
        
        Returns:
            Dict avec le nombre de bandes créées par parcelle
        """
        from django.contrib.gis.geos import MultiPolygon
        
        if not parcelles_n1.exists():
            print(f"⚠️ Aucune parcelle n-1 trouvée pour la zone {zone.id}")
            return {}
        
        print(f"📦 Mode optimisé n-1: {parcelles_n1.count()} parcelle(s) n-1 trouvée(s) pour la zone {zone.id}")
        
        # Calculer une bbox englobante pour toutes les parcelles n-1
        geometries_parcelles = [p.geometry for p in parcelles_n1 if p.geometry]
        if not geometries_parcelles:
            print(f"⚠️ Aucune géométrie valide pour les parcelles n-1")
            return {}
        
        # Créer une union de toutes les géométries pour obtenir la bbox englobante
        geometry_union = geometries_parcelles[0]
        for geom in geometries_parcelles[1:]:
            try:
                geometry_union = geometry_union.union(geom)
            except Exception as e:
                print(f"⚠️ Erreur lors de l'union des géométries n-1: {e}")
                continue
        
        # Extraire la bbox de l'union des parcelles n-1
        bbox_union_parcelles = geometry_union.extent  # (minx, miny, maxx, maxy)
        
        # Extraire la bbox de la zone dessinée
        bbox_zone = zone.geometry.extent  # (minx, miny, maxx, maxy)
        
        # Calculer les dimensions de la zone et de l'union des parcelles
        zone_minx, zone_miny, zone_maxx, zone_maxy = bbox_zone
        zone_width = zone_maxx - zone_minx
        zone_height = zone_maxy - zone_miny
        
        union_minx, union_miny, union_maxx, union_maxy = bbox_union_parcelles
        union_width = union_maxx - union_minx
        union_height = union_maxy - union_miny
        
        # Vérifier si la zone est plus petite que l'union des parcelles
        # Si c'est le cas, utiliser au moins la taille de l'union des parcelles
        bbox_union = bbox_union_parcelles  # Par défaut, utiliser l'union des parcelles
        
        # Si la zone est plus petite que l'union des parcelles, utiliser l'union des parcelles
        if zone_width < union_width or zone_height < union_height:
            print(f"⚠️ La zone dessinée est plus petite que l'union des parcelles n-1")
            print(f"   Zone: {zone_width:.6f}° x {zone_height:.6f}°")
            print(f"   Union parcelles n-1: {union_width:.6f}° x {union_height:.6f}°")
            print(f"   Utilisation du bbox de l'union des parcelles n-1 comme minimum")
            bbox_union = bbox_union_parcelles
        else:
            # La zone est plus grande, mais on doit quand même s'assurer qu'on couvre toutes les parcelles
            # Utiliser l'union de la zone et de toutes les parcelles
            try:
                geometry_union_with_zone = zone.geometry.union(geometry_union)
                bbox_union = geometry_union_with_zone.extent
                print(f"✅ Bbox calculé comme union de la zone et des parcelles n-1")
            except Exception as e:
                print(f"⚠️ Erreur lors de l'union zone/parcelles n-1, utilisation de l'union des parcelles: {e}")
                bbox_union = bbox_union_parcelles
        
        # Ajouter un buffer autour de la bbox pour s'assurer que le téléchargement dépasse des parcelles
        minx, miny, maxx, maxy = bbox_union
        width = maxx - minx
        height = maxy - miny
        
        # Buffer de 5% de la taille de la bbox, avec un minimum de 500m (~0.0045 degrés)
        buffer_lon = max(width * 0.05, 0.0045)
        buffer_lat = max(height * 0.05, 0.0045)
        
        # Étendre la bbox avec le buffer
        bbox_union_buffered = (
            minx - buffer_lon,
            miny - buffer_lat,
            maxx + buffer_lon,
            maxy + buffer_lat
        )
        
        bbox_polygon = Polygon.from_bbox(bbox_union_buffered)
        
        print(f"✅ Bbox englobante calculée pour parcelles n-1: {bbox_union}")
        print(f"✅ Bbox avec buffer (5% min 500m): {bbox_union_buffered}")
        
        # Définir la période pour l'année n (pas n-1)
        date_debut_annee = date(annee, 1, 1)
        from datetime import date as _today_date
        date_fin_theorique = date(annee, 12, 31)
        date_fin_annee = min(date_fin_theorique, _today_date.today())
        
        # Lister les images disponibles pour l'année n
        images_disponibles = self.sentinel_service.lister_images_disponibles(
            bbox_polygon,
            date_debut_annee.strftime('%Y-%m-%d'),
            date_fin_annee.strftime('%Y-%m-%d'),
            max_cloud_cover=100
        )
        images_disponibles.sort(key=lambda img: img.get('date'), reverse=True)
        
        print(f"📥 {len(images_disponibles)} image(s) disponible(s) pour la bbox englobante (année {annee})")
        
        if not images_disponibles:
            print(f"⚠️ Aucune image disponible pour l'année {annee}, pas de téléchargement pour parcelles n-1")
            return {}
        
        resultats_par_parcelle = {}
        import os
        from django.conf import settings
        
        # Créer un répertoire temporaire pour les images brutes (sans découpage)
        temp_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel', f"zone_{zone.id}_{annee}_n1_temp")
        os.makedirs(temp_dir, exist_ok=True)
        
        # Télécharger les bandes pour chaque image disponible
        for idx, image_info in enumerate(images_disponibles):
            image_date = image_info['date']
            
            if idx > 0:
                delay = 0.01
                print(f"Attente de {delay}s avant le téléchargement suivant...")
                time.sleep(delay)
            
            # Utiliser une fenêtre de ±1 jour autour de la date de l'image
            date_debut_image = image_date - timedelta(days=1)
            date_fin_image = image_date + timedelta(days=1)
            
            print(f"\n📥 Téléchargement optimisé n-1 pour l'image du {image_date}")
            
            # Télécharger toutes les bandes pour cette image (SANS découpage)
            resultats_bandes = self.sentinel_service.telecharger_toutes_bandes_sentinel(
                bbox_polygon,
                date_debut_image.strftime('%Y-%m-%d'),
                date_fin_image.strftime('%Y-%m-%d'),
                resolution=resolution,
                save_dir=temp_dir,
                parcelle_geometry=None  # Pas de découpage à ce stade
            )
            
            if not resultats_bandes:
                print(f"⚠️ Aucune bande téléchargée pour l'image du {image_date}")
                continue
            
            # Séparer les bandes de réflectance et les bandes CLP/SCL
            bandes_reflectance = [r for r in resultats_bandes if r['bande'] not in ['ALL', 'CLP', 'SCL']]
            bande_clp = next((r for r in resultats_bandes if r['bande'] == 'CLP'), None)
            bande_scl = next((r for r in resultats_bandes if r['bande'] == 'SCL'), None)
            
            # Pour chaque parcelle n-1, découper les images téléchargées
            for parcelle_n1 in parcelles_n1:
                if not parcelle_n1.geometry:
                    continue
                
                # Récupérer l'analyse pour cette parcelle n-1 (créée dans analyser_zone)
                try:
                    analyse = AnalyseCulture.objects.get(
                        parcelle=parcelle_n1,
                        annee=annee
                    )
                except AnalyseCulture.DoesNotExist:
                    continue
                
                # Créer le répertoire de destination pour cette parcelle
                save_dir_parcelle = os.path.join(
                    settings.MEDIA_ROOT, 
                    'bandes_sentinel', 
                    f"{parcelle_n1.code_parcelle}_{annee}"
                )
                os.makedirs(save_dir_parcelle, exist_ok=True)
                
                # IMPORTANT: Calculer les cloud_ratio sur la parcelle découpée
                cloud_ratio_clp_parcelle = None
                cloud_ratio_scl_parcelle = None
                
                # Découper CLP et SCL pour cette parcelle et calculer les cloud_ratio
                # (même logique que dans telecharger_bandes_zone_optimise)
                if bande_clp:
                    try:
                        from PIL import Image
                        import numpy as np
                        
                        clp_path_brut = bande_clp['file_path']
                        clp_img_brute = Image.open(clp_path_brut)
                        clp_array = np.array(clp_img_brute.convert('L'), dtype=np.float32) / 255.0
                        
                        bbox_coords_clp = bande_clp.get('bbox')
                        if bbox_coords_clp:
                            minx, miny, maxx, maxy = bbox_coords_clp
                            height, width = clp_array.shape
                            
                            if SHAPELY_AVAILABLE:
                                from shapely.geometry import shape
                                geojson_geom = json.loads(parcelle_n1.geometry.geojson)
                                geom_shapely = shape(geojson_geom)
                                
                                from PIL import Image, ImageDraw
                                mask_img = Image.new('L', (width, height), 0)
                                draw = ImageDraw.Draw(mask_img)
                                
                                if geom_shapely.geom_type == 'Polygon':
                                    exterior_coords = geom_shapely.exterior.coords
                                    pixel_coords = []
                                    for lon, lat in exterior_coords:
                                        x = int(((lon - minx) / (maxx - minx)) * width)
                                        y = int(((maxy - lat) / (maxy - miny)) * height)
                                        pixel_coords.append((x, y))
                                    
                                    draw.polygon(pixel_coords, fill=255)
                                
                                mask_array = np.array(mask_img, dtype=np.uint8)
                                clp_masked = np.where(mask_array == 255, clp_array, np.nan)
                                clp_valid = clp_masked[~np.isnan(clp_masked)]
                                if clp_valid.size > 0:
                                    cloud_ratio_clp_parcelle = float(np.mean(clp_valid >= 0.4))
                                    print(f"  Cloud ratio CLP (parcelle n-1 {parcelle_n1.code_parcelle}): {cloud_ratio_clp_parcelle:.2%}")
                    except Exception as e:
                        print(f"⚠️ Erreur lors du calcul CLP pour la parcelle n-1 {parcelle_n1.code_parcelle}: {e}")
                
                if bande_scl:
                    try:
                        from PIL import Image
                        import numpy as np
                        
                        scl_path_brut = bande_scl['file_path']
                        scl_img_brute = Image.open(scl_path_brut)
                        scl_array = np.array(scl_img_brute.convert('L'), dtype=np.int32)
                        
                        bbox_coords_scl = bande_scl.get('bbox')
                        if bbox_coords_scl:
                            minx, miny, maxx, maxy = bbox_coords_scl
                            height, width = scl_array.shape
                            
                            if SHAPELY_AVAILABLE:
                                from shapely.geometry import shape
                                geojson_geom = json.loads(parcelle_n1.geometry.geojson)
                                geom_shapely = shape(geojson_geom)
                                
                                from PIL import Image, ImageDraw
                                mask_img = Image.new('L', (width, height), 0)
                                draw = ImageDraw.Draw(mask_img)
                                
                                if geom_shapely.geom_type == 'Polygon':
                                    exterior_coords = geom_shapely.exterior.coords
                                    pixel_coords = []
                                    for lon, lat in exterior_coords:
                                        x = int(((lon - minx) / (maxx - minx)) * width)
                                        y = int(((maxy - lat) / (maxy - miny)) * height)
                                        pixel_coords.append((x, y))
                                    
                                    draw.polygon(pixel_coords, fill=255)
                                
                                mask_array = np.array(mask_img, dtype=np.uint8)
                                scl_masked = np.where(mask_array == 255, scl_array, -1)
                                scl_valid = scl_masked[scl_masked >= 0]
                                if scl_valid.size > 0:
                                    scl_mask_clouds = np.isin(scl_valid, [3, 8, 9, 10, 11])
                                    cloud_ratio_scl_parcelle = float(np.mean(scl_mask_clouds))
                                    print(f"  Cloud ratio SCL (parcelle n-1 {parcelle_n1.code_parcelle}): {cloud_ratio_scl_parcelle:.2%}")
                    except Exception as e:
                        print(f"⚠️ Erreur lors du calcul SCL pour la parcelle n-1 {parcelle_n1.code_parcelle}: {e}")
                
                # Utiliser les cloud_ratio calculés sur la parcelle (ou None si non disponibles)
                cloud_ratio_parcelle = cloud_ratio_clp_parcelle if cloud_ratio_clp_parcelle is not None else cloud_ratio_scl_parcelle
                
                # Découper chaque bande de réflectance selon la géométrie de la parcelle n-1
                for resultat_bande in bandes_reflectance:
                    nom_bande = resultat_bande['bande']
                    file_path_brut = resultat_bande['file_path']
                    
                    # Nom du fichier découpé
                    date_debut_str = date_debut_image.strftime('%Y-%m-%d')
                    date_fin_str = date_fin_image.strftime('%Y-%m-%d')
                    nom_fichier_decoupe = f"bande_{nom_bande}_{date_debut_str}_{date_fin_str}.png"
                    file_path_decoupe = os.path.join(save_dir_parcelle, nom_fichier_decoupe)
                    
                    # Charger l'image brute et la découper
                    try:
                        from PIL import Image
                        import numpy as np
                        
                        # Charger l'image brute
                        img_brute = Image.open(file_path_brut)
                        img_array = np.array(img_brute.convert('L'), dtype=np.uint8)
                        
                        # Découper selon la géométrie de la parcelle n-1
                        bbox_coords = resultat_bande.get('bbox')
                        if bbox_coords:
                            from django.contrib.gis.geos import Polygon as GeoPolygon
                            bbox_polygon = GeoPolygon.from_bbox(bbox_coords)
                            if not parcelle_n1.geometry.intersects(bbox_polygon):
                                print(f"⚠️ La géométrie de la parcelle n-1 {parcelle_n1.code_parcelle} n'intersecte pas avec le bbox de l'image")
                                continue
                            
                            clipped_path = self.sentinel_service._decouper_image_parcelle(
                                img_array,
                                bbox_coords,
                                parcelle_n1.geometry,  # Utiliser la géométrie n-1
                                file_path_decoupe
                            )
                            
                            if clipped_path:
                                # Créer l'enregistrement BandeSentinel avec les cloud_ratio calculés sur la parcelle
                                resultat_decoupe = {
                                    'bande': nom_bande,
                                    'file_path': clipped_path,
                                    'bbox': bbox_coords,
                                    'size': resultat_bande.get('size'),
                                    'resolution': resolution,
                                    'cloud_ratio': cloud_ratio_parcelle,
                                    'cloud_ratio_clp': cloud_ratio_clp_parcelle,
                                    'cloud_ratio_scl': cloud_ratio_scl_parcelle
                                }
                                
                                bande = self._creer_bande_sentinel(
                                    analyse,
                                    parcelle_n1,
                                    resultat_decoupe,
                                    image_date,
                                    image_date,
                                    resolution,
                                    metadata_extra={
                                        'cloud_cover': image_info.get('cloud_cover'),
                                        'tile_id': image_info.get('tile_id'),
                                        'item_id': image_info.get('item_id'),
                                        'cloud_ratio': cloud_ratio_parcelle,
                                        'cloud_ratio_clp': cloud_ratio_clp_parcelle,
                                        'cloud_ratio_scl': cloud_ratio_scl_parcelle,
                                        'telecharge_mode': 'optimise_n1'
                                    },
                                    geometry=parcelle_n1.geometry
                                )
                                
                                if bande:
                                    if parcelle_n1.id not in resultats_par_parcelle:
                                        resultats_par_parcelle[parcelle_n1.id] = 0
                                    resultats_par_parcelle[parcelle_n1.id] += 1
                    except Exception as e:
                        print(f"⚠️ Erreur lors du découpage pour la parcelle n-1 {parcelle_n1.code_parcelle}, bande {nom_bande}: {e}")
                        import traceback
                        traceback.print_exc()
                        continue
        
        # Nettoyer le répertoire temporaire
        try:
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)
            print(f"✅ Répertoire temporaire nettoyé: {temp_dir}")
        except Exception as e:
            print(f"⚠️ Erreur lors du nettoyage du répertoire temporaire: {e}")
        
        print(f"✅ Téléchargement optimisé n-1 terminé: {sum(resultats_par_parcelle.values())} bande(s) créée(s) au total")
        return resultats_par_parcelle
    
    def telecharger_bandes_analyse(self, analyse, periode=None, resolution=10, geometry_override=None):
        """
        Télécharge toutes les bandes spectrales Sentinel Hub pour une analyse
        Récupère toutes les images disponibles pour l'année de l'analyse
        
        OPTIMISATION: Si une zone est disponible, utilise les tuiles complètes de la zone
        au lieu de télécharger directement (toutes les zones sont traitées comme grandes zones)
        
        Args:
            analyse: AnalyseCulture à traiter
            periode: Paramètre ignoré (conservé pour compatibilité)
            resolution: Résolution en mètres (10, 20, ou 60)
            geometry_override: Géométrie à utiliser à la place de celle de la parcelle/zone
        """
        parcelle = analyse.parcelle if hasattr(analyse, 'parcelle') else None
        
        # OPTIMISATION: Si une zone est disponible, utiliser les tuiles complètes
        if analyse and hasattr(analyse, 'zone') and analyse.zone and not geometry_override:
            zone = analyse.zone
            annee = analyse.annee
            
            # Vérifier si des tuiles complètes existent pour cette zone
            tuiles_existantes = TuileZone.objects.filter(
                zone=zone,
                annee=annee,
                resolution=resolution
            ).exists()
            
            if tuiles_existantes or parcelle:
                # Utiliser les tuiles complètes de la zone
                print(f"🚀 Utilisation des tuiles complètes de la zone {zone.id} pour l'analyse {analyse.id}")
                
                # S'assurer que les tuiles complètes sont téléchargées
                if not tuiles_existantes:
                    print(f"📥 Téléchargement des tuiles complètes pour la zone {zone.id}...")
                    self.telecharger_tuiles_completes_zone(
                        zone, annee, resolution=resolution, force=False,
                        decouper_parcelles_auto=True  # Découper automatiquement toutes les parcelles et relier les bandes aux analyses
                    )
                
                # Plus besoin de découper les parcelles maintenant !
                # Le découpage sera fait à la volée dans le dataset ML depuis les TuileZone
                print(f"✅ Tuiles complètes disponibles pour la zone {zone.id}")
                print(f"📦 Le découpage des parcelles sera fait à la volée lors de l'utilisation (pas de fichiers créés)")
                
                # Retourner une liste vide car les bandes ne sont plus stockées individuellement
                # Le dataset ML chargera directement depuis les TuileZone
                return []
        
        # Fallback: Téléchargement classique si pas de zone ou geometry_override
        # IMPORTANT: Utiliser TOUJOURS la géométrie de la zone pour le téléchargement
        # Le découpage se fera ensuite avec la géométrie de la parcelle si elle existe
        # geometry_override peut être utilisé pour forcer une géométrie spécifique (ex: parcelle n-1)
        if geometry_override:
            geometry = geometry_override
        elif analyse and hasattr(analyse, 'zone') and analyse.zone and analyse.zone.geometry:
            # Priorité 1: Géométrie de la zone (toujours utiliser la zone pour le téléchargement)
            geometry = analyse.zone.geometry
        elif parcelle and parcelle.geometry:
            # Fallback: Géométrie de la parcelle si pas de zone
            geometry = parcelle.geometry
        else:
            geometry = None
        
        # Pour le découpage, utiliser toujours la géométrie de la parcelle si elle existe
        # Sinon utiliser la géométrie de téléchargement (zone)
        parcelle_geometry_for_clipping = parcelle.geometry if parcelle and parcelle.geometry else geometry
        
        # Log pour debug
        if analyse and hasattr(analyse, 'zone') and analyse.zone and analyse.zone.geometry:
            print(f"✅ Utilisation de la géométrie de la zone {analyse.zone.id} pour le téléchargement")
            if parcelle and parcelle.geometry:
                print(f"   Découpage se fera avec la géométrie de la parcelle {parcelle.code_parcelle}")
        elif geometry:
            print(f"⚠️ Utilisation de la géométrie de la parcelle (pas de zone) pour le téléchargement")
        
        code_support = parcelle.code_parcelle if parcelle else f"zone_{analyse.zone.id if analyse and hasattr(analyse, 'zone') and analyse.zone else 'sans_parcelle'}"
        if geometry is None:
            print(f"⚠️ Impossible de télécharger les bandes: aucune géométrie disponible pour l'analyse {analyse.id if analyse else 'None'}")
            return []
        annee = analyse.annee
        
        # Période bornée par les campagnes (semis min n-1 -> récolte max n+1)
        date_debut_annee, date_fin_annee = self._get_campagne_window(annee)
        
        # Lister toutes les images disponibles pour cette année (pas de filtre nuage en amont)
        images_disponibles = self.sentinel_service.lister_images_disponibles(
            geometry,
            date_debut_annee.strftime('%Y-%m-%d'),
            date_fin_annee.strftime('%Y-%m-%d'),
            max_cloud_cover=100  # on récupère tout
        )
        # Ordonner du plus récent au plus ancien (on décidera ensuite de la nébulosité)
        images_disponibles.sort(key=lambda img: img.get('date'), reverse=True)
        
        print(f"Images disponibles (sans filtre nuage, ordre décroissant): {len(images_disponibles)}")
        
        bandes_telechargees = []
        import os
        from django.conf import settings
        from concurrent.futures import ThreadPoolExecutor, as_completed
        
        # Fonction helper pour télécharger une image
        def _telecharger_image(image_info_or_periode):
            """Télécharge les bandes pour une image ou période"""
            if isinstance(image_info_or_periode, dict) and 'date' in image_info_or_periode:
                # C'est une image du catalog
                image_info = image_info_or_periode
                image_date = image_info['date']
                date_debut_image = image_date - timedelta(days=1)
                date_fin_image = image_date + timedelta(days=1)
                date_debut_str = date_debut_image.strftime('%Y-%m-%d')
                date_fin_str = date_fin_image.strftime('%Y-%m-%d')
                date_debut_date = date_debut_image
                date_fin_date = date_fin_image
                metadata_extra_base = {
                    'cloud_cover': image_info.get('cloud_cover'),
                    'tile_id': image_info.get('tile_id'),
                    'item_id': image_info.get('item_id')
                }
            else:
                # C'est une période hebdomadaire
                date_debut, date_fin = image_info_or_periode
                date_debut_date = date_debut.date() if isinstance(date_debut, datetime) else date_debut
                date_fin_date = date_fin.date() if isinstance(date_fin, datetime) else date_fin
                date_debut_str = date_debut_date.strftime('%Y-%m-%d')
                date_fin_str = date_fin_date.strftime('%Y-%m-%d')
                image_date = date_debut_date  # Utiliser date_debut comme référence
                metadata_extra_base = {}
            
            try:
                # Télécharger toutes les bandes pour cette image/période
                resultats_bandes = self.sentinel_service.telecharger_toutes_bandes_sentinel(
                    geometry,
                    date_debut_str,
                    date_fin_str,
                    resolution=resolution,
                    save_dir=save_dir,
                    parcelle_geometry=parcelle_geometry_for_clipping
                )
                
                # Créer les enregistrements pour chaque bande
                bandes_crees = []
                for resultat_bande in resultats_bandes:
                    if resultat_bande['bande'] == 'ALL':
                        continue
                    
                    metadata_extra = metadata_extra_base.copy()
                    metadata_extra.update({
                        'cloud_ratio': resultat_bande.get('cloud_ratio'),
                        'cloud_ratio_clp': resultat_bande.get('cloud_ratio_clp'),
                        'cloud_ratio_scl': resultat_bande.get('cloud_ratio_scl')
                    })
                    
                    bande = self._creer_bande_sentinel(
                        analyse, parcelle, resultat_bande, image_date, image_date, resolution,
                        metadata_extra=metadata_extra,
                        geometry=geometry
                    )
                    if bande:
                        bandes_crees.append(bande)
                
                return bandes_crees
            except Exception as e:
                print(f"❌ Erreur lors du téléchargement pour {date_debut_str}: {e}")
                import traceback
                traceback.print_exc()
                return []
        
        # Si aucune image trouvée via le catalog, utiliser une méthode alternative
        # en téléchargeant par période courte (hebdomadaire) pour couvrir toute l'année
        if not images_disponibles:
            print(f"Aucune image trouvée via le catalog, utilisation de la méthode alternative par périodes hebdomadaires")
            # Générer les périodes hebdomadaires et les parcourir du plus récent au plus ancien
            periodes = list(reversed(self._generer_periodes_hebdomadaires(annee)))
            
            save_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel', f"{code_support}_{annee}")
            os.makedirs(save_dir, exist_ok=True)
            
            # OPTIMISATION: Paralléliser les téléchargements (max 5 threads pour éviter rate limits)
            print(f"🚀 Parallélisation du téléchargement de {len(periodes)} périodes (max 5 threads)")
            with ThreadPoolExecutor(max_workers=5) as executor:
                futures = {executor.submit(_telecharger_image, periode): periode for periode in periodes}
                
                for future in as_completed(futures):
                    periode = futures[future]
                    try:
                        bandes_crees = future.result()
                        bandes_telechargees.extend(bandes_crees)
                        print(f"✅ Période {periode[0]} terminée: {len(bandes_crees)} bande(s)")
                    except Exception as e:
                        print(f"❌ Erreur pour la période {periode[0]}: {e}")
        else:
            # Télécharger pour chaque image disponible en parallèle
            print(f"🚀 Parallélisation du téléchargement de {len(images_disponibles)} image(s) (max 5 threads)")
            
            save_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel', f"{code_support}_{annee}")
            os.makedirs(save_dir, exist_ok=True)
            
            # OPTIMISATION: Paralléliser les téléchargements (max 5 threads pour éviter rate limits)
            with ThreadPoolExecutor(max_workers=5) as executor:
                futures = {executor.submit(_telecharger_image, image_info): image_info for image_info in images_disponibles}
                
                for future in as_completed(futures):
                    image_info = futures[future]
                    try:
                        bandes_crees = future.result()
                        bandes_telechargees.extend(bandes_crees)
                        image_date = image_info.get('date', 'N/A')
                        print(f"✅ Image {image_date} terminée: {len(bandes_crees)} bande(s)")
                    except Exception as e:
                        image_date = image_info.get('date', 'N/A')
                        print(f"❌ Erreur pour l'image {image_date}: {e}")
        
        print(f"Total: {len(bandes_telechargees)} bande(s) téléchargée(s) et référencée(s) dans la DB")
        return bandes_telechargees
    
    def _creer_bande_sentinel(self, analyse, parcelle, resultat_bande, date_debut, date_fin, resolution, metadata_extra=None, geometry=None):
        """
        Crée ou met à jour un enregistrement BandeSentinel dans la DB
        OPTIMISÉ: Support uniquement TIFF multi-bandes avec bande_index (pas de fallback PNG)
        
        Args:
            analyse: AnalyseCulture
            parcelle: TelepacParcelle
            resultat_bande: Dictionnaire avec les métadonnées de la bande téléchargée
            date_debut: Date de début
            date_fin: Date de fin
            resolution: Résolution
            metadata_extra: Métadonnées supplémentaires à ajouter
        
        Returns:
            BandeSentinel ou None en cas d'erreur
        """
        try:
            nom_bande = resultat_bande['bande']
            
            # Convertir datetime en date si nécessaire
            date_debut_date = date_debut.date() if isinstance(date_debut, datetime) else date_debut
            date_fin_date = date_fin.date() if isinstance(date_fin, datetime) else date_fin
            
            # OPTIMISATION: Gestion thread-safe des conflits pour la parallélisation
            # Utiliser une transaction avec gestion d'exception pour éviter les erreurs de duplication
            from django.db import transaction, IntegrityError
            
            try:
                # Essayer de récupérer la bande existante
                bande = BandeSentinel.objects.get(
                    analyse=analyse,
                    date_debut=date_debut_date,
                    date_fin=date_fin_date,
                    nom_bande=nom_bande,
                    resolution=resolution
                )
                # Vérifier si déjà téléchargée (TIFF)
                if bande.fichier_tiff:
                    # Bande déjà téléchargée
                    return bande
                created = False
            except BandeSentinel.DoesNotExist:
                # Créer la bande dans une transaction pour éviter les conflits de race condition
                try:
                    with transaction.atomic():
                        bande = BandeSentinel.objects.create(
                            analyse=analyse,
                            date_debut=date_debut_date,
                            date_fin=date_fin_date,
                            nom_bande=nom_bande,
                            resolution=resolution
                        )
                        created = True
                except IntegrityError:
                    # Un autre worker a créé la bande entre temps, la récupérer
                    try:
                        bande = BandeSentinel.objects.get(
                            analyse=analyse,
                            date_debut=date_debut_date,
                            date_fin=date_fin_date,
                            nom_bande=nom_bande,
                            resolution=resolution
                        )
                        created = False
                        # Vérifier si déjà téléchargée
                        if bande.fichier_tiff:
                            return bande
                    except BandeSentinel.DoesNotExist:
                        # Erreur inattendue
                        print(f"⚠️ Erreur: Impossible de créer ou récupérer la bande {nom_bande}")
                        return None
            
            import os
            from django.core.files import File
            
            # Utilisation obligatoire du TIFF multi-bandes
            tiff_file_path = resultat_bande.get('tiff_file_path') or resultat_bande.get('file_path')
            bande_index = resultat_bande.get('bande_index')
            if not tiff_file_path or bande_index is None:
                print(f"⚠️ TIFF requis manquant pour la bande {nom_bande} (tiff_file_path={tiff_file_path}, bande_index={bande_index})")
                return None
            
            if not (tiff_file_path.endswith('.tif') or tiff_file_path.endswith('.tiff')):
                print(f"⚠️ Fichier non-TIFF fourni pour la bande {nom_bande}: {tiff_file_path}")
                return None
            
            if not os.path.exists(tiff_file_path):
                print(f"⚠️ Fichier TIFF introuvable: {tiff_file_path}")
                return None
            
            print(f"📦 Création bande {nom_bande} depuis TIFF (index {bande_index})")
            nom_fichier_tiff = os.path.basename(tiff_file_path)
            with open(tiff_file_path, 'rb') as f:
                bande.fichier_tiff.save(nom_fichier_tiff, File(f), save=False)
            # Forcer la référence TIFF uniquement
            bande.bande_index = bande_index
            bande.fichier = None
            
            # Sauvegarder les métadonnées
            bbox_data = resultat_bande.get('bbox')
            if bbox_data and isinstance(bbox_data, (list, tuple)) and len(bbox_data) == 4:
                # Valider le bbox
                minx, miny, maxx, maxy = bbox_data
                if not all(isinstance(x, (int, float)) and isfinite(x) for x in bbox_data):
                    print(f"Bbox contient des valeurs invalides: {bbox_data}")
                    bbox_data = None
                elif minx >= maxx or miny >= maxy:
                    print(f"Bbox invalide (min >= max): {bbox_data}")
                    bbox_data = None
            
            # Si le bbox n'a pas pu être extrait, essayer de le calculer depuis la géométrie fournie ou de la parcelle
            geom_source = geometry or (parcelle.geometry if parcelle else None) or (analyse.zone.geometry if analyse and analyse.zone else None)
            if not bbox_data and geom_source:
                try:
                    extent = geom_source.extent  # [minx, miny, maxx, maxy]
                    if extent and len(extent) == 4:
                        bbox_data = list(extent)
                    print(f"Bbox calculé depuis la géométrie disponible: {bbox_data}")
                except Exception as e:
                    print(f"Erreur lors du calcul du bbox depuis la géométrie: {e}")
            
            # Construire les métadonnées
            metadata = {
                'bbox': bbox_data,
                'size': list(resultat_bande['size']) if isinstance(resultat_bande['size'], tuple) else resultat_bande['size'],
                'resolution': resultat_bande['resolution'],
                'resolution_native': resultat_bande.get('resolution_native'),
                'nom_bande_complet': resultat_bande.get('nom')
            }
            
            # Ajouter les métadonnées TIFF si disponibles
            if is_tiff:
                metadata['tiff_file_path'] = tiff_file_path
                metadata['bandes_in_tiff'] = resultat_bande.get('bandes', [])
                metadata['bande_index_map'] = resultat_bande.get('bande_index_map', {})
            
            # Ajouter les métadonnées supplémentaires si disponibles
            if metadata_extra:
                metadata.update(metadata_extra)
            
            bande.metadata = metadata
            bande.save()
            
            return bande
            
        except Exception as e:
            print(f"Erreur lors de la création de l'enregistrement BandeSentinel: {e}")
            import traceback
            traceback.print_exc()
            return None

    def _generer_periodes_mensuelles(self, annee):
        """Génère les périodes mensuelles pour une année"""
        periodes = []
        for mois in range(1, 13):
            date_debut = date(annee, mois, 1)
            if mois == 12:
                date_fin = date(annee, 12, 31)
            else:
                date_fin = (datetime(annee, mois + 1, 1) - timedelta(days=1)).date()
            periodes.append((date_debut, date_fin))
        return periodes

    def _generer_periodes_hebdomadaires(self, annee):
        """Génère les périodes hebdomadaires pour une année"""
        periodes = []
        date_debut = date(annee, 1, 1)
        date_fin = date(annee, 12, 31)
        
        current = datetime.combine(date_debut, datetime.min.time())
        date_fin_dt = datetime.combine(date_fin, datetime.min.time())
        
        while current <= date_fin_dt:
            semaine_fin_dt = min(current + timedelta(days=6), date_fin_dt)
            semaine_fin = semaine_fin_dt.date()
            periodes.append((current.date(), semaine_fin))
            current = semaine_fin_dt + timedelta(days=1)
        
        return periodes

    def _generer_periodes_trimestrielles(self, annee):
        """Génère les périodes trimestrielles pour une année"""
        periodes = []
        for trimestre in range(1, 5):
            mois_debut = (trimestre - 1) * 3 + 1
            mois_fin = trimestre * 3
            date_debut = date(annee, mois_debut, 1)
            if mois_fin == 12:
                date_fin = date(annee, 12, 31)
            else:
                date_fin = (datetime(annee, mois_fin + 1, 1) - timedelta(days=1)).date()
            periodes.append((date_debut, date_fin))
        return periodes

    def _calculer_ndvi(self, sentinel_data):
        """Calcule l'indice NDVI moyen à partir des données Sentinel"""
        if sentinel_data is None or len(sentinel_data.shape) < 2 or sentinel_data.shape[0] < 4:
            return None
        
        red = sentinel_data[2]  # B04
        nir = sentinel_data[3]  # B08
        ndvi = np.where((nir + red) != 0, (nir - red) / (nir + red), 0)
        return np.mean(ndvi)
    
    def _get_ml_predictor(self):
        """Charge le service de prédiction ML (lazy loading)"""
        if self._ml_predictor is None:
            try:
                from ml.prediction import CulturePredictionService
                model_path = os.path.join(settings.BASE_DIR, "models", "checkpoints", "final_model")
                if os.path.exists(model_path):
                    self._ml_predictor = CulturePredictionService(model_path=model_path)
                    print(f"✅ Service de prédiction ML chargé depuis {model_path}")
                else:
                    print(f"⚠️ Modèle ML introuvable: {model_path}")
                    return None
            except Exception as e:
                print(f"⚠️ Erreur lors du chargement du service ML: {e}")
                import traceback
                traceback.print_exc()
                return None
        return self._ml_predictor
    
    def predire_culture_ml(self, analyse, force=False):
        """
        Prédit la culture d'une analyse en utilisant le modèle ML
        Toujours effectue la prédiction ML, même si la parcelle a un RPG.
        
        Args:
            analyse: AnalyseCulture à prédire (doit avoir des bandes Sentinel)
            force: Si True, force la prédiction même si déjà faite
        
        Returns:
            AnalyseCulture mise à jour avec la prédiction
        """
        # Vérifier si déjà prédit (sauf si force)
        if not force and analyse.libelle_culture and analyse.libelle_culture != 'Parcelle probable':
            return analyse
        
        # Vérifier qu'il y a des bandes
        if analyse.bandes.count() < 3:
            print(f"⚠️ Analyse {analyse.id} n'a pas assez de bandes pour la prédiction ML")
            return analyse
        
        # Charger le service ML
        predictor = self._get_ml_predictor()
        if predictor is None:
            print(f"⚠️ Service ML non disponible pour l'analyse {analyse.id}")
            return analyse
        
        try:
            # Sauvegarder le label RPG original pour comparaison
            label_rpg_original = None
            if analyse.parcelle:
                label_rpg_original = analyse.parcelle.libelle_culture
            label_analyse_original = analyse.libelle_culture
            
            print(f"🔍 Prédiction ML pour analyse {analyse.id}:")
            print(f"   Label RPG original: {label_rpg_original}")
            print(f"   Label analyse original: {label_analyse_original}")
            print(f"   Nombre de bandes: {analyse.bandes.count()}")
            
            # Faire la prédiction
            import sys
            sys.stdout.flush()  # Forcer l'écriture des logs
            print("=" * 80, flush=True)
            print(f"🔍 PRÉDICTION ML - Analyse {analyse.id}", flush=True)
            print("=" * 80, flush=True)
            
            prediction = predictor.predict_from_analyse(analyse)
            
            print(f"✅ Prédiction ML brute: {prediction['culture']} (confiance: {prediction['confiance']:.4f})", flush=True)
            print(f"📋 Clés dans prediction: {list(prediction.keys())}", flush=True)
            if 'probabilites' in prediction and prediction['probabilites']:
                top3 = sorted(prediction['probabilites'].items(), key=lambda x: x[1], reverse=True)[:3]
                print(f"📊 Top 3 probabilités: {top3}", flush=True)
                print(f"📊 Nombre total de probabilités: {len(prediction['probabilites'])}", flush=True)
            else:
                print(f"⚠️ PROBLÈME: Aucune probabilité dans prediction !", flush=True)
                print(f"⚠️ prediction['probabilites'] = {prediction.get('probabilites', 'KEY NOT FOUND')}", flush=True)
            
            # Vérifier si c'est une prédiction (probable) pour ajouter le préfixe
            donnees = analyse.donnees_sentinel or {}
            is_prediction = donnees.get('probable', False) or donnees.get('prediction_ml_requise', False)
            
            # TOUJOURS utiliser la prédiction ML, même si une parcelle RPG existe
            # (on veut comparer les deux)
            culture_predite = prediction['culture']
            
            # Si on a un label RPG et que la prédiction est différente, marquer clairement
            if label_rpg_original and label_rpg_original != culture_predite:
                # Prédiction différente du RPG - c'est intéressant !
                analyse.libelle_culture = f"[ML] {culture_predite}"
                print(f"   ⚠️ PRÉDICTION ML DIFFÉRENTE DU RPG: ML={culture_predite} vs RPG={label_rpg_original}")
            elif label_rpg_original and label_rpg_original == culture_predite:
                # Prédiction identique au RPG
                analyse.libelle_culture = f"[ML=RPG] {culture_predite}"
                print(f"   ℹ️ Prédiction ML identique au RPG: {culture_predite}")
            else:
                # Pas de RPG, utiliser directement la prédiction
                analyse.libelle_culture = culture_predite
            
            conf = prediction.get('confiance') or 0.0
            analyse.code_culture = prediction.get('code_culture', prediction['culture'])
            analyse.confiance = conf
            
            # Ajouter les probabilités dans donnees_sentinel
            probabilites_dict = prediction.get('probabilites', {})
            print(f"💾 Probabilités à sauvegarder: {probabilites_dict}", flush=True)
            print(f"💾 Type: {type(probabilites_dict)}, Taille: {len(probabilites_dict) if probabilites_dict else 0}", flush=True)
            
            donnees['prediction_ml'] = True
            donnees['prediction_ml_result'] = {
                'culture': culture_predite,
                'confiance': conf,
                'label_rpg': label_rpg_original,
                'probabilites': probabilites_dict
            }
            donnees['probabilites'] = probabilites_dict
            # Nettoyer une éventuelle erreur précédente
            if 'prediction_ml_error' in donnees:
                donnees.pop('prediction_ml_error', None)
            analyse.donnees_sentinel = donnees
            
            analyse.save()
            
            # Vérifier que les probabilités sont bien sauvegardées
            analyse.refresh_from_db()
            probabilites_sauvegardees = analyse.donnees_sentinel.get('probabilites', {})
            print(f"✅ Probabilités après sauvegarde: {probabilites_sauvegardees}", flush=True)
            print(f"✅ Taille après sauvegarde: {len(probabilites_sauvegardees) if probabilites_sauvegardees else 0}", flush=True)
            
            print(f"✅ Prédiction ML sauvegardée pour analyse {analyse.id}: {analyse.libelle_culture} (confiance: {conf:.4f})", flush=True)
            print("=" * 80, flush=True)
            
        except Exception as e:
            # Tracer l'erreur et la sauvegarder dans l'analyse pour les stats
            donnees = analyse.donnees_sentinel or {}
            donnees['prediction_ml_error'] = str(e)
            analyse.donnees_sentinel = donnees
            analyse.save(update_fields=['donnees_sentinel'])
            print(f"⚠️ Erreur lors de la prédiction ML pour analyse {analyse.id}: {e}", flush=True)
            import traceback
            traceback.print_exc()
        
        return analyse
    
    def telecharger_tuiles_completes_zone(self, zone, annee, resolution=10, force=False, parcelles_trouvees=None, zone_etendue=None, date_debut=None, date_fin=None, decouper_parcelles_auto=False):
        """
        OPTIMISATION MAJEURE: Télécharge et stocke les tuiles complètes pour une zone,
        une date et une bande. Les parcelles seront découpées à la demande depuis ces tuiles.
        
        Cette méthode réduit drastiquement:
        - Le nombre de requêtes Sentinel Hub (une par date/bande au lieu d'une par parcelle/date/bande)
        - Le stockage (pas de duplication de données entre parcelles)
        - Le temps de traitement (pas de découpage immédiat)
        
        Args:
            zone: ZoneAnalyse
            annee: Année d'analyse
            resolution: Résolution en mètres (10, 20, ou 60)
            force: Si True, force le retéléchargement même si la tuile existe déjà
            parcelles_trouvees: Liste optionnelle de dicts de parcelles déjà trouvées (évite une requête DB)
            zone_etendue: Géométrie optionnelle de la zone étendue (union de toutes les parcelles)
            date_debut: Date de début optionnelle (basée sur les Campagnes). Si None, utilise toute l'année
            date_fin: Date de fin optionnelle (basée sur les Campagnes). Si None, utilise toute l'année
            decouper_parcelles_auto: Si True, découpe automatiquement toutes les parcelles après le téléchargement
                                     des tuiles et relie les bandes aux analyses pour permettre les analyses ML
        
        Returns:
            Dict avec le nombre de tuiles téléchargées par date et optionnellement les résultats du découpage
        """
        print(f"🚀 [telecharger_tuiles_completes_zone] Début pour zone {zone.id}, année {annee}, résolution {resolution}m")
        from django.contrib.gis.geos import Polygon
        
        # Si dates non fournies, utiliser la fenêtre campagnes
        if date_debut is None or date_fin is None:
            date_debut, date_fin = self._get_campagne_window(annee)

        # Utiliser la zone étendue si fournie, sinon utiliser la zone de base
        zone_geometry = zone_etendue if zone_etendue else zone.geometry
        
        # Récupérer toutes les parcelles de cette zone pour cette année
        # Si parcelles_trouvees est fourni, essayer d'abord de les utiliser
        parcelles = None
        if parcelles_trouvees:
            # Essayer de récupérer les parcelles depuis la base avec les codes trouvés
            codes_parcelles = []
            for p_data in parcelles_trouvees:
                code_parcelle = p_data.get('code_parcelle')
                annee_parcelle = p_data.get('annee', annee)
                if p_data.get('source') == 'api_ign':
                    code_parcelle_unique = f"RPG_{zone.id}_{code_parcelle}_{annee_parcelle}"
                else:
                    code_parcelle_unique = code_parcelle
                codes_parcelles.append((code_parcelle_unique, annee_parcelle))
            
            # Récupérer les parcelles par leurs codes
            from django.db.models import Q
            q_objects = Q()
            for code_unique, annee_p in codes_parcelles:
                q_objects |= Q(code_parcelle=code_unique, annee=annee_p)
            
            if q_objects:
                parcelles = TelepacParcelle.objects.filter(q_objects)
                print(f"📦 Récupération des parcelles depuis les codes trouvés: {parcelles.count()} parcelle(s)")
        
        # Si pas de parcelles trouvées via les codes, chercher par intersection géographique
        if not parcelles or not parcelles.exists():
            parcelles = TelepacParcelle.objects.filter(
                annee=annee,
                geometry__intersects=zone_geometry  # Utiliser la zone étendue si fournie
            )
            print(f"📦 Recherche des parcelles par intersection géographique: {parcelles.count()} parcelle(s)")
        
        # Extraire la bbox de la zone (étendue si fournie, sinon zone de base)
        bbox_zone = zone_geometry.extent
        
        # Si des parcelles sont trouvées, utiliser leur union avec la zone
        if parcelles.exists():
            print(f"📦 Mode tuiles complètes: {parcelles.count()} parcelle(s) dans la zone {zone.id}")
            
            # Calculer une bbox englobante pour toutes les parcelles
            geometries_parcelles = [p.geometry for p in parcelles if p.geometry]
            if geometries_parcelles:
                # Créer une union de toutes les géométries
                geometry_union = geometries_parcelles[0]
                for geom in geometries_parcelles[1:]:
                    try:
                        geometry_union = geometry_union.union(geom)
                    except Exception as e:
                        print(f"⚠️ Erreur lors de l'union des géométries: {e}")
                        continue
                
                # Extraire la bbox de l'union des parcelles
                bbox_union_parcelles = geometry_union.extent
                
                # Utiliser l'union de la zone étendue et des parcelles
                try:
                    geometry_union_with_zone = zone_geometry.union(geometry_union)
                    bbox_union = geometry_union_with_zone.extent
                except Exception as e:
                    print(f"⚠️ Erreur lors de l'union zone/parcelles, utilisation de l'union des parcelles: {e}")
                    bbox_union = bbox_union_parcelles
            else:
                print(f"⚠️ Aucune géométrie valide pour les parcelles, utilisation de la zone étendue uniquement")
                bbox_union = bbox_zone
        else:
            # Aucune parcelle trouvée : utiliser la zone étendue si fournie, sinon la zone de base
            print(f"⚠️ Aucune parcelle trouvée pour la zone {zone.id} et l'année {annee}, utilisation de la zone étendue")
            bbox_union = bbox_zone
        
        # Ajouter un buffer autour de la bbox
        minx, miny, maxx, maxy = bbox_union
        width = maxx - minx
        height = maxy - miny
        
        buffer_lon = max(width * 0.05, 0.0045)
        buffer_lat = max(height * 0.05, 0.0045)
        
        bbox_union_buffered = (
            minx - buffer_lon,
            miny - buffer_lat,
            maxx + buffer_lon,
            maxy + buffer_lat
        )
        
        bbox_polygon = Polygon.from_bbox(bbox_union_buffered)
        
        print(f"✅ Bbox englobante calculée: {bbox_union_buffered}")
        
        # Définir la période pour l'année
        # Si des dates de Campagne sont fournies, les utiliser
        # Sinon, utiliser toute l'année
        if date_debut and date_fin:
            date_debut_periode = date_debut
            date_fin_periode = min(date_fin, date.today())  # Ne pas dépasser aujourd'hui
            print(f"📅 Utilisation des dates Campagne: {date_debut_periode} - {date_fin_periode}")
        else:
            # Fallback: utiliser toute l'année
            date_debut_periode = date(annee, 1, 1)
            date_fin_theorique = date(annee, 12, 31)
            date_fin_periode = min(date_fin_theorique, date.today())
            print(f"📅 Utilisation de toute l'année (pas de Campagne ou dates non calculées): {date_debut_periode} - {date_fin_periode}")
        
        print(f"🔍 Recherche d'images Sentinel-2 pour la période {date_debut_periode} - {date_fin_periode}")
        
        # Lister les images disponibles
        images_disponibles = self.sentinel_service.lister_images_disponibles(
            bbox_polygon,
            date_debut_periode.strftime('%Y-%m-%d'),
            date_fin_periode.strftime('%Y-%m-%d'),
            max_cloud_cover=100
        )
        images_disponibles.sort(key=lambda img: img.get('date'), reverse=True)
        
        print(f"📥 {len(images_disponibles)} image(s) disponible(s) pour la zone {zone.id}")
        
        if not images_disponibles:
            print(f"⚠️ Aucune image disponible pour la zone {zone.id}, année {annee}")
            print(f"   Bbox utilisée: {bbox_union_buffered}")
            return {}
        
        resultats_par_date = {}
        import os
        from django.conf import settings
        from django.core.files import File
        
        # Créer un répertoire pour les tuiles complètes de cette zone
        tuiles_dir = os.path.join(settings.MEDIA_ROOT, 'tuiles_zone', f"zone_{zone.id}_{annee}")
        os.makedirs(tuiles_dir, exist_ok=True)
        
        # OPTIMISATION: Vérifier toutes les tuiles existantes en une seule requête avant le téléchargement
        # Préparer les dates pour chaque image
        images_dates_processed = []
        for image_info in images_disponibles:
            image_date_raw = image_info['date']
            
            # Convertir en date si c'est un datetime
            if isinstance(image_date_raw, datetime):
                image_date = image_date_raw.date()
            elif isinstance(image_date_raw, date):
                image_date = image_date_raw
            else:
                # Essayer de parser si c'est une string
                try:
                    if isinstance(image_date_raw, str):
                        image_date = datetime.strptime(image_date_raw, '%Y-%m-%d').date()
                    else:
                        continue
                except Exception:
                    continue
            
            # Utiliser une fenêtre de ±1 jour autour de la date de l'image
            date_debut_image = image_date - timedelta(days=1)
            date_fin_image = image_date + timedelta(days=1)
            
            images_dates_processed.append({
                'image_info': image_info,
                'image_date': image_date,
                'date_debut_image': date_debut_image,
                'date_fin_image': date_fin_image
            })
        
        # Faire une seule requête pour toutes les tuiles existantes
        if images_dates_processed and not force:
            date_debuts = [img['date_debut_image'] for img in images_dates_processed]
            date_fins = [img['date_fin_image'] for img in images_dates_processed]
            
            # Récupérer toutes les tuiles existantes pour ces dates
            tuiles_existantes_all = TuileZone.objects.filter(
                zone=zone,
                annee=annee,
                resolution=resolution
            ).filter(
                # Filtrer par dates (date_debut et date_fin doivent correspondre à une des combinaisons)
                date_debut__in=date_debuts,
                date_fin__in=date_fins
            ).select_related('zone')
            
            # Créer un dictionnaire pour accès rapide: (date_debut, date_fin) -> set(noms_bandes)
            tuiles_existantes_dict = {}
            for tuile in tuiles_existantes_all:
                key = (tuile.date_debut, tuile.date_fin)
                if key not in tuiles_existantes_dict:
                    tuiles_existantes_dict[key] = set()
                tuiles_existantes_dict[key].add(tuile.nom_bande)
        else:
            tuiles_existantes_dict = {}
        
        # OPTIMISATION: Paralléliser le téléchargement des tuiles avec ThreadPoolExecutor
        print(f"🔄 Début du téléchargement parallèle de {len(images_dates_processed)} image(s) disponible(s)")
        
        # Filtrer les images à télécharger (celles qui ne sont pas déjà en cache)
        images_a_telecharger = []
        for img_data in images_dates_processed:
            date_debut_image = img_data['date_debut_image']
            date_fin_image = img_data['date_fin_image']
            key = (date_debut_image, date_fin_image)
            tuiles_existantes_bandes = tuiles_existantes_dict.get(key, set())
            
            # Si des tuiles existent déjà et qu'on ne force pas, on passe
            if tuiles_existantes_bandes and not force:
                image_date = img_data['image_date']
                count_existing = len(tuiles_existantes_bandes)
                print(f"✅ Tuiles déjà téléchargées pour {image_date} ({count_existing} bande(s)), on passe")
                resultats_par_date[str(image_date)] = count_existing
            else:
                images_a_telecharger.append(img_data)
        
        if not images_a_telecharger:
            print(f"✅ Toutes les tuiles sont déjà téléchargées")
            return resultats_par_date
        
        # Fonction interne pour télécharger une seule image
        def _telecharger_image(img_data):
            """Télécharge les tuiles pour une seule image"""
            image_info = img_data['image_info']
            image_date = img_data['image_date']
            date_debut_image = img_data['date_debut_image']
            date_fin_image = img_data['date_fin_image']
            
            print(f"\n{'='*80}")
            print(f"📥 Image: {image_date}")
            print(f"   Cloud cover: {image_info.get('cloud_cover', 'N/A')}%")
            print(f"   Tile ID: {image_info.get('tile_id', 'N/A')}")
            print(f"📅 Période de téléchargement: {date_debut_image} - {date_fin_image}")
            
            try:
                print(f"🚀 Début du téléchargement des bandes pour {image_date}")
                
                # Télécharger toutes les bandes pour cette image (SANS découpage)
                resultats_bandes = self.sentinel_service.telecharger_toutes_bandes_sentinel(
                    bbox_polygon,
                    date_debut_image.strftime('%Y-%m-%d'),
                    date_fin_image.strftime('%Y-%m-%d'),
                    resolution=resolution,
                    save_dir=tuiles_dir,
                    parcelle_geometry=None  # Pas de découpage à ce stade
                )
                
                print(f"📊 Résultat du téléchargement pour {image_date}: {len(resultats_bandes) if resultats_bandes else 0} bande(s) téléchargée(s)")
                
                if not resultats_bandes:
                    print(f"⚠️ Aucune bande téléchargée pour l'image du {image_date}")
                    return str(image_date), 0
                
                if resultats_bandes:
                    print(f"   Bandes téléchargées pour {image_date}: {[r.get('bande') for r in resultats_bandes]}")
                
                # OPTIMISATION: Vérifier toutes les tuiles existantes en une seule requête
                noms_bandes = [r.get('bande') for r in resultats_bandes if r.get('bande')]
                tuiles_existantes_local = {}
                if noms_bandes:
                    tuiles_existantes_qs = TuileZone.objects.filter(
                        zone=zone,
                        annee=annee,
                        date_debut=date_debut_image,
                        date_fin=date_fin_image,
                        nom_bande__in=noms_bandes,
                        resolution=resolution
                    ).select_related('zone')
                    
                    # Créer un dictionnaire pour accès rapide: (nom_bande) -> tuile
                    for tuile in tuiles_existantes_qs:
                        tuiles_existantes_local[tuile.nom_bande] = tuile
                
                # Préparer les données pour bulk operations
                tuiles_a_creer = []
                tuiles_a_mettre_a_jour = []
                tuiles_crees = 0
                
                # Traiter chaque bande téléchargée
                for resultat_bande in resultats_bandes:
                    nom_bande = resultat_bande.get('bande')
                    if not nom_bande:
                        continue
                    
                    # Vérifier si la tuile existe déjà
                    tuile_existante = tuiles_existantes_local.get(nom_bande)
                    
                    if tuile_existante and tuile_existante.fichier and not force:
                        # Tuile déjà téléchargée
                        continue
                    
                    # Sauvegarder le fichier dans le modèle (TIF conservé, pas de move)
                    file_path = resultat_bande.get('tiff_file_path') or resultat_bande.get('file_path')
                    print(f"   📁 Bande {nom_bande}: file_path={file_path}, existe={os.path.exists(file_path) if file_path else False}")
                    
                    if not file_path or not os.path.exists(file_path):
                        print(f"      ⚠️ Fichier introuvable ou chemin invalide pour la bande {nom_bande}")
                        continue
                    
                    # Générer un nom unique mais conserver l'extension .tif pour clarté
                    date_str = image_date.strftime('%Y%m%d') if hasattr(image_date, 'strftime') else str(image_date).replace('-', '')
                    nom_fichier_unique = f"zone_{zone.id}_{annee}_{date_str}_{nom_bande}_{resolution}m.tif"
                    chemin_final = os.path.join(tuiles_dir, nom_fichier_unique)
                    
                    # Copier (pas déplacer) pour laisser le TIF source disponible pour les autres bandes
                    if file_path != chemin_final:
                        import shutil
                        try:
                            shutil.copy2(file_path, chemin_final)
                            print(f"      ✅ Fichier copié vers {chemin_final}")
                        except Exception as e:
                            print(f"      ❌ Erreur lors de la copie: {e}")
                            continue
                    else:
                        print(f"      ♻️ Réutilisation du fichier existant {chemin_final}")
                    
                    # Préparer les métadonnées
                    bbox_data = resultat_bande.get('bbox')
                    metadata = {
                        'bbox': bbox_data,
                        'dimensions': resultat_bande.get('size'),
                        'resolution': resolution,
                        'image_date': str(image_date),
                        'bande_index': resultat_bande.get('bande_index'),
                        'bandes_in_tiff': resultat_bande.get('bandes'),
                    }
                    
                    if tuile_existante:
                        # Mettre à jour la tuile existante
                        tuile_existante.metadata = metadata
                        tuiles_a_mettre_a_jour.append({
                            'tuile': tuile_existante,
                            'chemin_final': chemin_final,
                            'nom_fichier_unique': nom_fichier_unique,
                            'metadata': metadata
                        })
                    else:
                        # Créer une nouvelle tuile
                        nouvelle_tuile = TuileZone(
                            zone=zone,
                            annee=annee,
                            date_debut=date_debut_image,
                            date_fin=date_fin_image,
                            nom_bande=nom_bande,
                            resolution=resolution,
                            metadata=metadata
                        )
                        tuiles_a_creer.append({
                            'tuile': nouvelle_tuile,
                            'chemin_final': chemin_final,
                            'nom_fichier_unique': nom_fichier_unique,
                            'metadata': metadata
                        })
                
                # OPTIMISATION: Bulk create pour les nouvelles tuiles
                if tuiles_a_creer:
                    from django.db import transaction
                    with transaction.atomic():
                        # Créer les objets en bulk (sans les fichiers)
                        tuiles_objets = [item['tuile'] for item in tuiles_a_creer]
                        TuileZone.objects.bulk_create(tuiles_objets, ignore_conflicts=True)
                        
                        # Sauvegarder les fichiers individuellement (nécessaire pour FileField)
                        for item in tuiles_a_creer:
                            tuile = item['tuile']
                            # Recharger depuis la DB pour obtenir l'ID
                            try:
                                tuile = TuileZone.objects.get(
                                    zone=zone,
                                    annee=annee,
                                    date_debut=date_debut_image,
                                    date_fin=date_fin_image,
                                    nom_bande=tuile.nom_bande,
                                    resolution=resolution
                                )
                                with open(item['chemin_final'], 'rb') as f:
                                    tuile.fichier.save(item['nom_fichier_unique'], File(f), save=False)
                                tuile.metadata = item['metadata']
                                tuile.save()
                                tuiles_crees += 1
                                print(f"      ✅ Fichier sauvegardé dans le modèle TuileZone pour {tuile.nom_bande}")
                            except TuileZone.DoesNotExist:
                                print(f"      ⚠️ Tuile non trouvée après bulk_create pour {item['tuile'].nom_bande}")
                            except Exception as e:
                                print(f"      ❌ Erreur lors de la sauvegarde du fichier pour {item['tuile'].nom_bande}: {e}")
                                import traceback
                                traceback.print_exc()
                
                # OPTIMISATION: Bulk update pour les tuiles existantes
                if tuiles_a_mettre_a_jour:
                    from django.db import transaction
                    with transaction.atomic():
                        for item in tuiles_a_mettre_a_jour:
                            tuile = item['tuile']
                            try:
                                with open(item['chemin_final'], 'rb') as f:
                                    tuile.fichier.save(item['nom_fichier_unique'], File(f), save=False)
                                tuile.metadata = item['metadata']
                                tuile.save()
                                tuiles_crees += 1
                                print(f"      ✅ Fichier mis à jour dans le modèle TuileZone pour {tuile.nom_bande}")
                            except Exception as e:
                                print(f"      ❌ Erreur lors de la mise à jour du fichier pour {tuile.nom_bande}: {e}")
                                import traceback
                                traceback.print_exc()
                        
                        # Bulk update des métadonnées (si plusieurs tuiles à mettre à jour)
                        if len(tuiles_a_mettre_a_jour) > 1:
                            tuiles_objets = [item['tuile'] for item in tuiles_a_mettre_a_jour]
                            TuileZone.objects.bulk_update(tuiles_objets, ['metadata'], batch_size=50)
                
                print(f"✅ {tuiles_crees} tuile(s) complète(s) sauvegardée(s) pour {image_date}")
                return str(image_date), tuiles_crees
                
            except Exception as e:
                print(f"❌ ERREUR lors du téléchargement des bandes pour {image_date}: {e}")
                import traceback
                traceback.print_exc()
                return str(image_date), 0
        
        # OPTIMISATION: Paralléliser avec ThreadPoolExecutor (3-5 workers pour éviter rate limits)
        from concurrent.futures import ThreadPoolExecutor, as_completed
        max_workers = min(5, len(images_a_telecharger))  # Max 5 workers pour éviter rate limits Sentinel Hub
        
        print(f"🚀 Parallélisation du téléchargement avec {max_workers} worker(s)")
        
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            # Soumettre toutes les tâches
            futures = {executor.submit(_telecharger_image, img_data): img_data for img_data in images_a_telecharger}
            
            # Traiter les résultats au fur et à mesure
            for future in as_completed(futures):
                img_data = futures[future]
                try:
                    image_date_str, tuiles_crees = future.result()
                    resultats_par_date[image_date_str] = tuiles_crees
                except Exception as e:
                    image_date = img_data['image_date']
                    print(f"❌ Erreur lors du traitement de l'image {image_date}: {e}")
                    resultats_par_date[str(image_date)] = 0
        
        # Si demandé, découper automatiquement toutes les parcelles depuis les tuiles
        if decouper_parcelles_auto:
            print(f"\n{'='*80}")
            print(f"🔪 Découpage automatique des parcelles depuis les tuiles complètes...")
            print(f"{'='*80}\n")
            resultats_decoupage = self.decouper_toutes_parcelles_zone_depuis_tuiles(
                zone=zone,
                annee=annee,
                resolution=resolution,
                force=force
            )
            resultats_par_date['decoupage_parcelles'] = resultats_decoupage
        
        return resultats_par_date
    
    def decouper_parcelle_depuis_tuiles(self, parcelle, zone, annee, resolution=10, force=False):
        """
        Découpe une parcelle depuis les tuiles complètes stockées pour la zone.
        Crée les BandeSentinel nécessaires pour l'analyse de la parcelle.
        
        Args:
            parcelle: TelepacParcelle à découper
            zone: ZoneAnalyse associée
            annee: Année d'analyse
            resolution: Résolution en mètres
            force: Si True, force le redécoupage même si les bandes existent déjà
        
        Returns:
            Nombre de bandes créées pour la parcelle
        """
        if not parcelle.geometry:
            print(f"⚠️ Parcelle {parcelle.code_parcelle} n'a pas de géométrie")
            return 0
        
        # Récupérer ou créer l'analyse pour cette parcelle
        analyse, _ = AnalyseCulture.objects.get_or_create(
            parcelle=parcelle,
            annee=annee,
            defaults={'zone': zone}
        )
        
        # Récupérer toutes les tuiles complètes disponibles pour cette zone/année
        tuiles_zone = TuileZone.objects.filter(
            zone=zone,
            annee=annee,
            resolution=resolution
        ).order_by('date_debut', 'nom_bande')
        
        if not tuiles_zone.exists():
            print(f"⚠️ Aucune tuile complète trouvée pour la zone {zone.id}, année {annee}")
            return 0
        
        print(f"📐 Découpage de la parcelle {parcelle.code_parcelle} depuis {tuiles_zone.count()} tuile(s) complète(s)")
        
        # Grouper les tuiles par date
        tuiles_par_date = {}
        for tuile in tuiles_zone:
            date_key = str(tuile.date_debut)
            if date_key not in tuiles_par_date:
                tuiles_par_date[date_key] = []
            tuiles_par_date[date_key].append(tuile)
        
        bandes_crees = 0
        import os
        from django.conf import settings
        from django.core.files import File
        
        # Créer le répertoire de destination pour cette parcelle
        save_dir_parcelle = os.path.join(
            settings.MEDIA_ROOT, 
            'bandes_sentinel', 
            f"{parcelle.code_parcelle}_{annee}"
        )
        os.makedirs(save_dir_parcelle, exist_ok=True)
        
        # Découper chaque date
        for date_key, tuiles_date in tuiles_par_date.items():
            # Récupérer le bbox réel depuis le premier fichier TIFF (plus fiable que les métadonnées)
            tuile_ref = tuiles_date[0]
            bbox_tuile_date = None
            
            # Essayer de lire le bbox réel depuis le fichier TIFF
            if tuile_ref.fichier and os.path.exists(tuile_ref.fichier.path):
                try:
                    import rasterio
                    with rasterio.open(tuile_ref.fichier.path) as src:
                        tiff_bounds = src.bounds
                        bbox_tuile_date = [tiff_bounds.left, tiff_bounds.bottom, tiff_bounds.right, tiff_bounds.top]
                        print(f"📐 Bbox réel lu depuis TIFF pour date {date_key}: {bbox_tuile_date}")
                except Exception as e:
                    print(f"⚠️ Impossible de lire le bbox depuis le TIFF: {e}")
            
            # Fallback: utiliser les métadonnées
            if not bbox_tuile_date:
                bbox_tuile_date = tuile_ref.metadata.get('bbox')
            
            if not bbox_tuile_date or len(bbox_tuile_date) != 4:
                print(f"⚠️ Bbox invalide pour la tuile {tuile_ref.id}")
                continue
            
            # Utiliser ce bbox pour toutes les tuiles de cette date
            bbox_tuile = bbox_tuile_date
            print(f"📐 Bbox utilisé pour toutes les tuiles de la date {date_key}: {bbox_tuile}")
            
            # Découper chaque bande
            for tuile in tuiles_date:
                if not tuile.fichier:
                    continue
                
                # Vérifier si la bande existe déjà
                bande_existante = BandeSentinel.objects.filter(
                    analyse=analyse,
                    date_debut=tuile.date_debut,
                    date_fin=tuile.date_fin,
                    nom_bande=tuile.nom_bande,
                    resolution=tuile.resolution
                ).first()
                
                if bande_existante and bande_existante.fichier and not force:
                    # Bande déjà découpée
                    continue
                
                try:
                    # Charger l'image de la tuile complète
                    # Les fichiers TIFF peuvent être multi-bandes, utiliser rasterio
                    import rasterio
                    from PIL import Image
                    import numpy as np
                    
                    tuile_path = tuile.fichier.path
                    if not os.path.exists(tuile_path):
                        print(f"⚠️ Fichier tuile introuvable: {tuile_path}")
                        continue
                    
                    # Déterminer le format du fichier
                    is_tiff = tuile_path.lower().endswith(('.tif', '.tiff'))
                    img_array = None
                    # Utiliser le bbox réel du TIFF si disponible (déjà lu pour la date), sinon celui des métadonnées
                    bbox_tuile_utilise = bbox_tuile  # Ce bbox est déjà le bbox réel du TIFF si lu au début de la boucle date
                    
                    if is_tiff:
                        # Ouvrir le fichier TIFF avec rasterio
                        try:
                            with rasterio.open(tuile_path) as src:
                                # IMPORTANT: Utiliser le bbox réel du fichier TIFF, pas celui des métadonnées
                                # Le bbox réel correspond aux dimensions de l'image lue
                                tiff_bounds = src.bounds  # (left, bottom, right, top)
                                bbox_tuile_reel = [tiff_bounds.left, tiff_bounds.bottom, tiff_bounds.right, tiff_bounds.top]
                                
                                # Déterminer quelle bande lire
                                bande_index = None
                                
                                # Vérifier les métadonnées de la tuile pour trouver l'index de la bande
                                metadata = tuile.metadata or {}
                                bande_index_map = metadata.get('bande_index_map', {})
                                
                                if bande_index_map and tuile.nom_bande in bande_index_map:
                                    # Utiliser le mapping depuis les métadonnées
                                    idx_from_map = bande_index_map[tuile.nom_bande]
                                    if idx_from_map is not None:
                                        bande_index = idx_from_map + 1  # rasterio utilise 1-based indexing
                                    else:
                                        bande_index = None
                                elif 'bande_index' in metadata:
                                    # Utiliser l'index direct si disponible
                                    idx_from_meta = metadata['bande_index']
                                    if idx_from_meta is not None:
                                        bande_index = idx_from_meta + 1  # rasterio utilise 1-based indexing
                                    else:
                                        bande_index = None
                                else:
                                    # Essayer de trouver la bande par description
                                    bande_index = None
                                    for i in range(1, src.count + 1):
                                        desc = src.descriptions[i - 1] if src.descriptions else None
                                        if desc:
                                            # Format de description: "B02 - Blue" ou juste "B02"
                                            band_name = desc.split(' - ')[0].strip()
                                            if band_name == tuile.nom_bande:
                                                bande_index = i
                                                break
                                    
                                    # Si toujours pas trouvé, essayer de lire la première bande
                                    if bande_index is None:
                                        if src.count == 1:
                                            bande_index = 1
                                        else:
                                            print(f"⚠️ Impossible de déterminer l'index de la bande {tuile.nom_bande} dans le TIFF")
                                            print(f"   Le TIFF a {src.count} bande(s), descriptions: {src.descriptions}")
                                            continue
                                
                                # Vérifier que l'index est valide
                                if bande_index is None:
                                    print(f"⚠️ Impossible de déterminer l'index de la bande {tuile.nom_bande}")
                                    print(f"   bande_index_map: {bande_index_map}")
                                    print(f"   metadata bande_index: {metadata.get('bande_index')}")
                                    print(f"   descriptions: {src.descriptions}")
                                    continue
                                
                                if bande_index < 1 or bande_index > src.count:
                                    print(f"⚠️ Index de bande invalide: {bande_index} (TIFF a {src.count} bande(s))")
                                    continue
                                
                                # Lire la bande spécifique
                                img_array = src.read(bande_index).astype(np.float32)
                                
                                # Convertir en 2D si nécessaire (rasterio peut retourner 3D)
                                if len(img_array.shape) == 3:
                                    img_array = img_array[0, :, :]
                                elif len(img_array.shape) != 2:
                                    print(f"⚠️ Format d'image non supporté: shape {img_array.shape}")
                                    continue
                                
                                # Le bbox réel du TIFF est déjà dans bbox_tuile (lu au début de la boucle date)
                                # Vérifier que c'est bien le même
                                if abs(bbox_tuile_reel[0] - bbox_tuile[0]) > 1e-6 or abs(bbox_tuile_reel[1] - bbox_tuile[1]) > 1e-6:
                                    print(f"⚠️ Bbox réel du TIFF différent du bbox de la date pour {tuile.nom_bande}")
                                    print(f"   Bbox date: {bbox_tuile}")
                                    print(f"   Bbox TIFF: {bbox_tuile_reel}")
                                    bbox_tuile_utilise = bbox_tuile_reel
                                else:
                                    bbox_tuile_utilise = bbox_tuile
                        except Exception as e:
                            print(f"⚠️ Erreur lors de la lecture du TIFF avec rasterio: {e}")
                            print(f"   Tentative avec PIL en fallback...")
                            # Fallback: essayer avec PIL
                            try:
                                img_tuile = Image.open(tuile_path).convert('L')
                                img_array = np.array(img_tuile, dtype=np.float32)
                            except Exception as e2:
                                print(f"⚠️ Erreur également avec PIL: {e2}")
                                continue
                    else:
                        # Fichier PNG ou autre format, utiliser PIL
                        try:
                            img_tuile = Image.open(tuile_path).convert('L')
                            img_array = np.array(img_tuile, dtype=np.float32)
                        except Exception as e:
                            print(f"⚠️ Erreur lors de la lecture du fichier avec PIL: {e}")
                            continue
                    
                    if img_array is None:
                        print(f"⚠️ Impossible de charger l'image depuis {tuile_path}")
                        continue
                    
                    # Découper selon la géométrie de la parcelle
                    # Utiliser le bbox réel du TIFF si disponible, sinon celui des métadonnées
                    chemin_decoupe = os.path.join(
                        save_dir_parcelle,
                        f"{parcelle.code_parcelle}_{date_key}_{tuile.nom_bande}_{resolution}m.png"
                    )
                    
                    resultat_decoupe = self.sentinel_service._decouper_image_parcelle(
                        img_array,
                        bbox_tuile_utilise,
                        parcelle.geometry,
                        chemin_decoupe
                    )
                    
                    if resultat_decoupe:
                        # OPTIMISATION: Créer ou mettre à jour la BandeSentinel avec gestion thread-safe
                        from django.db import transaction, IntegrityError
                        
                        try:
                            bande = BandeSentinel.objects.get(
                                analyse=analyse,
                                date_debut=tuile.date_debut,
                                date_fin=tuile.date_fin,
                                nom_bande=tuile.nom_bande,
                                resolution=tuile.resolution
                            )
                            created = False
                        except BandeSentinel.DoesNotExist:
                            # Créer la bande dans une transaction pour éviter les conflits de race condition
                            try:
                                with transaction.atomic():
                                    bande = BandeSentinel.objects.create(
                                        analyse=analyse,
                                        date_debut=tuile.date_debut,
                                        date_fin=tuile.date_fin,
                                        nom_bande=tuile.nom_bande,
                                        resolution=tuile.resolution,
                                        tuile_zone=tuile
                                    )
                                    created = True
                            except IntegrityError:
                                # Un autre worker a créé la bande entre temps, la récupérer
                                try:
                                    bande = BandeSentinel.objects.get(
                                        analyse=analyse,
                                        date_debut=tuile.date_debut,
                                        date_fin=tuile.date_fin,
                                        nom_bande=tuile.nom_bande,
                                        resolution=tuile.resolution
                                    )
                                    created = False
                                except BandeSentinel.DoesNotExist:
                                    # Erreur inattendue, passer à la suivante
                                    print(f"⚠️ Erreur: Impossible de créer ou récupérer la bande {tuile.nom_bande}")
                                    continue
                        
                        if not bande.fichier or force:
                            with open(resultat_decoupe, 'rb') as f:
                                bande.fichier.save(os.path.basename(resultat_decoupe), File(f), save=False)
                        
                        # Sauvegarder les métadonnées
                        bande.metadata = {
                            'bbox': bbox_tuile,
                            'source': 'tuile_zone',
                            'tuile_zone_id': tuile.id
                        }
                        bande.tuile_zone = tuile
                        bande.save()
                        
                        bandes_crees += 1
                
                except Exception as e:
                    print(f"⚠️ Erreur lors du découpage de la bande {tuile.nom_bande}: {e}")
                    import traceback
                    traceback.print_exc()
                    continue
        
        print(f"✅ {bandes_crees} bande(s) créée(s) pour la parcelle {parcelle.code_parcelle}")
        return bandes_crees
    
    def decouper_toutes_parcelles_zone_depuis_tuiles(self, zone, annee, resolution=10, force=False):
        """
        Découpe automatiquement toutes les parcelles d'une zone depuis les tuiles complètes
        et relie les bandes aux analyses pour permettre les analyses ML.
        
        Cette fonction s'assure que toutes les parcelles qui intersectent avec la zone
        (y compris celles coupées par les bordures) ont leurs bandes découpées et reliées
        aux analyses.
        
        Args:
            zone: ZoneAnalyse
            annee: Année d'analyse
            resolution: Résolution en mètres (10, 20, ou 60)
            force: Si True, force le redécoupage même si les bandes existent déjà
        
        Returns:
            Dict avec le nombre de bandes créées par parcelle
        """
        from .models import TelepacParcelle, AnalyseCulture
        
        print(f"🔪 [decouper_toutes_parcelles_zone_depuis_tuiles] Début pour zone {zone.id}, année {annee}, résolution {resolution}m")
        
        # Vérifier que les tuiles complètes existent pour cette zone
        tuiles_zone = TuileZone.objects.filter(
            zone=zone,
            annee=annee,
            resolution=resolution
        )
        
        if not tuiles_zone.exists():
            print(f"⚠️ Aucune tuile complète trouvée pour la zone {zone.id}, année {annee}, résolution {resolution}m")
            print(f"   Veuillez d'abord télécharger les tuiles complètes avec telecharger_tuiles_completes_zone()")
            return {}
        
        print(f"📦 {tuiles_zone.count()} tuile(s) complète(s) trouvée(s) pour la zone {zone.id}")
        
        # Récupérer toutes les parcelles qui intersectent avec la zone
        # Utiliser la géométrie de la zone pour trouver toutes les parcelles, y compris celles coupées par les bordures
        parcelles = TelepacParcelle.objects.filter(
            annee=annee,
            geometry__intersects=zone.geometry
        )
        
        if not parcelles.exists():
            print(f"⚠️ Aucune parcelle trouvée pour la zone {zone.id} et l'année {annee}")
            return {}
        
        print(f"📐 {parcelles.count()} parcelle(s) trouvée(s) pour la zone {zone.id}")
        
        resultats_par_parcelle = {}
        total_bandes_crees = 0
        
        # Découper chaque parcelle depuis les tuiles complètes
        for idx, parcelle in enumerate(parcelles, 1):
            print(f"\n{'='*80}")
            print(f"🔪 Parcelle {idx}/{parcelles.count()}: {parcelle.code_parcelle}")
            
            try:
                # S'assurer que l'analyse existe pour cette parcelle
                analyse, _ = AnalyseCulture.objects.get_or_create(
                    parcelle=parcelle,
                    annee=annee,
                    defaults={'zone': zone}
                )
                
                # Mettre à jour la zone si elle n'était pas définie
                if not analyse.zone:
                    analyse.zone = zone
                    analyse.save()
                
                # Découper la parcelle depuis les tuiles complètes
                bandes_crees = self.decouper_parcelle_depuis_tuiles(
                    parcelle=parcelle,
                    zone=zone,
                    annee=annee,
                    resolution=resolution,
                    force=force
                )
                
                resultats_par_parcelle[parcelle.code_parcelle] = bandes_crees
                total_bandes_crees += bandes_crees
                
                print(f"✅ {bandes_crees} bande(s) créée(s) pour la parcelle {parcelle.code_parcelle}")
                
            except Exception as e:
                print(f"❌ Erreur lors du découpage de la parcelle {parcelle.code_parcelle}: {e}")
                import traceback
                traceback.print_exc()
                resultats_par_parcelle[parcelle.code_parcelle] = 0
                continue
        
        print(f"\n{'='*80}")
        print(f"✅ Découpage terminé pour {parcelles.count()} parcelle(s)")
        print(f"📊 Total: {total_bandes_crees} bande(s) créée(s)")
        print(f"{'='*80}\n")
        
        return resultats_par_parcelle

