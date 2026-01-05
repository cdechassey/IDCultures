from django.conf import settings
from django.db.models import Q
from .models import ZoneAnalyse, AnalyseCulture, TelepacParcelle, BandeSentinel, IndiceSentinel
from .utils import get_years_window
import numpy as np
import requests
import json
import time
import warnings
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
                    x = int(((lon - minx) / (maxx - minx)) * width)
                    y = int(((maxy - lat) / (maxy - miny)) * height)
                    pixel_coords.append((x, y))
                
                # Dessiner le polygone rempli en blanc (visible)
                draw.polygon(pixel_coords, fill=255)  # 255 = visible (blanc)
                
                # Gérer les trous (interior rings)
                for interior in geom_shapely.interiors:
                    hole_coords = []
                    for lon, lat in interior.coords:
                        x = int(((lon - minx) / (maxx - minx)) * width)
                        y = int(((maxy - lat) / (maxy - miny)) * height)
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
            
            # Appliquer le masque aux données (1 = visible, 0 = masqué)
            masked_data = np.where(mask_array == 255, image_data, 0).astype(np.uint8)
            
            # Vérifier le résultat après masquage
            masked_valid_count = np.sum(masked_data > 0)
            print(f"Image après masque: min={np.min(masked_data)}, max={np.max(masked_data)}, mean={np.mean(masked_data):.2f}, pixels non-nuls={masked_valid_count}")
            
            if masked_valid_count == 0:
                print(f"⚠️ ATTENTION: Après masquage, tous les pixels sont à 0! Problème de correspondance masque/image.")
                return None
            
            # Convertir en uint8 si nécessaire
            if masked_data.dtype != np.uint8:
                masked_data = np.clip(masked_data, 0, 255).astype(np.uint8)
            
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
        Utilise la résolution optimale pour chaque bande :
        - 10m pour B02, B03, B04, B08
        - 20m pour B05, B06, B07, B08A, B11, B12
        
        Args:
            geometry: Géométrie Django (Polygon, etc.)
            start_date: Date de début (str 'YYYY-MM-DD' ou date)
            end_date: Date de fin (str 'YYYY-MM-DD' ou date)
            resolution: Résolution cible en mètres (10, 20, ou 60) - utilisé comme résolution minimale
            save_dir: Répertoire où sauvegarder les fichiers (optionnel)
        
        Returns:
            Liste de dictionnaires avec les métadonnées de chaque bande téléchargée
        """
        if not self.is_configured or not SENTINELHUB_AVAILABLE:
            return []
        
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
        
        # Grouper les bandes par résolution
        bandes_par_resolution = {}
        for band, res in bandes_a_telecharger:
            if res not in bandes_par_resolution:
                bandes_par_resolution[res] = []
            bandes_par_resolution[res].append(band)
        
        try:
            bbox = self.get_bbox_from_geometry(geometry)
            if not bbox:
                print("Erreur: Impossible de créer le bbox depuis la géométrie")
                return []
            
            resultats_combines = []
            
            # Télécharger chaque groupe de résolution séparément
            for res, bandes_group in bandes_par_resolution.items():
                print(f"\n📥 Téléchargement des bandes à {res}m: {', '.join(bandes_group)}")

                # Normaliser les noms pour Sentinel Hub (B08A -> B8A)
                def _sentinel_band_name(band_name):
                    return 'B8A' if band_name == 'B08A' else band_name

                bandes_group_sh = [_sentinel_band_name(b) for b in bandes_group]
                
                # Calculer les dimensions selon la résolution de ce groupe
                bbox_size = bbox_to_dimensions(bbox, resolution=res)
                
                if not isinstance(bbox_size, tuple) or len(bbox_size) != 2:
                    print(f"Erreur: Dimensions invalides pour résolution {res}m: {bbox_size}")
                    continue
                
                width, height = bbox_size
                print(f"Dimensions: {width}x{height} pixels (résolution {res}m)")
                
                # Ajouter les canaux nuages: CLP (cloud prob) et SCL (scene classification)
                cloud_channels = ['CLP', 'SCL']
                bandes_all = bandes_group_sh + cloud_channels

                # APPROCHE: Deux requêtes séparées pour éviter les NaN
                # 1. Requête pour les bandes de réflectance
                bandes_js = '["' + '", "'.join(bandes_group_sh) + '"]'
                
                evalscript_refl = f"""
                //VERSION=3
                function setup() {{
                    return {{
                        input: [{{
                            bands: {bandes_js},
                            units: "REFLECTANCE"
                        }}],
                        output: {{
                            bands: {len(bandes_group_sh)},
                            sampleType: "FLOAT32"
                        }}
                    }};
                }}
                
                function evaluatePixel(samples) {{
                    return [
                        {', '.join([f'samples.{b}' for b in bandes_group_sh])}
                    ];
                }}
                """
                
                # 2. Requête pour CLP/SCL (en DN)
                cloud_js = '["CLP", "SCL"]'
                evalscript_clouds = f"""
                //VERSION=3
                function setup() {{
                    return {{
                        input: [{{
                            bands: {cloud_js},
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
                
                # Créer les deux requêtes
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
                
                # Log des requêtes
                print(f"Requête Sentinel Hub (réflectance):")
                print(f"  Dates: {start_date} à {end_date}")
                print(f"  Bbox: {bbox}")
                print(f"  Size: {bbox_size}")
                print(f"  Bandes: {bandes_group_sh}")
                print(f"  Résolution: {res}m")
                
                # Obtenir les données de réflectance
                def _get_data_refl():
                    try:
                        result = request_refl.get_data()
                        print(f"  ✅ Données réflectance reçues de Sentinel Hub")
                        return result
                    except Exception as e:
                        print(f"  ❌ Erreur lors de la requête réflectance: {e}")
                        raise
                
                data_refl = _executer_avec_retry(_get_data_refl, max_retries=5, initial_delay=3.0, max_delay=120.0)
                
                if data_refl is None or not data_refl:
                    print(f"⚠ Impossible d'obtenir les données réflectance pour la période {start_date} à {end_date} (résolution {res}m)")
                    continue
                
                image_data_refl = data_refl[0] if isinstance(data_refl, list) else data_refl
                
                if not isinstance(image_data_refl, np.ndarray):
                    print(f"Format de données réflectance inattendu: {type(image_data_refl)}")
                    continue
                
                # Obtenir les données CLP/SCL
                print(f"Requête Sentinel Hub (CLP/SCL):")
                print(f"  Dates: {start_date} à {end_date}")
                print(f"  Résolution: {res}m")
                
                def _get_data_clouds():
                    try:
                        result = request_clouds.get_data()
                        print(f"  ✅ Données CLP/SCL reçues de Sentinel Hub")
                        return result
                    except Exception as e:
                        print(f"  ⚠ Erreur lors de la requête CLP/SCL (continuons sans): {e}")
                        return None  # Ne pas bloquer si CLP/SCL échoue
                
                data_clouds = _executer_avec_retry(_get_data_clouds, max_retries=3, initial_delay=2.0, max_delay=60.0)
                
                # Normaliser le format des données réflectance vers (bands, height, width)
                resultat_normalisation = _normaliser_format_image(image_data_refl, len(bandes_group_sh))
                if resultat_normalisation is None:
                    continue
                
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
                                print(f"  ✅ CLP/SCL chargés: shape CLP={clp_data.shape}, SCL={scl_data.shape}")
                            else:
                                print(f"  ⚠ Dimensions CLP/SCL ne correspondent pas: ({h_clouds}, {w_clouds}) vs ({actual_height}, {actual_width})")
                
                # Fusionner les données: réflectance + CLP + SCL
                if clp_data is not None and scl_data is not None:
                    # Concaténer les bandes: [réflectance..., CLP, SCL]
                    image_data = np.concatenate([
                        image_data_refl_norm,
                        clp_data[np.newaxis, :, :],
                        scl_data[np.newaxis, :, :]
                    ], axis=0)
                    num_bands = num_bands_refl + 2
                else:
                    # Utiliser seulement les données de réflectance
                    image_data = image_data_refl_norm
                    num_bands = num_bands_refl
                
                # Diagnostic des données reçues
                print(f"Données Sentinel Hub reçues: shape={image_data.shape}, dtype={image_data.dtype}")
                if isinstance(image_data, np.ndarray) and image_data.size > 0:
                    nan_count = np.sum(np.isnan(image_data))
                    zero_count = np.sum(image_data == 0)
                    total_pixels = image_data.size
                    try:
                        min_val = np.nanmin(image_data)
                        max_val = np.nanmax(image_data)
                    except:
                        min_val = max_val = float('nan')
                    print(f"  Statistiques brutes: NaN={nan_count}/{total_pixels} ({100*nan_count/total_pixels:.1f}%), "
                          f"zéro={zero_count}/{total_pixels} ({100*zero_count/total_pixels:.1f}%), "
                          f"min={min_val:.6f}, max={max_val:.6f}")
                    
                    if nan_count == total_pixels:
                        print(f"  ⚠️ ERREUR CRITIQUE: Toutes les données sont NaN!")
                        print(f"  Vérifiez que des images Sentinel-2 sont disponibles pour la période {start_date} à {end_date}")
                        print(f"  Bbox utilisé: {bbox}")
                        continue
                
                print(f"Données reçues (résolution {res}m): {num_bands} bandes, dimensions {actual_width}x{actual_height}")
                
                # Obtenir le bbox
                bbox_coords = _extraire_coordonnees_bbox(bbox, geometry)  # [minx, miny, maxx, maxy]
                if bbox_coords is None:
                    print("Erreur: Impossible d'extraire les coordonnées du bbox")
                    continue
                
                if save_dir:
                    import os
                    from PIL import Image
                    import rasterio
                    from rasterio.transform import from_bounds
                    
                    os.makedirs(save_dir, exist_ok=True)
                    
                    # Extraire les canaux nuage (si présents)
                    clp_idx = len(bandes_group)
                    scl_idx = len(bandes_group) + 1
                    clp_data = image_data[clp_idx, :, :] if num_bands > clp_idx else None
                    scl_data = image_data[scl_idx, :, :] if num_bands > scl_idx else None

                    # Calculer les statistiques et ratios de nuages pour chaque bande
                    cloud_ratio_clp = None
                    cloud_ratio_scl = None
                    if clp_data is not None and clp_data.size > 0:
                        cloud_ratio_clp = float(np.mean(clp_data >= 0.4))
                        print(f"  Cloud ratio CLP: {cloud_ratio_clp:.2%} (seuil 0.4)")
                    if scl_data is not None and scl_data.size > 0:
                        scl_mask = np.isin(scl_data.astype(np.int32), [3, 8, 9, 10, 11])
                        cloud_ratio_scl = float(np.mean(scl_mask))
                        print(f"  Cloud ratio SCL: {cloud_ratio_scl:.2%} (classes nuages)")
                    
                    # Afficher les statistiques pour chaque bande (sans sauvegarder de PNG)
                    for idx, (band, band_sh) in enumerate(zip(bandes_group, bandes_group_sh)):
                        band_data = image_data[idx, :, :]
                        
                        # Statistiques des données brutes
                        total_pixels = band_data.size
                        nan_count = np.sum(np.isnan(band_data))
                        zero_count = np.sum(band_data == 0)
                        positive_count = np.sum(band_data > 0)
                        
                        valid_mask = ~np.isnan(band_data) & (band_data >= 0)
                        if np.any(valid_mask):
                            min_refl = np.min(band_data[valid_mask])
                            max_refl = np.max(band_data[valid_mask])
                            mean_refl = np.mean(band_data[valid_mask])
                            positive_count_valid = np.sum(valid_mask & (band_data > 0))
                        else:
                            min_refl = max_refl = mean_refl = 0.0
                            positive_count_valid = 0
                        
                        print(f"Bande {band} (réflectance brute): shape={band_data.shape}, "
                              f"min={min_refl:.4f}, max={max_refl:.4f}, moy={mean_refl:.4f}, "
                              f"pixels valides={positive_count_valid}/{band_data.size}, "
                              f"NaN={nan_count}, zéro={zero_count}")
                    
                    # Sauvegarder uniquement un fichier TIFF multi-bandes avec toutes les bandes de ce groupe
                    tiff_filename = f"toutes_bandes_{res}m_{start_date}_{end_date}.tif"
                    tiff_path = os.path.join(save_dir, tiff_filename)
                    
                    # Créer le transform pour le géoréférencement
                    minx, miny, maxx, maxy = bbox_coords
                    transform = from_bounds(minx, miny, maxx, maxy, actual_width, actual_height)
                    
                    # Sauvegarder en TIFF avec géoréférencement (inclut bandes + CLP + SCL)
                    with rasterio.open(
                        tiff_path,
                        'w',
                        driver='GTiff',
                        height=actual_height,
                        width=actual_width,
                        count=num_bands,
                        dtype=image_data.dtype,
                        crs='EPSG:4326',
                        transform=transform,
                        compress='lzw'
                    ) as dst:
                        for idx, band_name in enumerate(bandes_all):
                            dst.write(image_data[idx, :, :], idx + 1)
                            if band_name in SENTINEL2_BANDS:
                                desc = f"{band_name} - {SENTINEL2_BANDS[band_name]['name']}"
                            elif band_name == 'CLP':
                                desc = "CLP - Cloud probability"
                            elif band_name == 'SCL':
                                desc = "SCL - Scene classification"
                            else:
                                desc = band_name
                            dst.set_band_description(idx + 1, desc)
                    
                    print(f"✅ Fichier TIFF multi-bandes sauvegardé (résolution {res}m): {tiff_path}")
                    print(f"   Contient {num_bands} bande(s): {', '.join(bandes_all)}")
                    
                    # Créer un résultat pour chaque bande individuelle, tous pointant vers le même TIFF
                    for idx, band_name in enumerate(bandes_all):
                        resultats_combines.append({
                            'bande': band_name,
                            'nom': SENTINEL2_BANDS[band_name]['name'] if band_name in SENTINEL2_BANDS else band_name,
                            'resolution_native': SENTINEL2_BANDS[band_name]['resolution'] if band_name in SENTINEL2_BANDS else res,
                            'file_path': tiff_path,  # Tous pointent vers le même TIFF
                            'bbox': bbox_coords,
                            'size': (actual_width, actual_height),
                            'resolution': res,
                            'band_index': idx,  # Index de la bande dans le TIFF (pour référence future)
                            'cloud_ratio': cloud_ratio_clp if cloud_ratio_clp is not None else cloud_ratio_scl,
                            'cloud_ratio_clp': cloud_ratio_clp,
                            'cloud_ratio_scl': cloud_ratio_scl
                        })
            
            return resultats_combines
            
        except Exception as e:
            print(f"Erreur lors du téléchargement de toutes les bandes: {e}")
            import traceback
            traceback.print_exc()
            return []


class TelepacService:
    """Service pour interroger l'API Carto IGN (RPG) et vérifier les données disponibles"""
    
    def __init__(self):
        # API Carto IGN - Module RPG (publique, pas de clé nécessaire)
        self.api_base_url = 'https://apicarto.ign.fr/api/rpg/v1'
        self.is_configured = True  # API publique, toujours disponible
    
    def chercher_parcelles_local(self, zone, annee=None):
        """Cherche les parcelles Telepac dans la base de données locale qui intersectent avec la zone"""
        parcelles = TelepacParcelle.objects.filter(
            geometry__intersects=zone.geometry
        )
        
        if annee:
            parcelles = parcelles.filter(annee=annee)
        
        resultats = []
        for parcelle in parcelles:
            intersection = zone.geometry.intersection(parcelle.geometry)
            surface_intersection = intersection.area if intersection else 0
            surface_zone = zone.geometry.area
            pourcentage = (surface_intersection / surface_zone * 100) if surface_zone > 0 else 0
            
            resultats.append({
                'code_parcelle': parcelle.code_parcelle,
                'annee': parcelle.annee,
                'code_culture': parcelle.code_culture,
                'libelle_culture': parcelle.libelle_culture,
                'surface_parcelle': parcelle.surface,
                'surface_intersection': surface_intersection,
                'pourcentage_couverture': round(pourcentage, 2),
                'source': 'local',
                'geometry': json.loads(parcelle.geometry.geojson)  # Ajouter la géométrie
            })
        
        return resultats
    
    def chercher_parcelles_api(self, zone, annee=None, page_size=1000, max_pages=None):
        """
        Cherche les parcelles RPG via l'API Carto IGN (publique) avec pagination
        
        Args:
            zone: ZoneAnalyse
            annee: Année de recherche (optionnel)
            page_size: Nombre de résultats par page (défaut: 1000)
            max_pages: Nombre maximum de pages à récupérer (None = toutes)
        """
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
            
            all_resultats = []
            page = 1
            has_more = True
            
            while has_more:
                # Ajouter les paramètres de pagination à l'URL
                url = f"{self.api_base_url}?page={page}&limit={page_size}"
                
                response = requests.post(
                    url,
                    json=body,
                    headers=headers,
                    timeout=60  # Timeout augmenté pour les grandes zones
                )
                
                if response.status_code == 200:
                    data = response.json()
                    # L'API Carto retourne un FeatureCollection GeoJSON
                    features = data.get('features', [])
                    
                    if not features:
                        has_more = False
                        break
                    
                    for feature in features:
                        props = feature.get('properties', {})
                        geom = feature.get('geometry')
                        
                        # Calculer la surface d'intersection
                        if geom:
                            try:
                                feature_geom = GEOSGeometry(json.dumps(geom))
                                # Valider et corriger la géométrie si nécessaire
                                if not feature_geom.valid:
                                    try:
                                        feature_geom = feature_geom.buffer(0)  # Corriger les géométries invalides
                                    except Exception:
                                        # Si la correction échoue, ignorer cette parcelle
                                        continue
                                
                                if feature_geom.valid:
                                    try:
                                        intersection = zone.geometry.intersection(feature_geom)
                                        # Vérifier que l'intersection est valide
                                        if intersection and hasattr(intersection, 'valid') and intersection.valid:
                                            surface_intersection = intersection.area
                                        else:
                                            surface_intersection = 0
                                        surface_zone = zone.geometry.area
                                        pourcentage = (surface_intersection / surface_zone * 100) if surface_zone > 0 else 0
                                    except Exception:
                                        # Ignorer les erreurs TopologyException
                                        surface_intersection = 0
                                        pourcentage = 0
                                else:
                                    surface_intersection = 0
                                    pourcentage = 0
                            except Exception as e:
                                # Ignorer les erreurs de géométrie invalide (TopologyException)
                                # Ne pas logger pour éviter le spam dans les logs
                                surface_intersection = 0
                                pourcentage = 0
                        else:
                            surface_intersection = 0
                            pourcentage = 0
                        
                        # Extraire les propriétés selon le format de l'API Carto IGN
                        id_parcel = props.get('id_parcel') or props.get('id_parcelle') or f"RPG_{len(all_resultats)}"
                        code_cultu = props.get('code_cultu') or props.get('code_culture') or ''
                        culture_d1 = props.get('culture_d1') or ''
                        culture_d2 = props.get('culture_d2') or ''
                        # Construire le libellé complet
                        libelle_culture = ' '.join(filter(None, [culture_d1, culture_d2])) or code_cultu or 'Non spécifié'
                        surf_parc = props.get('surf_parc') or props.get('surface') or 0.0
                        
                        annee_parcelle = annee or props.get('campagne') or props.get('annee')
                        
                        all_resultats.append({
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
                    
                    # Vérifier s'il y a plus de résultats
                    # L'API peut retourner un champ 'total' ou 'count' pour indiquer le nombre total
                    total_count = data.get('total') or data.get('count')
                    if total_count:
                        if len(all_resultats) >= total_count:
                            has_more = False
                        elif len(features) < page_size:
                            has_more = False
                        else:
                            has_more = True
                    else:
                        # Si pas d'info sur le total, continuer tant qu'on reçoit page_size résultats
                        has_more = len(features) == page_size
                    
                    # Vérifier la limite de pages
                    if max_pages and page >= max_pages:
                        has_more = False
                    
                    page += 1
                    print(f"📄 Page {page - 1} récupérée: {len(features)} parcelles (total: {len(all_resultats)})")
                    
                elif response.status_code == 400:
                    # Erreur de requête, arrêter
                    print(f"Erreur API Carto IGN (400): {response.text}")
                    has_more = False
                else:
                    print(f"Erreur API Carto IGN: {response.status_code} - {response.text}")
                    has_more = False
            
            print(f"✅ Total parcelles récupérées: {len(all_resultats)}")
            return all_resultats
                
        except Exception as e:
            print(f"Erreur lors de l'appel à l'API Carto IGN: {e}")
            import traceback
            traceback.print_exc()
            return []
    
    def chercher_parcelles(self, zone, annee=None, utiliser_api=True):
        """Cherche les parcelles RPG (local + API Carto IGN)"""
        resultats = self.chercher_parcelles_local(zone, annee)
        
        if utiliser_api:
            resultats_api = self.chercher_parcelles_api(zone, annee)
            resultats.extend(resultats_api)
        
        return resultats
    
    def enregistrer_parcelles_zone(self, zone, annees=None, forcer_mise_a_jour=False):
        """Enregistre toutes les parcelles trouvées pour une zone sur plusieurs années"""
        if annees is None:
            annees = get_years_window()  # Années par défaut basées sur l'année de référence
        
        parcelles_enregistrees = []
        parcelles_mises_a_jour = []
        
        for annee in annees:
            parcelles_trouvees = self.chercher_parcelles(zone, annee, utiliser_api=True)
            
            for parcelle_data in parcelles_trouvees:
                # Construire un code unique pour la parcelle
                code_parcelle = parcelle_data.get('code_parcelle')
                annee_parcelle = parcelle_data.get('annee', annee)
                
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
                
                # Créer ou mettre à jour la parcelle
                parcelle, created = TelepacParcelle.objects.update_or_create(
                    code_parcelle=code_parcelle_unique,
                    annee=annee_parcelle,
                    defaults={
                        'code_culture': parcelle_data.get('code_culture', ''),
                        'libelle_culture': parcelle_data.get('libelle_culture', 'Non spécifié'),
                        'surface': parcelle_data.get('surface_parcelle', 0.0),
                        'geometry': geometry
                    }
                )
                
                if created:
                    parcelles_enregistrees.append(parcelle)
                elif forcer_mise_a_jour:
                    parcelles_mises_a_jour.append(parcelle)
        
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


# Variable globale pour éviter d'afficher le warning mgrs plusieurs fois
_mgrs_warning_shown = False

class TileDownloadService:
    """Service pour télécharger et gérer les tuiles Sentinel MGRS"""
    
    def __init__(self):
        global _mgrs_warning_shown
        self.sentinel_service = SentinelHubService()
        self._base_dir = os.path.join(settings.MEDIA_ROOT, 'tiles_sentinel')
        # Essayer d'importer mgrs pour le calcul des tuiles MGRS
        try:
            import mgrs
            self.mgrs_converter = mgrs.MGRS()
            self.mgrs_available = True
        except ImportError:
            self.mgrs_converter = None
            self.mgrs_available = False
            # Afficher le warning une seule fois
            if not _mgrs_warning_shown:
                print("⚠ Bibliothèque mgrs non disponible, utilisation de la méthode alternative (installer avec: pip install mgrs)")
                _mgrs_warning_shown = True
    
    def _lonlat_to_mgrs(self, lon, lat):
        """
        Convertit des coordonnées lon/lat en identifiant MGRS.
        
        Args:
            lon: Longitude (WGS84)
            lat: Latitude (WGS84)
        
        Returns:
            Identifiant MGRS (ex: '31TCJ') ou None si erreur
        """
        if self.mgrs_available and self.mgrs_converter:
            try:
                mgrs_code = self.mgrs_converter.toMGRS(lat, lon, MGRSPrecision=0)
                # Extraire uniquement la partie tuile (ex: '31TCJ' depuis '31TCJ1234567890')
                # Format MGRS: UTM_Zone + Bande_lettre + Colonne_lettre + 100km_square
                # Pour Sentinel-2, on veut juste UTM_Zone + Bande + Colonne (5 caractères)
                if len(mgrs_code) >= 5:
                    return mgrs_code[:5]
                return mgrs_code
            except Exception as e:
                print(f"Erreur lors de la conversion MGRS: {e}")
                return None
        else:
            # Méthode alternative: calculer approximativement depuis les coordonnées
            # Les tuiles Sentinel-2 MGRS sont de 110km x 110km
            # Format: UTM_Zone (2 chiffres) + Band_letter (1 lettre) + Column_letter (1 lettre) + 100km_square (2 chiffres)
            # Pour simplifier, on utilise juste UTM_Zone + Band + Column (5 caractères)
            try:
                # Calculer la zone UTM (1-60)
                utm_zone = int((lon + 180) / 6) + 1
                if utm_zone > 60:
                    utm_zone = 60
                
                # Calculer la bande de latitude (C-X, sauf I et O)
                lat_band = chr(ord('C') + int((lat + 80) / 8))
                if lat_band >= 'I':
                    lat_band = chr(ord(lat_band) + 1)
                if lat_band >= 'O':
                    lat_band = chr(ord(lat_band) + 1)
                
                # Calculer la colonne (A-Z, sauf I et O)
                # Les colonnes sont numérotées de 1 à 60 dans chaque zone UTM
                col_number = int((lon + 180 - (utm_zone - 1) * 6) / 6 * 10) % 24
                col_letter = chr(ord('A') + col_number)
                if col_letter >= 'I':
                    col_letter = chr(ord(col_letter) + 1)
                if col_letter >= 'O':
                    col_letter = chr(ord(col_letter) + 1)
                
                return f"{utm_zone:02d}{lat_band}{col_letter}"
            except Exception as e:
                print(f"Erreur lors du calcul MGRS alternatif: {e}")
                return None
    
    def _geometry_to_mgrs_tiles(self, geometry):
        """
        Calcule toutes les tuiles MGRS qui couvrent une géométrie.
        
        Args:
            geometry: GEOSGeometry (Polygon, MultiPolygon, etc.)
        
        Returns:
            Set d'identifiants MGRS uniques
        """
        tiles = set()
        
        if not geometry:
            return tiles
        
        try:
            # Obtenir le bbox de la géométrie
            extent = geometry.extent  # [minx, miny, maxx, maxy]
            minx, miny, maxx, maxy = extent
            
            # Échantillonner plusieurs points dans le bbox pour trouver toutes les tuiles
            # Les tuiles MGRS font environ 110km x 110km, donc on échantillonne tous les ~50km
            step = 0.5  # ~50km en degrés (approximatif)
            
            lon = minx
            while lon <= maxx:
                lat = miny
                while lat <= maxy:
                    tile_id = self._lonlat_to_mgrs(lon, lat)
                    if tile_id:
                        tiles.add(tile_id)
                    lat += step
                lon += step
            
            # Ajouter aussi les coins du bbox
            for lon, lat in [(minx, miny), (maxx, miny), (minx, maxy), (maxx, maxy)]:
                tile_id = self._lonlat_to_mgrs(lon, lat)
                if tile_id:
                    tiles.add(tile_id)
            
            # Si la géométrie est un polygone, échantillonner aussi les points du polygone
            if hasattr(geometry, 'coords'):
                try:
                    coords = geometry.coords
                    if isinstance(coords, (list, tuple)):
                        for coord in coords:
                            if isinstance(coord, (list, tuple)) and len(coord) >= 2:
                                lon, lat = coord[0], coord[1]
                                tile_id = self._lonlat_to_mgrs(lon, lat)
                                if tile_id:
                                    tiles.add(tile_id)
                except Exception:
                    pass
        
        except Exception as e:
            print(f"Erreur lors du calcul des tuiles MGRS: {e}")
        
        return tiles
    
    def grouper_parcelles_par_tuile(self, parcelles, annee):
        """
        Groupe les parcelles par tuile MGRS.
        
        Args:
            parcelles: Liste de TelepacParcelle
            annee: Année d'analyse
        
        Returns:
            Dictionnaire {tile_id: [liste des parcelles]}
        """
        parcelles_par_tuile = {}
        
        for parcelle in parcelles:
            if not parcelle.geometry:
                continue
            
            # Calculer les tuiles MGRS pour cette parcelle
            tiles = self._geometry_to_mgrs_tiles(parcelle.geometry)
            
            for tile_id in tiles:
                if tile_id not in parcelles_par_tuile:
                    parcelles_par_tuile[tile_id] = []
                parcelles_par_tuile[tile_id].append(parcelle)
        
        return parcelles_par_tuile
    
    def decouper_region_en_tuiles(self, zone_geometry, annee, parcelles=None):
        """
        Calcule les tuiles MGRS nécessaires pour une zone.
        
        Args:
            zone_geometry: GEOSGeometry de la zone
            annee: Année d'analyse
            parcelles: Liste optionnelle de parcelles (pour calculer plus précisément)
        
        Returns:
            Liste de dictionnaires avec les métadonnées des tuiles:
            [{'tile_id': '31TCJ', 'bbox': [minx, miny, maxx, maxy], 'dates': [date1, date2, ...]}, ...]
        """
        tiles_data = []
        
        # Si des parcelles sont fournies, utiliser leur géométrie pour calculer les tuiles
        if parcelles:
            parcelles_par_tuile = self.grouper_parcelles_par_tuile(parcelles, annee)
            tiles_set = set(parcelles_par_tuile.keys())
        else:
            # Sinon, utiliser la géométrie de la zone
            tiles_set = self._geometry_to_mgrs_tiles(zone_geometry)
        
        # Pour chaque tuile, calculer le bbox et lister les dates disponibles
        for tile_id in tiles_set:
            # Calculer le bbox approximatif de la tuile MGRS
            # Les tuiles MGRS Sentinel-2 font 110km x 110km
            # On doit trouver les coordonnées depuis le tile_id
            # Pour l'instant, on utilise le bbox de la zone/parcelles qui intersectent cette tuile
            bbox = None
            
            if parcelles:
                # Utiliser le bbox des parcelles dans cette tuile
                parcelles_tile = parcelles_par_tuile.get(tile_id, [])
                if parcelles_tile:
                    # Calculer l'union des bbox des parcelles
                    minx, miny, maxx, maxy = float('inf'), float('inf'), float('-inf'), float('-inf')
                    for parcelle in parcelles_tile:
                        if parcelle.geometry:
                            extent = parcelle.geometry.extent
                            minx = min(minx, extent[0])
                            miny = min(miny, extent[1])
                            maxx = max(maxx, extent[2])
                            maxy = max(maxy, extent[3])
                    
                    if minx != float('inf'):
                        bbox = [minx, miny, maxx, maxy]
            
            if not bbox:
                # Utiliser le bbox de la zone
                extent = zone_geometry.extent
                bbox = list(extent)
            
            # Lister les dates disponibles pour cette tuile
            # On utilise le service Sentinel pour lister les images
            date_debut = date(annee, 1, 1)
            date_fin = min(date(annee, 12, 31), date.today())
            
            # Créer une géométrie temporaire pour la tuile (bbox)
            from django.contrib.gis.geos import Polygon
            tile_geometry = Polygon.from_bbox(bbox)
            
            images = self.sentinel_service.lister_images_disponibles(
                tile_geometry,
                date_debut.strftime('%Y-%m-%d'),
                date_fin.strftime('%Y-%m-%d'),
                max_cloud_cover=100
            )
            
            # Extraire les dates uniques et les tile_id MGRS depuis les images
            dates_disponibles = []
            for img in images:
                img_date = img.get('date')
                img_tile_id = img.get('tile_id', '')
                
                # Vérifier que l'image correspond à cette tuile MGRS
                if img_tile_id and img_tile_id.startswith(tile_id[:5]):
                    if img_date and img_date not in dates_disponibles:
                        dates_disponibles.append(img_date)
            
            # Si aucune date trouvée via le catalog, utiliser une méthode alternative
            # (télécharger par périodes hebdomadaires)
            if not dates_disponibles:
                # Générer des dates par période hebdomadaire
                current_date = date_debut
                while current_date <= date_fin:
                    dates_disponibles.append(current_date)
                    current_date += timedelta(days=7)
            
            tiles_data.append({
                'tile_id': tile_id,
                'bbox': bbox,
                'dates': sorted(dates_disponibles),
                'parcelles': parcelles_par_tuile.get(tile_id, []) if parcelles else []
            })
        
        return tiles_data
    
    def telecharger_tuile_complete(self, tile_id, annee, resolution=10, bbox_override=None, dates_disponibles=None):
        """
        Télécharge une tuile MGRS complète avec toutes les bandes pour les dates spécifiées.
        
        Args:
            tile_id: Identifiant MGRS de la tuile (ex: '31TCJ')
            annee: Année d'analyse
            resolution: Résolution en mètres (10, 20, ou 60)
            bbox_override: Bbox personnalisé [minx, miny, maxx, maxy] (optionnel)
            dates_disponibles: Liste de dates à télécharger (optionnel, sinon télécharge toute l'année)
        
        Returns:
            Liste de dictionnaires avec les résultats:
            [{'date': date, 'tuile_path': '/path/to/file.tif', 'bbox': [...], 'size': (w, h)}, ...]
        """
        if not self.sentinel_service.is_configured:
            print(f"⚠ Sentinel Hub non configuré, impossible de télécharger la tuile {tile_id}")
            return []
        
        # Calculer le bbox de la tuile si non fourni
        if bbox_override:
            bbox_coords = bbox_override
        else:
            # Utiliser un bbox approximatif pour la tuile MGRS
            # Les tuiles MGRS Sentinel-2 font 110km x 110km
            # On doit calculer depuis le tile_id, mais pour l'instant on utilise une approximation
            print(f"⚠ Bbox non fourni pour la tuile {tile_id}, utilisation d'une approximation")
            # TODO: Implémenter le calcul précis du bbox depuis tile_id
            bbox_coords = None
        
        if not bbox_coords:
            print(f"❌ Impossible de déterminer le bbox pour la tuile {tile_id}")
            return []
        
        # Créer la géométrie depuis le bbox
        from django.contrib.gis.geos import Polygon
        tile_geometry = Polygon.from_bbox(bbox_coords)
        
        # Déterminer les dates à télécharger
        if dates_disponibles:
            dates_a_telecharger = dates_disponibles
        else:
            # Télécharger pour toute l'année (par périodes hebdomadaires)
            date_debut = date(annee, 1, 1)
            date_fin = min(date(annee, 12, 31), date.today())
            dates_a_telecharger = []
            current_date = date_debut
            while current_date <= date_fin:
                dates_a_telecharger.append(current_date)
                current_date += timedelta(days=7)
        
        # Créer le répertoire de sauvegarde
        save_dir = os.path.join(self._base_dir, tile_id, str(annee), f'{resolution}m')
        os.makedirs(save_dir, exist_ok=True)
        
        resultats = []
        
        # Télécharger pour chaque date
        for tile_date in dates_a_telecharger:
            # Normaliser la date
            if isinstance(tile_date, str):
                try:
                    tile_date = datetime.strptime(tile_date.split('T')[0], '%Y-%m-%d').date()
                except:
                    continue
            elif isinstance(tile_date, datetime):
                tile_date = tile_date.date()
            
            # Vérifier si la tuile existe déjà (réutilisation du cache)
            # Construire le chemin directement pour éviter l'import circulaire
            date_str = tile_date.strftime('%Y-%m-%d')
            pattern_10m = os.path.join(self._base_dir, tile_id, str(annee), '10m', f"toutes_bandes_*{date_str}*.tif")
            pattern_res = os.path.join(save_dir, f"toutes_bandes_{resolution}m_*{date_str}*.tif")
            
            import glob
            existing_tiffs = glob.glob(pattern_10m) + glob.glob(pattern_res)
            # Trier par date de modification (plus récent en premier)
            if existing_tiffs:
                existing_tiffs.sort(key=os.path.getmtime, reverse=True)
            existing_path = existing_tiffs[0] if existing_tiffs else None
            
            if existing_path and os.path.exists(existing_path):
                print(f"✅ Tuile {tile_id} pour {tile_date} existe déjà (réutilisation): {existing_path}")
                # Lire les métadonnées depuis le fichier existant
                try:
                    import rasterio
                    with rasterio.open(existing_path) as src:
                        bbox_from_file = list(src.bounds)  # [minx, miny, maxx, maxy]
                        size_from_file = (src.width, src.height)
                    
                    resultats.append({
                        'date': tile_date,
                        'tuile_path': existing_path,
                        'bbox': bbox_from_file,
                        'size': size_from_file
                    })
                    continue
                except Exception as e:
                    print(f"⚠ Erreur lors de la lecture de la tuile existante: {e}")
                    # Si la tuile existe mais est corrompue, la télécharger à nouveau
                    print(f"⚠ Téléchargement de la tuile {tile_id} pour {tile_date} (fichier existant corrompu)")
            
            # Télécharger la tuile avec toutes les bandes
            date_debut_str = tile_date.strftime('%Y-%m-%d')
            date_fin_str = tile_date.strftime('%Y-%m-%d')
            
            # Utiliser une fenêtre de ±1 jour pour le téléchargement
            date_debut_dl = (tile_date - timedelta(days=1)).strftime('%Y-%m-%d')
            date_fin_dl = (tile_date + timedelta(days=1)).strftime('%Y-%m-%d')
            
            # Nom du fichier
            filename = f"toutes_bandes_{resolution}m_{date_debut_str}_{date_fin_str}_{tile_id}.tif"
            save_path = os.path.join(save_dir, filename)
            
            print(f"📥 Téléchargement de la tuile {tile_id} pour {tile_date}...")
            
            # Télécharger toutes les bandes
            resultats_bandes = self.sentinel_service.telecharger_toutes_bandes_sentinel(
                tile_geometry,
                date_debut_dl,
                date_fin_dl,
                resolution=resolution,
                save_dir=save_dir
            )
            
            # Si des bandes ont été téléchargées, créer un fichier TIFF multi-bandes
            if resultats_bandes:
                try:
                    import rasterio
                    from rasterio.transform import from_bounds
                    
                    # Trouver la première bande pour obtenir les dimensions
                    first_bande = resultats_bandes[0]
                    bbox_bande = first_bande.get('bbox')
                    size_bande = first_bande.get('size', (0, 0))
                    
                    if not bbox_bande or not size_bande:
                        print(f"⚠ Métadonnées incomplètes pour la tuile {tile_id}")
                        continue
                    
                    width, height = size_bande
                    minx, miny, maxx, maxy = bbox_bande
                    
                    # Créer le transform
                    transform = from_bounds(minx, miny, maxx, maxy, width, height)
                    
                    # Lire toutes les bandes et les combiner
                    bandes_data = []
                    bandes_noms = []
                    
                    for resultat_bande in resultats_bandes:
                        bande_nom = resultat_bande.get('bande')
                        bande_path = resultat_bande.get('file_path')
                        
                        if not bande_path or not os.path.exists(bande_path):
                            continue
                        
                        try:
                            with rasterio.open(bande_path) as src:
                                band_data = src.read(1)  # Lire la première bande
                                bandes_data.append(band_data)
                                bandes_noms.append(bande_nom)
                        except Exception as e:
                            print(f"⚠ Erreur lors de la lecture de la bande {bande_nom}: {e}")
                            continue
                    
                    if not bandes_data:
                        print(f"⚠ Aucune bande valide pour la tuile {tile_id}")
                        continue
                    
                    # Écrire le fichier TIFF multi-bandes
                    with rasterio.open(
                        save_path,
                        'w',
                        driver='GTiff',
                        height=height,
                        width=width,
                        count=len(bandes_data),
                        dtype=bandes_data[0].dtype,
                        crs='EPSG:4326',
                        transform=transform,
                        compress='lzw'
                    ) as dst:
                        for idx, (band_data, bande_nom) in enumerate(zip(bandes_data, bandes_noms), 1):
                            dst.write(band_data, idx)
                            dst.set_band_description(idx, f"{bande_nom} - {date_debut_str}")
                    
                    print(f"✅ Tuile {tile_id} téléchargée et sauvegardée: {save_path}")
                    
                    resultats.append({
                        'date': tile_date,
                        'tuile_path': save_path,
                        'bbox': bbox_bande,
                        'size': size_bande
                    })
                    
                except Exception as e:
                    print(f"❌ Erreur lors de la création de la tuile TIFF: {e}")
                    import traceback
                    traceback.print_exc()
        
        return resultats


class CultureIdentificationService:
    """Service pour identifier les cultures à partir des données satellites"""
    
    def __init__(self):
        self.sentinel_service = SentinelHubService()
        self.telepac_service = TelepacService()
        self.tile_download_service = TileDownloadService()
        # Service de prédiction ML (chargé à la demande)
        self._ml_predictor = None

    def analyser_zone(self, zone, annee, force=False, utiliser_api=True):
        """Analyse une zone : trouve les parcelles et les analyse"""
        # IMPORTANT: Télécharger d'abord le RPG pour avoir les borders avant de lancer le téléchargement des tuiles
        if utiliser_api:
            # Enregistrer les parcelles trouvées dans la base de données (télécharge le RPG)
            self.telepac_service.enregistrer_parcelles_zone(zone, [annee], forcer_mise_a_jour=False)
        
        # Trouver les parcelles dans la zone
        parcelles_trouvees = self.telepac_service.chercher_parcelles(zone, annee, utiliser_api=utiliser_api)
        
        analyses = []
        
        # Si des parcelles sont trouvées, on suit le chemin classique
        if parcelles_trouvees:
            # OPTIMISATION: Pré-télécharger toutes les tuiles MGRS nécessaires pour toutes les parcelles
            # Cela réduit les appels Sentinel Hub de N (nombre de parcelles) à M (nombre de tuiles uniques)
            parcelles_db = []
            for parcelle_data in parcelles_trouvees:
                code_parcelle = parcelle_data['code_parcelle']
                annee_parcelle = parcelle_data.get('annee', annee)
                
                try:
                    parcelle = TelepacParcelle.objects.get(
                        code_parcelle=code_parcelle,
                        annee=annee_parcelle
                    )
                    parcelles_db.append(parcelle)
                except TelepacParcelle.DoesNotExist:
                    continue
            
            # Si plusieurs parcelles, utiliser l'approche optimisée par tuiles
            if len(parcelles_db) > 1:
                print(f"📦 Optimisation: Pré-téléchargement des tuiles MGRS pour {len(parcelles_db)} parcelles")
                try:
                    # Calculer les tuiles MGRS nécessaires pour toutes les parcelles
                    tiles_data = self.tile_download_service.decouper_region_en_tuiles(
                        zone.geometry,
                        annee,
                        parcelles=parcelles_db
                    )
                    
                    # Grouper les parcelles par tuile pour éviter les téléchargements redondants
                    parcelles_par_tuile = self.tile_download_service.grouper_parcelles_par_tuile(parcelles_db, annee)
                    
                    print(f"📦 {len(tiles_data)} tuile(s) MGRS unique(s) nécessaires pour {len(parcelles_db)} parcelle(s)")
                    
                    # Télécharger les tuiles manquantes (une fois par tuile, pas par parcelle)
                    for tile_data in tiles_data:
                        tile_id = tile_data.get('tile_id')
                        bbox = tile_data.get('bbox')
                        dates_disponibles = tile_data.get('dates', [])
                        
                        if not tile_id or not bbox:
                            continue
                        
                        # Vérifier quelles dates sont déjà téléchargées
                        dates_a_telecharger = []
                        for tile_date in dates_disponibles:
                            # Vérifier si la tuile existe déjà
                            from .services_tiles import TileService
                            tile_service = TileService()
                            tuile_path = tile_service.get_tile_path(tile_id, annee, tile_date, resolution=10)
                            if not tuile_path or not os.path.exists(tuile_path):
                                dates_a_telecharger.append(tile_date)
                        
                        # Télécharger uniquement les dates manquantes
                        if dates_a_telecharger:
                            print(f"📥 Téléchargement de {len(dates_a_telecharger)} date(s) pour la tuile {tile_id}")
                            self.tile_download_service.telecharger_tuile_complete(
                                tile_id,
                                annee,
                                resolution=10,
                                bbox_override=bbox,
                                dates_disponibles=dates_a_telecharger
                            )
                        else:
                            print(f"✅ Tuile {tile_id} déjà téléchargée pour toutes les dates")
                    
                    print(f"✅ Pré-téléchargement des tuiles terminé")
                except Exception as e:
                    print(f"⚠ Erreur lors du pré-téléchargement des tuiles: {e}")
                    import traceback
                    traceback.print_exc()
                    print(f"⚠ Continuation avec l'analyse parcelle par parcelle (fallback)")
            
            # Analyser chaque parcelle (les tuiles sont maintenant disponibles)
            for parcelle in parcelles_db:
                # Analyser la parcelle
                analyse = self.analyser_parcelle(parcelle, zone, annee, force)
                if analyse:
                    analyses.append(analyse)
            
            return analyses
        
        # Aucun RPG disponible pour l'année n : utiliser les parcelles n-1 et n pour prédire avec le ML
        analyses_ml = []
        
        # 1. Parcelles de l'année précédente (n-1) - prédire pour l'année n
        parcelles_n1 = TelepacParcelle.objects.filter(
            annee=annee - 1,
            geometry__intersects=zone.geometry
        )
        
        for parcelle_n1 in parcelles_n1:
            # Créer/mettre à jour l'analyse pour l'année courante (n)
            analyse, _ = AnalyseCulture.objects.get_or_create(
                parcelle=parcelle_n1,
                annee=annee,
                defaults={'zone': zone}
            )
            # Pour les parcelles n-1, on utilise le ML pour prédire (la culture peut avoir changé)
            analyse.libelle_culture = None  # Sera prédit par le ML
            analyse.code_culture = None
            analyse.confiance = None
            # marquer probable
            donnees = analyse.donnees_sentinel or {}
            donnees['probable'] = True
            donnees['source_parcelle_annee'] = annee - 1
            donnees['prediction_ml_requise'] = True
            analyse.donnees_sentinel = donnees
            analyse.save()
            
            # Télécharger les bandes avec la géométrie de la parcelle n-1
            try:
                self.telecharger_bandes_analyse(analyse, resolution=10, geometry_override=parcelle_n1.geometry)
                
                # Si des bandes ont été téléchargées, utiliser le ML pour prédire la culture
                if analyse.bandes.count() >= 3:
                    try:
                        self.predire_culture_ml(analyse)
                        analyses_ml.append(analyse)
                    except Exception as e:
                        print(f"⚠️ Prédiction ML échouée pour analyse {analyse.id} (n-1): {e}")
                else:
                    print(f"⚠️ Pas assez de bandes pour prédiction ML (analyse {analyse.id}): {analyse.bandes.count()}")
            except Exception as e:
                print(f"⚠ Téléchargement des bandes (n-1) pour la parcelle {parcelle_n1.code_parcelle}: {e}")
        
        # Les analyses pour les parcelles n-1 vers année n ont été créées ci-dessus
        # Elles seront prédites avec le ML si elles ont assez de bandes
        if analyses_ml:
            return analyses_ml
        
        # Aucune parcelle trouvée : retourner une liste vide
        # On ne télécharge plus de tuiles avec la forme de la zone
        print(f"⚠️ Aucune parcelle trouvée pour la zone {zone.id} et l'année {annee}. Impossible d'analyser sans parcelles.")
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
                # Lancer le téléchargement via Celery
                from .tasks import telecharger_bandes_parcelle_5_ans_task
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

    def decouper_parcelle_depuis_tuile(self, parcelle, tuile_path, date_debut, date_fin, resolution=10):
        """
        Découpe une parcelle depuis une tuile MGRS téléchargée.
        
        Gère les cas où une parcelle chevauche plusieurs tuiles MGRS en découpant
        uniquement la partie de la parcelle qui intersecte cette tuile spécifique.
        
        Args:
            parcelle: TelepacParcelle
            tuile_path: Chemin vers le fichier TIFF de la tuile
            date_debut: Date de début
            date_fin: Date de fin
            resolution: Résolution en mètres
        
        Returns:
            Liste de dictionnaires avec les bandes découpées:
            [{'bande': 'B02', 'file_path': '/path/to/cropped.tif', 'bbox': [...], 'size': (w, h)}, ...]
        """
        if not parcelle or not parcelle.geometry:
            return []
        
        if not os.path.exists(tuile_path):
            print(f"⚠ Tuile introuvable: {tuile_path}")
            return []
        
        try:
            import rasterio
            from rasterio.mask import mask
            
            resultats_bandes = []
            
            with rasterio.open(tuile_path) as src:
                # Obtenir la géométrie de la parcelle dans le CRS de la tuile
                parcelle_geom = parcelle.geometry
                
                # Vérifier si la parcelle intersecte le bbox de la tuile
                tile_bounds = src.bounds
                tile_bbox = Polygon.from_bbox([
                    tile_bounds.left, tile_bounds.bottom,
                    tile_bounds.right, tile_bounds.top
                ])
                
                # Vérifier l'intersection
                if not parcelle_geom.intersects(tile_bbox):
                    print(f"⚠ Parcelle {parcelle.code_parcelle} n'intersecte pas la tuile {os.path.basename(tuile_path)}")
                    return []
                
                if src.crs:
                    # Transformer la géométrie si nécessaire
                    try:
                        target_srid = src.crs.to_epsg() if hasattr(src.crs, 'to_epsg') else 4326
                        if parcelle_geom.srid != target_srid:
                            parcelle_geom = parcelle_geom.transform(target_srid, clone=True)
                    except Exception as e:
                        print(f"⚠ Erreur lors de la transformation de la géométrie: {e}")
                
                # Convertir en GeoJSON pour rasterio
                # Gérer les MultiPolygon en extrayant tous les polygones
                geojson_geom = json.loads(parcelle_geom.geojson)
                
                # Si c'est un MultiPolygon, extraire tous les polygones
                geometries_to_mask = []
                if geojson_geom.get('type') == 'MultiPolygon':
                    for polygon_coords in geojson_geom.get('coordinates', []):
                        geometries_to_mask.append({
                            'type': 'Polygon',
                            'coordinates': polygon_coords
                        })
                else:
                    geometries_to_mask = [geojson_geom]
                
                # Découper toutes les bandes
                try:
                    out_image, out_transform = mask(src, geometries_to_mask, crop=True, all_touched=False)
                    
                    # Vérifier que le découpage a produit des données valides
                    if out_image is None or out_image.size == 0:
                        print(f"⚠ Découpage de la parcelle {parcelle.code_parcelle} depuis la tuile n'a produit aucune donnée")
                        return []
                except Exception as e:
                    print(f"⚠ Erreur lors du découpage: {e}")
                    import traceback
                    traceback.print_exc()
                    return []
                
                # Lire les descriptions des bandes depuis la tuile
                bandes_noms = []
                if src.descriptions:
                    for desc in src.descriptions:
                        if desc:
                            # Format: "B02 - 2025-01-01" ou juste "B02"
                            bande_nom = desc.split(' - ')[0].strip()
                            bandes_noms.append(bande_nom)
                
                # Si pas de descriptions, utiliser les indices de bandes
                if not bandes_noms:
                    # Ordre standard des bandes Sentinel-2
                    bandes_standard = ['B02', 'B03', 'B04', 'B08', 'B05', 'B06', 'B07', 'B08A', 'B11', 'B12', 'CLP', 'SCL']
                    bandes_noms = bandes_standard[:src.count]
                
                # Créer un fichier temporaire pour chaque bande découpée
                from django.conf import settings
                save_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel', str(date_debut.year))
                os.makedirs(save_dir, exist_ok=True)
                
                for band_idx in range(src.count):
                    bande_nom = bandes_noms[band_idx] if band_idx < len(bandes_noms) else f'BAND{band_idx+1}'
                    
                    # Extraire la bande
                    band_data = out_image[band_idx, :, :] if len(out_image.shape) == 3 else out_image
                    
                    # Calculer le bbox de la parcelle découpée
                    from rasterio.transform import xy
                    height, width = band_data.shape
                    minx, miny = xy(out_transform, 0, height)
                    maxx, maxy = xy(out_transform, width, 0)
                    bbox_parcelle = [minx, miny, maxx, maxy]
                    
                    # Sauvegarder la bande découpée
                    date_str = date_debut.strftime('%Y-%m-%d') if isinstance(date_debut, date) else str(date_debut)
                    filename = f"{bande_nom}_{resolution}m_{date_str}_{parcelle.code_parcelle}.tif"
                    bande_path = os.path.join(save_dir, filename)
                    
                    with rasterio.open(
                        bande_path,
                        'w',
                        driver='GTiff',
                        height=height,
                        width=width,
                        count=1,
                        dtype=band_data.dtype,
                        crs=src.crs,
                        transform=out_transform,
                        compress='lzw'
                    ) as dst:
                        dst.write(band_data, 1)
                        dst.set_band_description(1, bande_nom)
                    
                    resultats_bandes.append({
                        'bande': bande_nom,
                        'file_path': bande_path,
                        'bbox': bbox_parcelle,
                        'size': (width, height),
                        'resolution': resolution
                    })
            
            return resultats_bandes
            
        except Exception as e:
            print(f"❌ Erreur lors du découpage de la parcelle depuis la tuile: {e}")
            import traceback
            traceback.print_exc()
            return []
    
    def telecharger_bandes_analyse(self, analyse, periode=None, resolution=10, geometry_override=None, utiliser_tuiles_mgrs=True):
        """
        Télécharge toutes les bandes spectrales Sentinel Hub pour une analyse
        Récupère toutes les images disponibles pour l'année de l'analyse
        
        NOUVELLE APPROCHE: Utilise les tuiles MGRS pour optimiser les téléchargements.
        Si utiliser_tuiles_mgrs=True, essaie d'utiliser les tuiles MGRS existantes ou télécharge
        des tuiles complètes, puis découpe la parcelle depuis ces tuiles.
        
        Args:
            analyse: AnalyseCulture à traiter
            periode: Paramètre ignoré (conservé pour compatibilité)
            resolution: Résolution en mètres (10, 20, ou 60)
            geometry_override: Géométrie à utiliser pour le téléchargement (ex: parcelle n-1)
            utiliser_tuiles_mgrs: Si True, utilise l'approche optimisée par tuiles MGRS
        """
        parcelle = analyse.parcelle if hasattr(analyse, 'parcelle') else None
        
        # IMPORTANT: Utiliser TOUJOURS la géométrie de la parcelle pour le téléchargement
        # geometry_override peut être utilisé pour forcer une géométrie spécifique (ex: parcelle n-1)
        if geometry_override:
            geometry = geometry_override
        elif parcelle and parcelle.geometry:
            # Priorité 1: Géométrie de la parcelle
            geometry = parcelle.geometry
        else:
            # Pas de parcelle : impossible de télécharger (on ne télécharge plus avec la forme de la zone)
            print(f"⚠️ Impossible de télécharger les bandes pour l'analyse {analyse.id}: aucune parcelle disponible")
            return []
        
        # Pour le découpage, utiliser TOUJOURS la géométrie de la parcelle
        # Les tuiles doivent avoir la forme de la parcelle, pas de la zone
        if not parcelle or not parcelle.geometry:
            print(f"⚠️ Impossible de découper les tuiles: aucune géométrie de parcelle disponible pour l'analyse {analyse.id}")
            return []
        
        parcelle_geometry_for_clipping = parcelle.geometry
        
        # Log pour debug
        if parcelle and parcelle.geometry:
            print(f"✅ Utilisation de la géométrie de la parcelle {parcelle.code_parcelle} pour le téléchargement et le découpage")
        
        code_support = parcelle.code_parcelle if parcelle else f"parcelle_manquante_{analyse.id}"
        if geometry is None:
            print(f"⚠️ Impossible de télécharger les bandes: aucune géométrie disponible pour l'analyse {analyse.id if analyse else 'None'}")
            return []
        annee = analyse.annee
        
        # NOUVELLE APPROCHE: Utiliser les tuiles MGRS si activé
        if utiliser_tuiles_mgrs:
            try:
                # S'assurer que l'analyse est sauvegardée dans la DB avant de commencer
                if analyse.pk is None:
                    print(f"⚠ Analyse non sauvegardée, sauvegarde avant le téléchargement des tuiles")
                    analyse.save()
                else:
                    # Vérifier que l'analyse existe toujours dans la DB
                    try:
                        AnalyseCulture.objects.get(pk=analyse.pk)
                    except AnalyseCulture.DoesNotExist:
                        print(f"⚠ Analyse {analyse.pk} n'existe plus dans la DB, impossible de télécharger les bandes")
                        return []
                
                # Calculer les tuiles MGRS pour cette parcelle
                parcelles_par_tuile = self.tile_download_service.grouper_parcelles_par_tuile([parcelle], annee)
                
                if parcelles_par_tuile:
                    print(f"📦 Utilisation de l'approche tuiles MGRS pour la parcelle {parcelle.code_parcelle}")
                    print(f"📦 Parcelle couvre {len(parcelles_par_tuile)} tuile(s) MGRS: {list(parcelles_par_tuile.keys())}")
                    bandes_telechargees = []
                    
                    # Vérifier d'abord si des tuiles existent déjà qui couvrent la parcelle
                    from .services_tiles import TileService
                    tile_service = TileService()
                    
                    # Pour chaque tuile MGRS couvrant la parcelle
                    for tile_id, parcelles_tile in parcelles_par_tuile.items():
                        # Calculer le bbox de la tuile depuis les parcelles
                        bbox_tuile = None
                        if parcelles_tile:
                            minx, miny, maxx, maxy = float('inf'), float('inf'), float('-inf'), float('-inf')
                            for p in parcelles_tile:
                                if p.geometry:
                                    extent = p.geometry.extent
                                    minx = min(minx, extent[0])
                                    miny = min(miny, extent[1])
                                    maxx = max(maxx, extent[2])
                                    maxy = max(maxy, extent[3])
                            
                            if minx != float('inf'):
                                bbox_tuile = [minx, miny, maxx, maxy]
                        
                        if not bbox_tuile:
                            continue
                        
                        # Déterminer les dates à télécharger
                        date_debut_annee = date(annee, 1, 1)
                        date_fin_annee = min(date(annee, 12, 31), date.today())
                        
                        # Lister les images disponibles pour cette tuile
                        from django.contrib.gis.geos import Polygon
                        tile_geometry = Polygon.from_bbox(bbox_tuile)
                        images = self.sentinel_service.lister_images_disponibles(
                            tile_geometry,
                            date_debut_annee.strftime('%Y-%m-%d'),
                            date_fin_annee.strftime('%Y-%m-%d'),
                            max_cloud_cover=100
                        )
                        
                        dates_disponibles = [img.get('date') for img in images if img.get('date')]
                        if not dates_disponibles:
                            # Utiliser des périodes hebdomadaires
                            current_date = date_debut_annee
                            dates_disponibles = []
                            while current_date <= date_fin_annee:
                                dates_disponibles.append(current_date)
                                current_date += timedelta(days=7)
                        
                        # Vérifier quelles tuiles existent déjà
                        tuiles_existantes = []
                        dates_a_telecharger = []
                        
                        for tile_date in dates_disponibles:
                            # Convertir la date si nécessaire
                            if isinstance(tile_date, str):
                                try:
                                    tile_date = datetime.strptime(tile_date.split('T')[0], '%Y-%m-%d').date()
                                except:
                                    continue
                            elif isinstance(tile_date, datetime):
                                tile_date = tile_date.date()
                            
                            tuile_path = tile_service.get_tile_path(tile_id, annee, tile_date, resolution=resolution)
                            if tuile_path and os.path.exists(tuile_path):
                                # Utiliser le module os importé au niveau du fichier
                                tuiles_existantes.append({
                                    'date': tile_date,
                                    'tuile_path': tuile_path
                                })
                            else:
                                dates_a_telecharger.append(tile_date)
                        
                        # Réutiliser les tuiles existantes
                        for tuile_existante in tuiles_existantes:
                            tuile_path = tuile_existante['tuile_path']
                            tile_date = tuile_existante['date']
                            
                            print(f"✅ Réutilisation de la tuile existante {tile_id} pour {tile_date}")
                            
                            # Découper la parcelle depuis la tuile existante
                            bandes_decoupees = self.decouper_parcelle_depuis_tuile(
                                parcelle,
                                tuile_path,
                                tile_date,
                                tile_date,
                                resolution=resolution
                            )
                            
                            # Créer les enregistrements BandeSentinel
                            for resultat_bande in bandes_decoupees:
                                if resultat_bande.get('bande') == 'ALL':
                                    continue
                                
                                bande = self._creer_bande_sentinel(
                                    analyse, parcelle, resultat_bande, tile_date, tile_date, resolution,
                                    metadata_extra={
                                        'tile_id': tile_id,
                                        'source': 'tile_mgrs'
                                    },
                                    geometry=parcelle.geometry
                                )
                                if bande:
                                    bandes_telechargees.append(bande)
                        
                        # Télécharger uniquement les dates manquantes
                        if dates_a_telecharger:
                            print(f"📥 Téléchargement de {len(dates_a_telecharger)} date(s) manquante(s) pour la tuile {tile_id}")
                            tuiles_resultats = self.tile_download_service.telecharger_tuile_complete(
                                tile_id,
                                annee,
                                resolution=resolution,
                                bbox_override=bbox_tuile,
                                dates_disponibles=dates_a_telecharger
                            )
                            
                            # Découper la parcelle depuis chaque tuile téléchargée
                            for tuile_resultat in tuiles_resultats:
                                tuile_path = tuile_resultat.get('tuile_path')
                                tile_date = tuile_resultat.get('date')
                                
                                if not tuile_path or not os.path.exists(tuile_path):
                                    continue
                                
                                # Découper la parcelle depuis la tuile
                                bandes_decoupees = self.decouper_parcelle_depuis_tuile(
                                    parcelle,
                                    tuile_path,
                                    tile_date,
                                    tile_date,
                                    resolution=resolution
                                )
                                
                                # Créer les enregistrements BandeSentinel
                                for resultat_bande in bandes_decoupees:
                                    if resultat_bande.get('bande') == 'ALL':
                                        continue
                                    
                                    bande = self._creer_bande_sentinel(
                                        analyse, parcelle, resultat_bande, tile_date, tile_date, resolution,
                                        metadata_extra={
                                            'tile_id': tile_id,
                                            'source': 'tile_mgrs'
                                        },
                                        geometry=parcelle.geometry
                                    )
                                    if bande:
                                        bandes_telechargees.append(bande)
                    
                    # Générer les indices après avoir téléchargé les bandes
                    if bandes_telechargees:
                        dates_uniques = set()
                        for bande in bandes_telechargees:
                            dates_uniques.add((bande.date_debut, bande.date_fin))
                        
                        for date_deb, date_fin in dates_uniques:
                            self._generer_indices_pour_date(analyse, date_deb, date_fin, resolution)
                        
                        print(f"✅ {len(bandes_telechargees)} bande(s) téléchargée(s) depuis les tuiles MGRS")
                        return bandes_telechargees
                    else:
                        print(f"⚠ Aucune bande téléchargée depuis les tuiles MGRS, fallback vers l'ancienne méthode")
                else:
                    print(f"⚠ Impossible de calculer les tuiles MGRS, fallback vers l'ancienne méthode")
            except Exception as e:
                print(f"⚠ Erreur lors de l'utilisation des tuiles MGRS: {e}")
                import traceback
                traceback.print_exc()
                print(f"⚠ Fallback vers l'ancienne méthode de téléchargement")
        
        # ANCIENNE MÉTHODE (fallback): Téléchargement direct par parcelle
        print(f"📥 Utilisation de l'ancienne méthode de téléchargement pour la parcelle {parcelle.code_parcelle}")
        
        # Définir la période pour l'année, plafonnée à aujourd'hui pour couvrir jusqu'à la date courante
        date_debut_annee = date(annee, 1, 1)
        from datetime import date as _today_date
        date_fin_theorique = date(annee, 12, 31)
        # Ne pas dépasser aujourd'hui si on est sur l'année en cours
        date_fin_annee = min(date_fin_theorique, _today_date.today())
        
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
        # os est déjà importé au niveau du module, pas besoin de réimporter
        from django.conf import settings
        
        # Si aucune image trouvée via le catalog, utiliser une méthode alternative
        # en téléchargeant par période courte (hebdomadaire) pour couvrir toute l'année
        if not images_disponibles:
            print(f"Aucune image trouvée via le catalog, utilisation de la méthode alternative par périodes hebdomadaires")
            # Générer les périodes hebdomadaires et les parcourir du plus récent au plus ancien
            periodes = list(reversed(self._generer_periodes_hebdomadaires(annee)))
            
            for idx, (date_debut, date_fin) in enumerate(periodes):
                date_debut_date = date_debut.date() if isinstance(date_debut, datetime) else date_debut
                date_fin_date = date_fin.date() if isinstance(date_fin, datetime) else date_fin
                
                # Ajouter un délai entre les téléchargements pour éviter les rate limits
                # (sauf pour le premier)
                if idx > 0:
                    delay = 0.1  # Délai de base de 0.1 secondes entre chaque téléchargement
                    print(f"Attente de {delay}s avant le téléchargement de la période suivante...")
                    time.sleep(delay)
                
                # Télécharger toutes les bandes pour cette période
                # Nouvelle structure : bandes_sentinel/{annee}/
                save_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel', str(annee))
                os.makedirs(save_dir, exist_ok=True)
                
                resultats_bandes = self.sentinel_service.telecharger_toutes_bandes_sentinel(
                    geometry,
                    date_debut_date.strftime('%Y-%m-%d'),
                    date_fin_date.strftime('%Y-%m-%d'),
                    resolution=resolution,
                    save_dir=save_dir,
                    parcelle_geometry=parcelle_geometry_for_clipping
                )
                
                # Créer un enregistrement pour chaque bande
                bandes_telechargees_iteration = []  # Bandes téléchargées dans cette itération uniquement
                for resultat_bande in resultats_bandes:
                    if resultat_bande['bande'] == 'ALL':
                        continue
                    
                    bande = self._creer_bande_sentinel(
                        analyse, parcelle, resultat_bande, date_debut_date, date_fin_date, resolution,
                        metadata_extra={
                            'cloud_ratio': resultat_bande.get('cloud_ratio'),
                            'cloud_ratio_clp': resultat_bande.get('cloud_ratio_clp'),
                            'cloud_ratio_scl': resultat_bande.get('cloud_ratio_scl')
                        },
                        geometry=geometry
                    )
                    if bande:
                        bandes_telechargees.append(bande)
                        bandes_telechargees_iteration.append(bande)
                
                # Générer les indices UNIQUEMENT après avoir téléchargé les bandes de cette itération
                # Utiliser uniquement les bandes téléchargées dans cette itération
                if bandes_telechargees_iteration:
                    # Collecter les dates uniques des bandes téléchargées dans cette itération
                    dates_avec_bandes = set()
                    for bande in bandes_telechargees_iteration:
                        dates_avec_bandes.add((bande.date_debut, bande.date_fin))
                    
                    # Générer les indices pour chaque date unique avec des bandes
                    for date_deb, date_fin in dates_avec_bandes:
                        self._generer_indices_pour_date(analyse, date_deb, date_fin, resolution)
        else:
            # Télécharger pour chaque image disponible
            print(f"Téléchargement des bandes pour {len(images_disponibles)} image(s) disponible(s)")
            
            # Nouvelle structure : bandes_sentinel/{annee}/
            save_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel', str(annee))
            os.makedirs(save_dir, exist_ok=True)
            
            for idx, image_info in enumerate(images_disponibles):
                image_date = image_info['date']
                
                # Ajouter un délai entre les téléchargements pour éviter les rate limits
                # (sauf pour le premier)
                if idx > 0:
                    delay = 0.1  # Délai de base de 2 secondes entre chaque téléchargement
                    print(f"Attente de {delay}s avant le téléchargement suivant...")
                    time.sleep(delay)
                
                # Utiliser une fenêtre de ±1 jour autour de la date de l'image pour le téléchargement
                date_debut_image = image_date - timedelta(days=1)
                date_fin_image = image_date + timedelta(days=1)
                
                # Télécharger toutes les bandes pour cette image
                resultats_bandes = self.sentinel_service.telecharger_toutes_bandes_sentinel(
                    geometry,
                    date_debut_image.strftime('%Y-%m-%d'),
                    date_fin_image.strftime('%Y-%m-%d'),
                    resolution=resolution,
                    save_dir=save_dir,
                    parcelle_geometry=parcelle_geometry_for_clipping
                )
                
                # Créer un enregistrement pour chaque bande avec la date exacte de l'image
                bandes_telechargees_iteration = []  # Bandes téléchargées dans cette itération uniquement
                for resultat_bande in resultats_bandes:
                    if resultat_bande['bande'] == 'ALL':
                        continue
                    
                    bande = self._creer_bande_sentinel(
                        analyse, parcelle, resultat_bande, image_date, image_date, resolution,
                        metadata_extra={
                            'cloud_cover': image_info.get('cloud_cover'),
                            'tile_id': image_info.get('tile_id'),
                            'item_id': image_info.get('item_id'),
                            'cloud_ratio': resultat_bande.get('cloud_ratio'),
                            'cloud_ratio_clp': resultat_bande.get('cloud_ratio_clp'),
                            'cloud_ratio_scl': resultat_bande.get('cloud_ratio_scl')
                        },
                        geometry=geometry
                    )
                    if bande:
                        bandes_telechargees.append(bande)
                        bandes_telechargees_iteration.append(bande)
                
                # Générer les indices UNIQUEMENT après avoir téléchargé les bandes de cette itération
                # Utiliser uniquement les bandes téléchargées dans cette itération
                if bandes_telechargees_iteration:
                    # Convertir datetime en date si nécessaire
                    image_date_date = image_date.date() if isinstance(image_date, datetime) else image_date
                    
                    # Vérifier que des bandes existent réellement pour cette date dans cette itération
                    bandes_pour_date = [b for b in bandes_telechargees_iteration 
                                       if b.date_debut == image_date_date and b.date_fin == image_date_date]
                    
                    if bandes_pour_date:
                        self._generer_indices_pour_date(analyse, image_date_date, image_date_date, resolution)
        
        print(f"Total: {len(bandes_telechargees)} bande(s) téléchargée(s) et référencée(s) dans la DB")
        
        return bandes_telechargees
    
    def _creer_bande_sentinel(self, analyse, parcelle, resultat_bande, date_debut, date_fin, resolution, metadata_extra=None, geometry=None):
        """
        Crée ou met à jour un enregistrement BandeSentinel dans la DB
        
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
            # Vérifier que l'analyse existe et est sauvegardée dans la DB
            if not analyse:
                print(f"⚠ Analyse manquante, impossible de créer la bande")
                return None
            
            # S'assurer que l'analyse est sauvegardée dans la DB
            if analyse.pk is None:
                print(f"⚠ Analyse non sauvegardée, sauvegarde avant de créer la bande")
                analyse.save()
            
            # Vérifier que l'analyse existe toujours dans la DB (peut avoir été supprimée)
            try:
                AnalyseCulture.objects.get(pk=analyse.pk)
            except AnalyseCulture.DoesNotExist:
                print(f"⚠ Analyse {analyse.pk} n'existe plus dans la DB, impossible de créer la bande")
                return None
            
            nom_bande = resultat_bande['bande']
            
            # Convertir datetime en date si nécessaire
            date_debut_date = date_debut.date() if isinstance(date_debut, datetime) else date_debut
            date_fin_date = date_fin.date() if isinstance(date_fin, datetime) else date_fin
            
            # Vérifier si la bande existe déjà
            bande, created = BandeSentinel.objects.get_or_create(
                analyse=analyse,
                date_debut=date_debut_date,
                date_fin=date_fin_date,
                nom_bande=nom_bande,
                resolution=resolution
            )
            
            if not created and bande.fichier:
                # Bande déjà téléchargée
                return bande
            
            # Sauvegarder le fichier dans le modèle
            import os
            from django.core.files import File
            file_path = resultat_bande['file_path']
            # Convertir en chaîne si c'est un Path object
            if hasattr(file_path, '__str__'):
                file_path = str(file_path)
            nom_fichier = os.path.basename(file_path)
            
            # Calculer le chemin relatif depuis MEDIA_ROOT pour correspondre à la nouvelle structure
            # Pour les TIFF multi-bandes, tous les objets BandeSentinel pointent vers le même fichier
            # Structure : {annee}/nom_fichier (sans le préfixe bandes_sentinel/ car upload_to l'ajoute)
            media_root = str(settings.MEDIA_ROOT)
            is_tiff = file_path.lower().endswith(('.tif', '.tiff'))
            
            if file_path.startswith(media_root):
                # Extraire le chemin relatif (normalise les séparateurs de chemin)
                rel_path = os.path.relpath(file_path, media_root).replace(os.sep, '/')
                # Retirer le préfixe 'bandes_sentinel/' si présent car upload_to l'ajoute déjà
                if rel_path.startswith('bandes_sentinel/'):
                    rel_path = rel_path[len('bandes_sentinel/'):]
            else:
                # Si le chemin n'est pas dans MEDIA_ROOT, utiliser la structure par défaut
                annee_bande = date_debut_date.year
                # Pour les TIFF, ne pas mettre dans un sous-dossier de bande
                rel_path = f'{annee_bande}/{nom_fichier}'
            
            # Pour les TIFF multi-bandes, s'assurer que tous les objets utilisent le même nom de fichier
            # Django FileField peut ajouter un suffixe aléatoire, donc on force le nom exact
            # Sauvegarder avec le chemin relatif complet
            with open(file_path, 'rb') as f:
                # Pour les TIFF, utiliser directement le nom du fichier sans sous-dossier de bande
                # Cela garantit que tous les objets BandeSentinel pointent vers le même fichier TIFF
                if is_tiff:
                    # Pour les TIFF, utiliser le chemin exact sans sous-dossier de bande
                    # Exemple: 2025/toutes_bandes_10m_2025-12-14_2025-12-16.tif
                    bande.fichier.save(rel_path, File(f), save=False)
                else:
                    # Pour les PNG (rétrocompatibilité), utiliser la structure avec sous-dossier de bande
                    annee_bande = date_debut_date.year
                    rel_path_png = f'{annee_bande}/{nom_bande}/{nom_fichier}'
                    bande.fichier.save(rel_path_png, File(f), save=False)
            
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
    
    def _charger_bandes_pour_date(self, analyse, date_debut, resolution):
        """
        Charge toutes les bandes disponibles pour une date donnée depuis les fichiers
        Redimensionne les bandes 20m à la taille des bandes 10m pour le calcul des indices
        
        Args:
            analyse: AnalyseCulture
            date_debut: Date de début
            resolution: Résolution en mètres (utilisée pour filtrer, mais on charge toutes les résolutions)
        
        Returns:
            Dictionnaire avec les bandes chargées (clés: B02, B03, etc., valeurs: arrays numpy)
        """
        from PIL import Image
        import numpy as np
        
        # Charger toutes les bandes pour cette date (toutes résolutions)
        # Chercher les bandes où la date_debut est dans la plage de dates de la bande
        # ou où la date_debut de la bande correspond à la date demandée
        bandes_dict = {}
        bandes_par_resolution = {}
        bandes = BandeSentinel.objects.filter(
            analyse=analyse
        ).filter(
            Q(date_debut=date_debut) | 
            Q(date_debut__lte=date_debut, date_fin__gte=date_debut)
        ).order_by('resolution', 'nom_bande')
        
        # Charger toutes les bandes et les grouper par résolution
        for bande in bandes:
            if not bande.fichier:
                continue
            
            try:
                file_path = bande.fichier.path if hasattr(bande.fichier, 'path') else None
                if not file_path or not os.path.exists(file_path):
                    continue
                
                # Déterminer si c'est un TIFF ou PNG
                is_tiff = file_path.lower().endswith(('.tif', '.tiff'))
                
                if is_tiff:
                    # Charger depuis TIFF multi-bandes avec rasterio
                    import rasterio
                    with rasterio.open(file_path) as src:
                        # Trouver l'index de la bande par son nom
                        band_idx = None
                        
                        # Méthode 1: Chercher par description
                        if src.descriptions:
                            for i in range(1, src.count + 1):
                                desc = src.descriptions[i - 1]
                                if desc:
                                    # Le format est "B02 - Blue" ou juste "B02"
                                    band_name_from_desc = desc.split(' - ')[0].strip()
                                    if band_name_from_desc == bande.nom_bande:
                                        band_idx = i - 1
                                        break
                        
                        # Méthode 2: Si pas trouvé, chercher dans l'ordre standard
                        if band_idx is None:
                            band_order = ['B01', 'B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B09', 'B10', 'B11', 'B12', 'CLP', 'SCL']
                            try:
                                band_idx = band_order.index(bande.nom_bande)
                                if band_idx >= src.count:
                                    band_idx = None
                            except ValueError:
                                band_idx = None
                        
                        if band_idx is None or band_idx >= src.count:
                            print(f"⚠️ Impossible de trouver la bande {bande.nom_bande} dans le TIFF {file_path} (nombre de bandes: {src.count})")
                            continue
                        
                        # Lire la bande
                        band_data = src.read(band_idx + 1)
                        
                        # Si c'est un array 3D, prendre la première couche
                        if len(band_data.shape) == 3:
                            band_data = band_data[0]
                        
                        # Les données TIFF sont en réflectance brute (0-1)
                        img_array = band_data.astype(np.float32)
                        
                        # Clamp entre 0 et 1 pour la réflectance
                        img_array = np.clip(img_array, 0.0, 1.0)
                else:
                    # Charger depuis PNG (rétrocompatibilité)
                    img = Image.open(file_path)
                    if img.mode != 'L':
                        img = img.convert('L')
                    
                    # Convertir en array numpy
                    # Les fichiers PNG sont normalisés 0-255 avec un gain de 3.0 appliqué
                    # Pour reconvertir en réflectance: diviser par 255 puis par le gain
                    img_array = np.array(img, dtype=np.float32)
                    
                    # Les fichiers PNG sont sauvegardés avec: normalized = clip(reflectance * gain * 255, 0, 255)
                    # Donc: reflectance ≈ normalized / (gain * 255)
                    # Gain utilisé lors de la sauvegarde: 3.0
                    gain = 3.0
                    img_array = img_array / (gain * 255.0)
                    
                    # Clamp entre 0 et 1 pour la réflectance
                    img_array = np.clip(img_array, 0.0, 1.0)
                
                # Grouper par résolution
                if bande.resolution not in bandes_par_resolution:
                    bandes_par_resolution[bande.resolution] = {}
                bandes_par_resolution[bande.resolution][bande.nom_bande] = img_array
                
            except Exception as e:
                print(f"⚠️ Erreur lors du chargement de la bande {bande.nom_bande}: {e}")
                import traceback
                traceback.print_exc()
                continue
        
        # Déterminer la taille de référence (celle des bandes 10m)
        reference_shape = None
        if 10 in bandes_par_resolution and bandes_par_resolution[10]:
            # Prendre la première bande 10m comme référence
            first_10m_bande = next(iter(bandes_par_resolution[10].values()))
            reference_shape = first_10m_bande.shape
            print(f"📐 Taille de référence (10m): {reference_shape}")
        
        # Si pas de bande 10m, utiliser la plus grande résolution disponible
        if reference_shape is None:
            if bandes_par_resolution:
                max_res = max(bandes_par_resolution.keys())
                first_bande = next(iter(bandes_par_resolution[max_res].values()))
                reference_shape = first_bande.shape
                print(f"📐 Taille de référence ({max_res}m): {reference_shape}")
        
        # Redimensionner toutes les bandes à la taille de référence
        for res, bandes_res in bandes_par_resolution.items():
            for nom_bande, img_array in bandes_res.items():
                if reference_shape and img_array.shape != reference_shape:
                    # Redimensionner avec interpolation bilinéaire
                    img_pil = Image.fromarray((img_array * 255).astype(np.uint8), mode='L')
                    img_pil_resized = img_pil.resize((reference_shape[1], reference_shape[0]), Image.BILINEAR)
                    img_array_resized = np.array(img_pil_resized, dtype=np.float32) / 255.0
                    bandes_dict[nom_bande] = img_array_resized
                    print(f"🔄 Bande {nom_bande} ({res}m) redimensionnée de {img_array.shape} à {reference_shape}")
                else:
                    bandes_dict[nom_bande] = img_array
        
        return bandes_dict
    
    def _appliquer_masque_parcelle_indices(self, indices, bbox_coords, parcelle_geometry):
        """
        Applique le masque de la parcelle aux indices calculés (comme pour les bandes)
        
        Args:
            indices: Dictionnaire des indices calculés (clés: noms d'indices, valeurs: arrays numpy)
            bbox_coords: Coordonnées du bbox [minx, miny, maxx, maxy]
            parcelle_geometry: Géométrie de la parcelle (GEOSGeometry)
        
        Returns:
            Dictionnaire des indices avec le masque appliqué, ou None en cas d'erreur
        """
        if not SHAPELY_AVAILABLE:
            print("⚠️ Shapely non disponible, impossible d'appliquer le masque aux indices")
            return indices
        
        try:
            from PIL import Image, ImageDraw
            import numpy as np
            
            if not indices:
                return indices
            
            # Récupérer les dimensions depuis le premier indice
            first_idx_name = next(iter(indices.keys()))
            first_idx_array = indices[first_idx_name]
            height, width = first_idx_array.shape
            
            minx, miny, maxx, maxy = bbox_coords
            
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
                # Récupérer les coordonnées du polygone extérieur
                exterior_coords = geom_shapely.exterior.coords
                pixel_coords = []
                
                for lon, lat in exterior_coords:
                    # Conversion de coordonnées géographiques vers pixels
                    x = int(((lon - minx) / (maxx - minx)) * width)
                    y = int(((maxy - lat) / (maxy - miny)) * height)
                    pixel_coords.append((x, y))
                
                # Dessiner le polygone rempli en blanc (visible)
                draw.polygon(pixel_coords, fill=255)  # 255 = visible (blanc)
                
                # Gérer les trous (interior rings)
                for interior in geom_shapely.interiors:
                    hole_coords = []
                    for lon, lat in interior.coords:
                        x = int(((lon - minx) / (maxx - minx)) * width)
                        y = int(((maxy - lat) / (maxy - miny)) * height)
                        hole_coords.append((x, y))
                    # Dessiner les trous en noir (masqué)
                    draw.polygon(hole_coords, fill=0)
            
            # Convertir le masque PIL en array numpy
            mask_array = np.array(mask_img, dtype=np.uint8)
            
            # Vérifier que le masque contient des pixels visibles
            mask_visible_count = np.sum(mask_array == 255)
            if mask_visible_count == 0:
                print(f"⚠️ Le masque ne contient aucun pixel visible pour les indices!")
                return indices  # Retourner les indices non masqués plutôt que None
            
            # Appliquer le masque à tous les indices
            indices_masques = {}
            for idx_name, idx_array in indices.items():
                if idx_array.shape != (height, width):
                    print(f"⚠️ L'indice {idx_name} a une forme incorrecte: {idx_array.shape}, attendu: {(height, width)} - ignoré")
                    continue
                
                # Appliquer le masque: pixels masqués = NaN
                idx_array_masque = idx_array.copy()
                idx_array_masque[mask_array == 0] = np.nan
                indices_masques[idx_name] = idx_array_masque
            
            print(f"✅ Masque appliqué aux indices: {mask_visible_count}/{height*width} pixels visibles ({100*mask_visible_count/(height*width):.1f}%)")
            # Retourner les indices masqués ET le masque pour la validation
            return indices_masques, mask_array
            
        except Exception as e:
            print(f"⚠️ Erreur lors de l'application du masque aux indices: {e}")
            import traceback
            traceback.print_exc()
            # Retourner les indices non masqués en cas d'erreur (sans masque)
            return indices
    
    def _sauvegarder_indices_tiff(self, indices, output_path, metadata=None, mask_array=None):
        """
        Sauvegarde les indices dans un fichier TIFF multi-bandes
        
        Args:
            indices: Dictionnaire avec les indices (clés: noms d'indices, valeurs: arrays numpy)
            output_path: Chemin du fichier TIFF de sortie
            metadata: Métadonnées à ajouter au TIFF
            mask_array: Masque de parcelle (255 = visible, 0 = masqué). Si fourni, les NaN sont comptés uniquement parmi les pixels visibles.
        """
        import rasterio
        from rasterio.transform import from_bounds
        
        if not indices:
            print("⚠️ Aucun indice à sauvegarder")
            return False
        
        # Filtrer les indices None et invalides
        indices_valides = {}
        for idx_name, idx_array in indices.items():
            if idx_array is None:
                continue
            if not isinstance(idx_array, np.ndarray):
                continue
            if len(idx_array.shape) != 2:
                print(f"⚠️ L'indice {idx_name} a une forme invalide: {idx_array.shape}")
                continue
            
            # Vérifier les valeurs invalides
            # Si on a un masque, compter les NaN uniquement parmi les pixels visibles
            if mask_array is not None and mask_array.shape == idx_array.shape:
                # Masque: 255 = visible, 0 = masqué
                visible_mask = (mask_array == 255)
                visible_pixels = idx_array[visible_mask]
                
                if len(visible_pixels) > 0:
                    nan_count = np.sum(np.isnan(visible_pixels))
                    inf_count = np.sum(np.isinf(visible_pixels))
                    total_visible_pixels = len(visible_pixels)
                    
                    # Si plus de 50% des pixels VISIBLES sont NaN ou inf, ignorer l'indice
                    if (nan_count + inf_count) > (total_visible_pixels * 0.5):
                        print(f"⚠️ L'indice {idx_name} contient trop de valeurs invalides parmi les pixels visibles (NaN: {nan_count}/{total_visible_pixels}, Inf: {inf_count}) - ignoré")
                        continue
                else:
                    # Aucun pixel visible, ignorer l'indice
                    print(f"⚠️ L'indice {idx_name} n'a aucun pixel visible - ignoré")
                    continue
            else:
                # Pas de masque, compter sur tous les pixels (comportement par défaut)
                nan_count = np.sum(np.isnan(idx_array))
                inf_count = np.sum(np.isinf(idx_array))
                total_pixels = idx_array.size
                
                # Si plus de 50% des pixels sont NaN ou inf, ignorer l'indice
                if (nan_count + inf_count) > (total_pixels * 0.5):
                    print(f"⚠️ L'indice {idx_name} contient trop de valeurs invalides (NaN: {nan_count}, Inf: {inf_count}) - ignoré")
                    continue
            
            # Vérifier que l'indice n'est pas entièrement à zéro (sauf si c'est normal pour certains indices)
            if np.all(idx_array == 0):
                print(f"⚠️ L'indice {idx_name} est entièrement à zéro - ignoré")
                continue
            
            # Remplacer les NaN et Inf par 0 pour éviter les problèmes dans QGIS
            idx_array_clean = idx_array.copy()
            idx_array_clean = np.where(np.isnan(idx_array_clean), 0, idx_array_clean)
            idx_array_clean = np.where(np.isinf(idx_array_clean), 0, idx_array_clean)
            
            indices_valides[idx_name] = idx_array_clean
        
        if not indices_valides:
            print("⚠️ Aucun indice valide à sauvegarder")
            return False
        
        # Trier les indices par nom pour avoir un ordre cohérent
        indices_names = sorted(indices_valides.keys())
        
        # Récupérer les dimensions depuis le premier indice valide
        first_idx = indices_valides[indices_names[0]]
        height, width = first_idx.shape
        
        # Vérifier que tous les indices ont la même taille
        indices_finaux = {}
        for idx_name in indices_names:
            idx_array = indices_valides[idx_name]
            if idx_array.shape != (height, width):
                print(f"⚠️ L'indice {idx_name} a une forme incorrecte: {idx_array.shape}, attendu: {(height, width)} - ignoré")
                continue
            indices_finaux[idx_name] = idx_array
        
        if not indices_finaux:
            print("⚠️ Aucun indice avec la bonne taille à sauvegarder")
            return False
        
        # Mettre à jour la liste des noms d'indices avec seulement les valides
        indices_names = sorted(indices_finaux.keys())
        
        print(f"💾 Sauvegarde de {len(indices_names)} indice(s) valide(s) dans le TIFF: {', '.join(indices_names[:10])}{'...' if len(indices_names) > 10 else ''}")
        
        # Créer le transform par défaut (sera mis à jour si metadata contient bbox)
        transform = from_bounds(0, 0, width, height, width, height)
        
        # Extraire le bbox depuis les métadonnées si disponible
        if metadata and 'bbox' in metadata:
            bbox = metadata['bbox']
            if bbox and len(bbox) == 4:
                minx, miny, maxx, maxy = bbox
                transform = from_bounds(minx, miny, maxx, maxy, width, height)
        
        # Créer le répertoire si nécessaire
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        
        try:
            with rasterio.open(
                output_path,
                'w',
                driver='GTiff',
                height=height,
                width=width,
                count=len(indices_names),
                dtype=rasterio.float32,
                crs='EPSG:4326',
                transform=transform,
                compress='lzw'
            ) as dst:
                for idx, idx_name in enumerate(indices_names):
                    idx_array = indices_finaux[idx_name]
                    
                    # Limiter les valeurs extrêmes pour éviter les problèmes dans QGIS
                    # Remplacer les valeurs infinies et très extrêmes
                    idx_array_clean = idx_array.copy()
                    idx_array_clean = np.where(np.isinf(idx_array_clean), 0, idx_array_clean)
                    
                    # Limiter les valeurs à une plage raisonnable pour éviter les problèmes d'affichage
                    # Pour la plupart des indices, une plage de -1000 à 1000 devrait suffire
                    # Sauf pour S2REP qui peut avoir des valeurs plus élevées
                    if idx_name == 'S2REP':
                        idx_array_clean = np.clip(idx_array_clean, 0, 2000)
                    else:
                        idx_array_clean = np.clip(idx_array_clean, -1000, 1000)
                    
                    dst.write(idx_array_clean.astype(np.float32), idx + 1)
                    dst.set_band_description(idx + 1, idx_name)
                    print(f"  ✅ Bande {idx + 1}/{len(indices_names)}: {idx_name} (shape: {idx_array_clean.shape}, range: [{idx_array_clean.min():.2f}, {idx_array_clean.max():.2f}])")
            
            print(f"✅ TIFF sauvegardé avec {len(indices_names)} bande(s) d'indices")
            return True
            
        except Exception as e:
            print(f"⚠️ Erreur lors de la sauvegarde des indices en TIFF: {e}")
            import traceback
            traceback.print_exc()
            return False
    
    def _generer_indices_pour_date(self, analyse, date_debut, date_fin, resolution):
        """
        Génère tous les indices phénologiques et agronomiques pour une date donnée
        
        Args:
            analyse: AnalyseCulture
            date_debut: Date de début
            date_fin: Date de fin
            resolution: Résolution en mètres
        
        Returns:
            IndiceSentinel créé ou None en cas d'erreur
        """
        try:
            # Importer le module de calcul des indices
            try:
                from ml.utils.agronomic_indices import calculate_all_indices
            except ImportError as e:
                print(f"⚠️ Erreur lors de l'import du module ml.utils.agronomic_indices: {e}")
                print(f"⚠️ Le module ml/utils/agronomic_indices.py doit exister dans le projet")
                print(f"⚠️ Vérifiez que le répertoire ml/utils/ existe et contient agronomic_indices.py")
                print(f"⚠️ Si vous utilisez Docker, vous devrez peut-être reconstruire l'image")
                return None
            
            # Vérifier si les indices existent déjà
            indice_existant = IndiceSentinel.objects.filter(
                analyse=analyse,
                date_debut=date_debut,
                date_fin=date_fin,
                resolution=resolution
            ).first()
            
            if indice_existant and indice_existant.fichier:
                # Les indices existent déjà
                return indice_existant
            
            # Charger les bandes pour cette période (date_debut à date_fin)
            # On peut utiliser date_debut pour chercher les bandes qui couvrent cette période
            bandes_dict = self._charger_bandes_pour_date(analyse, date_debut, resolution)
            
            if len(bandes_dict) < 2:
                print(f"⚠️ Pas assez de bandes pour calculer les indices (date: {date_debut}, bandes: {len(bandes_dict)})")
                return None
            
            # Calculer tous les indices
            print(f"🔢 Calcul des indices pour la date {date_debut}...")
            indices = calculate_all_indices(bandes_dict)
            
            if not indices:
                print(f"⚠️ Aucun indice calculé pour la date {date_debut}")
                return None
            
            print(f"✅ {len(indices)} indice(s) calculé(s): {', '.join(sorted(indices.keys())[:10])}{'...' if len(indices) > 10 else ''}")
            
            # Récupérer les métadonnées depuis une bande existante
            bande_exemple = BandeSentinel.objects.filter(
                analyse=analyse,
                date_debut=date_debut,
                resolution=resolution
            ).first()
            
            metadata = {}
            if bande_exemple and bande_exemple.metadata:
                metadata = bande_exemple.metadata.copy()
            
            # Ajouter la liste des indices dans les métadonnées
            metadata['indices'] = sorted(indices.keys())
            metadata['nombre_indices'] = len(indices)
            
            # Appliquer le masque de la parcelle aux indices (comme pour les bandes)
            parcelle = analyse.parcelle if hasattr(analyse, 'parcelle') else None
            mask_array = None
            if parcelle and parcelle.geometry and metadata.get('bbox'):
                print(f"✂️ Application du masque de la parcelle aux indices...")
                result = self._appliquer_masque_parcelle_indices(indices, metadata['bbox'], parcelle.geometry)
                if result is None:
                    print(f"⚠️ Échec de l'application du masque aux indices")
                    return None
                # Le résultat peut être soit (indices, mask) soit juste indices (rétrocompatibilité)
                if isinstance(result, tuple) and len(result) == 2:
                    indices, mask_array = result
                else:
                    indices = result
            
            # Préparer le chemin de sauvegarde
            # Nouvelle structure : indices_sentinel/{annee}/
            save_dir = os.path.join(settings.MEDIA_ROOT, 'indices_sentinel', str(analyse.annee))
            os.makedirs(save_dir, exist_ok=True)
            
            filename = f"indices_{resolution}m_{date_debut}_{date_fin}.tif"
            output_path = os.path.join(save_dir, filename)
            
            # Sauvegarder les indices en TIFF (passer le masque pour une validation correcte)
            if not self._sauvegarder_indices_tiff(indices, output_path, metadata, mask_array):
                print(f"⚠️ Échec de la sauvegarde des indices pour la date {date_debut}")
                return None
            
            # Créer ou mettre à jour l'enregistrement IndiceSentinel
            indice_sentinel, created = IndiceSentinel.objects.get_or_create(
                analyse=analyse,
                date_debut=date_debut,
                date_fin=date_fin,
                resolution=resolution,
                defaults={'metadata': metadata}
            )
            
            # Sauvegarder le fichier dans le modèle
            from django.core.files import File
            # Calculer le chemin relatif depuis MEDIA_ROOT pour correspondre à la nouvelle structure
            # Structure : {annee}/nom_fichier (sans le préfixe indices_sentinel/ car upload_to l'ajoute)
            # Convertir en chaîne si c'est un Path object
            output_path_str = str(output_path)
            media_root = str(settings.MEDIA_ROOT)
            if output_path_str.startswith(media_root):
                rel_path = os.path.relpath(output_path_str, media_root).replace(os.sep, '/')
                # Retirer le préfixe 'indices_sentinel/' si présent car upload_to l'ajoute déjà
                if rel_path.startswith('indices_sentinel/'):
                    rel_path = rel_path[len('indices_sentinel/'):]
            else:
                rel_path = f'{analyse.annee}/{filename}'
            
            with open(output_path_str, 'rb') as f:
                indice_sentinel.fichier.save(rel_path, File(f), save=False)
            
            indice_sentinel.metadata = metadata
            indice_sentinel.save()
            
            print(f"✅ Indices sauvegardés: {filename}")
            return indice_sentinel
            
        except Exception as e:
            print(f"⚠️ Erreur lors de la génération des indices pour la date {date_debut}: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def _generer_indices_pour_analyse(self, analyse):
        """
        Génère tous les indices phénologiques et agronomiques pour toutes les dates d'une analyse
        
        Args:
            analyse: AnalyseCulture
        """
        # Récupérer toutes les dates uniques avec des bandes
        bandes = BandeSentinel.objects.filter(analyse=analyse).values('date_debut', 'date_fin', 'resolution').distinct()
        
        if not bandes:
            print(f"⚠️ Aucune bande trouvée pour l'analyse {analyse.id}")
            return
        
        print(f"🔢 Génération des indices pour {len(bandes)} date(s)...")
        
        for bande_info in bandes:
            date_debut = bande_info['date_debut']
            date_fin = bande_info['date_fin']
            resolution = bande_info['resolution']
            
            self._generer_indices_pour_date(analyse, date_debut, date_fin, resolution)
        
        print(f"✅ Génération des indices terminée pour l'analyse {analyse.id}")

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

