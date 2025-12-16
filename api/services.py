from django.conf import settings
from .models import ZoneAnalyse, AnalyseCulture, TelepacParcelle, BandeSentinel
from .perf import PerfTracker
from .utils import get_years_window
import numpy as np
import requests
import json
import time
import warnings
import re
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor, as_completed
from math import isfinite, cos, radians, ceil
from datetime import datetime, timedelta, date
from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Polygon
import os
from threading import Lock
import hashlib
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


def _buffer_bbox_coords(coords, buffer_m=0.0):
    """
    Élargit un bbox WGS84 de coords [minx, miny, maxx, maxy] avec un buffer en mètres.
    Conversion approx: 1° lat ~ 111.32 km, 1° lon ~ 111.32 km * cos(lat).
    """
    if not coords or len(coords) != 4 or buffer_m <= 0:
        return coords
    minx, miny, maxx, maxy = coords
    lat_ref = (miny + maxy) / 2.0
    deg_per_m_lat = 1.0 / 111_320.0
    # éviter cos(90) -> 0
    deg_per_m_lon = 1.0 / (111_320.0 * max(cos(radians(lat_ref)), 0.1))
    delta_lat = buffer_m * deg_per_m_lat
    delta_lon = buffer_m * deg_per_m_lon
    return [
        minx - delta_lon,
        miny - delta_lat,
        maxx + delta_lon,
        maxy + delta_lat,
    ]


def _decouper_bbox_si_necessaire(bbox_coords, resolution, max_size=2500):
    """
    Découpe un bbox en plusieurs sous-bbox si les dimensions dépassent max_size.
    
    Args:
        bbox_coords: [minx, miny, maxx, maxy] en WGS84
        resolution: Résolution en mètres
        max_size: Taille maximale en pixels (défaut: 2500 pour Sentinel Hub)
    
    Returns:
        Liste de sous-bbox [[minx, miny, maxx, maxy], ...] à télécharger
    """
    if not SENTINELHUB_AVAILABLE:
        return [bbox_coords]
    
    try:
        # Créer un BBox temporaire pour calculer les dimensions
        temp_bbox = BBox(bbox=bbox_coords, crs=CRS.WGS84)
        width, height = bbox_to_dimensions(temp_bbox, resolution=resolution)
        
        # Si les dimensions sont OK, retourner le bbox original
        if width <= max_size and height <= max_size:
            return [bbox_coords]
        
        # Sinon, découper en plusieurs sous-bbox
        print(f"⚠️ Dimensions {width}x{height} dépassent la limite {max_size}x{max_size}, découpage en tuiles...")
        
        minx, miny, maxx, maxy = bbox_coords
        lat_ref = (miny + maxy) / 2.0
        
        # Calculer la taille d'un pixel en degrés
        deg_per_m_lat = 1.0 / 111_320.0
        deg_per_m_lon = 1.0 / (111_320.0 * max(cos(radians(lat_ref)), 0.1))
        
        # Taille d'un pixel à la résolution donnée
        pixel_size_lat = resolution * deg_per_m_lat
        pixel_size_lon = resolution * deg_per_m_lon
        
        # Taille d'un sous-bbox en degrés (max_size pixels)
        sub_bbox_size_lat = max_size * pixel_size_lat
        sub_bbox_size_lon = max_size * pixel_size_lon
        
        # Calculer le nombre de tuiles nécessaires
        bbox_width_deg = maxx - minx
        bbox_height_deg = maxy - miny
        
        num_tiles_x = int(ceil(bbox_width_deg / sub_bbox_size_lon))
        num_tiles_y = int(ceil(bbox_height_deg / sub_bbox_size_lat))
        
        print(f"   Découpage en {num_tiles_x}x{num_tiles_y} tuiles ({num_tiles_x * num_tiles_y} au total)")
        
        # Générer les sous-bbox
        sub_bboxes = []
        for i in range(num_tiles_x):
            for j in range(num_tiles_y):
                sub_minx = minx + i * sub_bbox_size_lon
                sub_maxx = min(minx + (i + 1) * sub_bbox_size_lon, maxx)
                sub_miny = miny + j * sub_bbox_size_lat
                sub_maxy = min(miny + (j + 1) * sub_bbox_size_lat, maxy)
                
                sub_bboxes.append([sub_minx, sub_miny, sub_maxx, sub_maxy])
        
        return sub_bboxes
        
    except Exception as e:
        print(f"⚠️ Erreur lors du découpage du bbox: {e}, utilisation du bbox original")
        return [bbox_coords]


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


# Rate limiter adaptatif global pour Sentinel Hub
class SentinelHubRateLimiter:
    """Rate limiter adaptatif pour Sentinel Hub avec asservissement (max 2s)"""
    
    def __init__(self):
        self.lock = Lock()
        self.base_delay = 0.1  # Délai de base entre requêtes (secondes) - départ agressif
        self.current_delay = 0.1
        self.max_delay = 2.0  # Maximum absolu de 2 secondes
        self.min_delay = 0.05  # Minimum pour éviter les requêtes trop rapides
        self.decay_rate = 0.9  # Facteur de décroissance (diminue de 10% quand ça fonctionne)
        self.increase_rate = 1.5  # Facteur d'augmentation (augmente de 50% en cas de rate limit)
        self.rate_limit_count = 0
        self.last_rate_limit_time = 0
        self.last_success_time = 0  # Temps du dernier succès sans rate limit
        self.consecutive_successes = 0  # Nombre de succès consécutifs
    
    def record_rate_limit(self):
        """Enregistre un rate limit et augmente le délai (max 2s)"""
        with self.lock:
            current_time = time.time()
            if current_time - self.last_rate_limit_time > 60:
                # Réinitialiser le compteur si plus d'une minute depuis le dernier rate limit
                self.rate_limit_count = 0
            else:
                self.rate_limit_count += 1
            
            self.last_rate_limit_time = current_time
            self.consecutive_successes = 0  # Réinitialiser les succès consécutifs
            
            # Augmenter le délai de manière modérée (max 2s)
            self.current_delay = min(self.current_delay * self.increase_rate, self.max_delay)
            print(f"📊 Rate limiter: {self.rate_limit_count} rate limit(s) détecté(s), délai ajusté à {self.current_delay:.2f}s")
    
    def record_success(self):
        """Enregistre un succès et diminue progressivement le délai si on est à la limite"""
        with self.lock:
            self.last_success_time = time.time()
            self.consecutive_successes += 1
            
            # Si on est proche du maximum (2s) et qu'on a plusieurs succès consécutifs, diminuer
            if self.current_delay >= self.max_delay * 0.8 and self.consecutive_successes >= 3:
                # On était à la limite et ça fonctionne, on peut diminuer
                old_delay = self.current_delay
                self.current_delay = max(self.current_delay * self.decay_rate, self.min_delay)
                if old_delay != self.current_delay:
                    print(f"📊 Rate limiter: succès consécutifs ({self.consecutive_successes}), délai diminué à {self.current_delay:.2f}s")
            # Si on est en dessous du max mais qu'on a eu des succès, diminuer progressivement
            elif self.current_delay > self.base_delay and self.consecutive_successes >= 5:
                old_delay = self.current_delay
                self.current_delay = max(self.current_delay * self.decay_rate, self.base_delay)
                if old_delay != self.current_delay:
                    print(f"📊 Rate limiter: délai progressivement diminué à {self.current_delay:.2f}s")
    
    def get_delay(self):
        """Retourne le délai actuel, avec décroissance automatique si pas de rate limit récent"""
        with self.lock:
            # Si pas de rate limit depuis un certain temps, diminuer progressivement le délai
            if self.rate_limit_count > 0:
                time_since_last = time.time() - self.last_rate_limit_time
                # Diminuer progressivement le délai si pas de rate limit depuis 10 secondes
                if time_since_last > 10:
                    old_delay = self.current_delay
                    self.current_delay = max(self.current_delay * self.decay_rate, self.base_delay)
                    if old_delay != self.current_delay and old_delay >= self.max_delay * 0.8:
                        print(f"📊 Rate limiter: pas de rate limit depuis {time_since_last:.0f}s, délai diminué à {self.current_delay:.2f}s")
                return min(self.current_delay, self.max_delay)
            else:
                # Réinitialiser si pas de rate limit depuis longtemps
                if time.time() - self.last_rate_limit_time > 300:
                    self.current_delay = self.base_delay
                return min(self.current_delay, self.max_delay)
    
    def reset(self):
        """Réinitialise le rate limiter"""
        with self.lock:
            self.current_delay = self.base_delay
            self.rate_limit_count = 0
            self.last_rate_limit_time = 0
            self.last_success_time = 0
            self.consecutive_successes = 0

# Instance globale du rate limiter
_sentinel_rate_limiter = SentinelHubRateLimiter()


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


def _normaliser_bande_adaptative(band_data, gain_default=3.0, target_max=240):
    """
    Normalise une bande de réflectance (0-1) vers 0-255 avec un gain adaptatif
    pour éviter la saturation.
    
    Args:
        band_data: Array numpy avec les données de réflectance (0-1)
        gain_default: Gain par défaut (défaut: 3.0)
        target_max: Valeur maximale cible après normalisation (défaut: 240, laisse une marge)
    
    Returns:
        Array numpy uint8 normalisé (0-255)
    """
    # Nettoyer les données (NaN, inf)
    band_data_clean = np.nan_to_num(
        band_data,
        nan=0.0,
        posinf=0.0,
        neginf=0.0,
        copy=False,
    )
    
    # Calculer la normalisation avec le gain par défaut
    normalized_raw = band_data_clean * gain_default * 255
    
    # Vérifier si toutes les valeurs sont saturées (>= 255)
    if np.all(normalized_raw >= 255):
        # Ajuster le gain pour éviter la saturation
        valid_mask = ~np.isnan(band_data) & (band_data >= 0)
        if np.any(valid_mask):
            max_refl = np.max(band_data_clean[valid_mask])
            if max_refl > 0:
                # Ajuster le gain pour que le max soit à target_max
                adaptive_gain = target_max / (max_refl * 255)
                normalized = np.clip(band_data_clean * adaptive_gain * 255, 0, 255).astype(np.uint8)
                return normalized
    
    # Si pas de saturation, utiliser la normalisation standard
    normalized = np.clip(normalized_raw, 0, 255).astype(np.uint8)
    
    # Vérifier si l'image normalisée a suffisamment de valeurs uniques
    unique_vals = len(np.unique(normalized))
    if unique_vals <= 2:
        # Essayer une normalisation linéaire simple sans gain
        valid_mask = ~np.isnan(band_data) & (band_data >= 0)
        if np.any(valid_mask):
            valid_data = band_data_clean[valid_mask]
            min_val = np.min(valid_data)
            max_val = np.max(valid_data)
            if max_val > min_val:
                # Normalisation linéaire: (val - min) / (max - min) * 255
                normalized = np.clip(
                    (band_data_clean - min_val) / (max_val - min_val + 1e-10) * 255,
                    0, 255
                ).astype(np.uint8)
    
    return normalized


def _executer_avec_retry(func, max_retries=5, initial_delay=None, max_delay=0.1, backoff_factor=1.5):
    """
    Exécute une fonction avec retry et backoff adaptatif en cas d'erreur de rate limit
    Délai maximum de 0.1 secondes avec asservissement pour rester à la limite
    
    Args:
        func: Fonction à exécuter (sans arguments)
        max_retries: Nombre maximum de tentatives (défaut: 5)
        initial_delay: Délai initial en secondes (défaut: 0.001 si non spécifié)
        max_delay: Délai maximum en secondes (défaut: 0.1 - jamais dépassé)
        backoff_factor: Facteur de multiplication pour le backoff (défaut: 1.5 - modéré)
    
    Returns:
        Résultat de la fonction ou None en cas d'échec
    """
    # Utiliser 0.001 comme délai initial si non spécifié
    if initial_delay is None:
        delay = 0.001
    else:
        delay = min(initial_delay, max_delay)  # Ne jamais dépasser max_delay
    
    for attempt in range(max_retries):
        try:
            # Filtrer temporairement les warnings de rate limit pour les capturer
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                result = func()
                
                # Enregistrer le succès pour l'asservissement
                _sentinel_rate_limiter.record_success()
                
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
                        _sentinel_rate_limiter.record_rate_limit()
                        break
                
                if rate_limit_hit:
                    if attempt < max_retries - 1:
                        # Augmenter le délai pour le prochain retry (max 0.1s)
                        delay = min(delay * backoff_factor, max_delay)
                        print(f"⚠ Rate limit détecté, attente de {delay:.3f}s avant retry {attempt + 1}/{max_retries}")
                        time.sleep(delay)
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
                _sentinel_rate_limiter.record_rate_limit()
                if attempt < max_retries - 1:
                    # Augmenter le délai pour le prochain retry (max 0.1s)
                    delay = min(delay * backoff_factor, max_delay)
                    print(f"⚠ Rate limit erreur détectée, attente de {delay:.3f}s avant retry {attempt + 1}/{max_retries}")
                    time.sleep(delay)
                    continue
                else:
                    print(f"⚠ Rate limit: nombre maximum de tentatives atteint")
                    return None
            else:
                # Autre erreur, la propager
                raise
    
    return None


# Cache global pour les images disponibles (par zone + année)
_images_cache = {}  # Clé: cache_key, Valeur: {'images': [...], 'tile_ids': set(...)}
_images_cache_by_tile = {}  # Clé: f"{tile_id}|{year}|{max_cloud_cover}", Valeur: images
_images_cache_lock = Lock()
_images_cache_max_size = 100  # Limiter la taille du cache


def _get_tile_id_from_bbox(bbox_coords):
    """
    Tente d'extraire le tile_id MGRS depuis les résultats d'une requête précédente
    ou utilise une approximation basée sur le centre du bbox.
    
    Args:
        bbox_coords: [minx, miny, maxx, maxy] en WGS84
    
    Returns:
        Tile ID MGRS approximatif ou None
    """
    if not bbox_coords or len(bbox_coords) < 4:
        return None
    
    # Calculer le centre du bbox
    center_lon = (bbox_coords[0] + bbox_coords[2]) / 2
    center_lat = (bbox_coords[1] + bbox_coords[3]) / 2
    
    # Approximation simple : les tuiles MGRS Sentinel-2 font ~110km x 110km
    # Zone UTM 31 (Europe de l'Ouest) : ~0.1 degré de longitude, ~0.1 degré de latitude
    # On arrondit à 0.1 degré pour regrouper les parcelles proches
    # Format approximatif: 31U + code de zone (E, F, etc.)
    
    # Pour l'instant, on utilise une grille arrondie basée sur le centre
    # Cela regroupera les parcelles dans un rayon de ~5km
    grid_size = 0.05  # ~5km à cette latitude
    rounded_lon = round(center_lon / grid_size) * grid_size
    rounded_lat = round(center_lat / grid_size) * grid_size
    
    return f"grid_{rounded_lon:.2f}_{rounded_lat:.2f}"


def _get_cache_key(geometry, start_date, end_date, max_cloud_cover, bbox_override=None):
    """
    Génère une clé de cache unique pour une requête d'images
    Utilise une grille arrondie pour regrouper les parcelles proches dans le même cache
    
    Args:
        geometry: Géométrie Django
        start_date: Date de début
        end_date: Date de fin
        max_cloud_cover: Couverture nuageuse max
        bbox_override: Bbox override optionnel
    
    Returns:
        Clé de cache (string)
    """
    # Extraire l'année de la période (on suppose que c'est pour une année)
    if isinstance(start_date, str):
        year = start_date[:4]
    elif isinstance(start_date, date):
        year = str(start_date.year)
    else:
        year = str(start_date.year) if hasattr(start_date, 'year') else 'unknown'
    
    # Obtenir le bbox
    bbox_coords = None
    if bbox_override:
        bbox_coords = bbox_override
    else:
        try:
            extent = geometry.extent if hasattr(geometry, 'extent') else None
            if extent and len(extent) >= 4:
                bbox_coords = list(extent)
        except:
            pass
    
    # Essayer d'utiliser une grille/tile_id pour regrouper les parcelles proches
    if bbox_coords:
        # Utiliser une grille arrondie pour regrouper les parcelles proches
        # Les tuiles Sentinel-2 font ~110km, donc on arrondit à ~0.1 degré (~11km)
        grid_size = 0.1  # ~11km à cette latitude
        center_lon = (bbox_coords[0] + bbox_coords[2]) / 2
        center_lat = (bbox_coords[1] + bbox_coords[3]) / 2
        rounded_lon = round(center_lon / grid_size) * grid_size
        rounded_lat = round(center_lat / grid_size) * grid_size
        
        # Utiliser la grille arrondie comme clé (regroupe les parcelles proches)
        cache_data = f"grid_{rounded_lon:.2f}_{rounded_lat:.2f}|{year}|{max_cloud_cover}"
    else:
        # Fallback : utiliser le bbox exact si on ne peut pas calculer la grille
        if bbox_override:
            bbox_str = f"{bbox_override[0]},{bbox_override[1]},{bbox_override[2]},{bbox_override[3]}"
        else:
            try:
                extent = geometry.extent if hasattr(geometry, 'extent') else None
                if extent:
                    bbox_str = f"{extent[0]},{extent[1]},{extent[2]},{extent[3]}"
                else:
                    bbox_str = geometry.wkt if hasattr(geometry, 'wkt') else str(geometry)
            except:
                bbox_str = str(geometry)
        cache_data = f"{bbox_str}|{year}|{max_cloud_cover}"
    
    cache_key = hashlib.md5(cache_data.encode()).hexdigest()
    
    return cache_key


def clear_images_cache():
    """Vide le cache des images disponibles"""
    global _images_cache, _images_cache_by_tile
    with _images_cache_lock:
        _images_cache.clear()
        _images_cache_by_tile.clear()
        print("🗑️  Cache des images disponibles vidé")


class SentinelHubService:
    """Service pour récupérer les données Sentinel Hub"""
    
    def __init__(self):
        self.config = _get_sentinel_config()
        self.is_configured = self.config is not None

    def get_bbox_from_geometry(self, geometry, bbox_override=None):
        """Convertit une geometry Django en BBox Sentinel Hub"""
        if not SENTINELHUB_AVAILABLE:
            return None
        coords = bbox_override if bbox_override else geometry.extent  # [minx, miny, maxx, maxy]
        return BBox(bbox=coords, crs=CRS.WGS84)
    
    def lister_images_disponibles(self, geometry, start_date, end_date, max_cloud_cover=100, bbox_override=None):
        """
        Liste toutes les images Sentinel-2 L2A disponibles pour une zone et une période
        Utilise un cache pour éviter les appels répétés à Sentinel Hub pour la même zone/année
        
        Args:
            geometry: Géométrie Django (Polygon, etc.)
            start_date: Date de début (str 'YYYY-MM-DD' ou date)
            end_date: Date de fin (str 'YYYY-MM-DD' ou date)
            max_cloud_cover: Couverture nuageuse maximale en pourcentage (défaut: 100)
            bbox_override: Bbox override optionnel
        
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
        
        # Vérifier le cache
        cache_key = _get_cache_key(geometry, start_date, end_date, max_cloud_cover, bbox_override)
        
        # Extraire l'année pour le log
        if isinstance(start_date, str):
            year = start_date[:4]
        elif isinstance(start_date, date):
            year = str(start_date.year)
        else:
            year = str(start_date.year) if hasattr(start_date, 'year') else 'unknown'
        
        # Extraire le bbox pour le log
        try:
            if bbox_override:
                bbox_info = f"bbox={bbox_override}"
            else:
                extent = geometry.extent if hasattr(geometry, 'extent') else None
                if extent:
                    bbox_info = f"bbox=[{extent[0]:.4f}, {extent[1]:.4f}, {extent[2]:.4f}, {extent[3]:.4f}]"
                else:
                    bbox_info = f"geometry={type(geometry).__name__}"
        except:
            bbox_info = "bbox=unknown"
        
        # Vérifier d'abord le cache par tile_id si on peut l'obtenir depuis une requête précédente
        # On cherche dans le cache principal pour trouver les tile_ids déjà connus pour cette zone/année
        with _images_cache_lock:
            # Vérifier le cache principal (par grille)
            if cache_key in _images_cache:
                cached_data = _images_cache[cache_key]
                if isinstance(cached_data, dict) and 'images' in cached_data:
                    cached_count = len(cached_data['images'])
                    tile_ids = cached_data.get('tile_ids', set())
                    tile_info = f", tiles={sorted(tile_ids)}" if tile_ids else ""
                    print(f"📦 Cache hit (grille): {cached_count} image(s) pour année={year}, {bbox_info}{tile_info}, cloud_cover<={max_cloud_cover}")
                    return cached_data['images'].copy()
                else:
                    # Ancien format (liste directe)
                    cached_count = len(cached_data) if isinstance(cached_data, list) else 0
                    print(f"📦 Cache hit (grille): {cached_count} image(s) pour année={year}, {bbox_info}, cloud_cover<={max_cloud_cover}")
                    return cached_data.copy() if isinstance(cached_data, list) else []
            
            # Chercher dans le cache par tile_id si on a déjà des résultats pour cette année
            # On parcourt le cache pour trouver des tile_ids correspondants
            for tile_cache_key, cached_images in _images_cache_by_tile.items():
                if f"|{year}|{max_cloud_cover}" in tile_cache_key:
                    # On a trouvé un cache pour cette année, on peut le réutiliser
                    # (les images sont les mêmes pour toute la tuile)
                    cached_count = len(cached_images)
                    tile_id = tile_cache_key.split('|')[0]
                    print(f"📦 Cache hit (tile_id={tile_id}): {cached_count} image(s) pour année={year}, {bbox_info}, cloud_cover<={max_cloud_cover}")
                    return cached_images.copy()
        
        # Si pas dans le cache, faire la requête
        print(f"🌐 Requête Sentinel Hub: année={year}, période={start_date}→{end_date}, {bbox_info}, cloud_cover<={max_cloud_cover}")
        
        try:
            bbox = self.get_bbox_from_geometry(geometry, bbox_override=bbox_override)
            if not bbox:
                return []
            
            # Créer une instance du catalog
            catalog = SentinelHubCatalog(config=self.config)
            
            # Délai adaptatif avant la requête catalog pour éviter les rate limits
            delay = _sentinel_rate_limiter.get_delay()
            if delay > 0.1:
                time.sleep(delay)
            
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
                
                # Essayer plusieurs clés possibles pour le tile_id MGRS
                tile_id = (properties.get('s2:mgrs_tile') or 
                          properties.get('mgrs_tile') or 
                          properties.get('s2mgrs_tile') or
                          properties.get('sentinel:mgrs_tile') or
                          '')
                
                # Si le tile_id n'est pas dans les propriétés, essayer de l'extraire depuis l'item_id
                # Format Sentinel Hub: S2A_MSIL2A_20240101T120000_N1234_R123_T31TCJ_20240101T120000
                # Le tile_id MGRS est après "_T" et avant le dernier "_"
                if not tile_id:
                    item_id = item.get('id', '')
                    if item_id:
                        # Chercher le pattern _T[A-Z0-9]{5}_ dans l'item_id (tile_id MGRS)
                        match = re.search(r'_T([A-Z0-9]{5})_', item_id)
                        if match:
                            tile_id = match.group(1)
                        else:
                            # Essayer aussi le format avec 6 caractères (certains tiles peuvent avoir 6 caractères)
                            match = re.search(r'_T([A-Z0-9]{5,6})_', item_id)
                            if match:
                                tile_id = match.group(1)
                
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
            
            # Extraire les tile_ids uniques pour le cache par tile
            tile_ids = set(img.get('tile_id', '') for img in images if img.get('tile_id'))
            
            # Mettre en cache (avec limite de taille)
            with _images_cache_lock:
                # Nettoyer si nécessaire
                if len(_images_cache) >= _images_cache_max_size:
                    # Supprimer le plus ancien (FIFO simple)
                    oldest_key = next(iter(_images_cache))
                    del _images_cache[oldest_key]
                
                # Stocker avec les tile_ids pour référence future
                _images_cache[cache_key] = {
                    'images': images.copy(),
                    'tile_ids': tile_ids
                }
                
                # Mettre aussi en cache par tile_id pour les requêtes futures
                for tile_id in tile_ids:
                    if tile_id:  # Ignorer les tile_ids vides
                        tile_cache_key = f"{tile_id}|{year}|{max_cloud_cover}"
                        _images_cache_by_tile[tile_cache_key] = images.copy()
                        
                        # Limiter aussi le cache par tile
                        if len(_images_cache_by_tile) >= _images_cache_max_size:
                            oldest_tile_key = next(iter(_images_cache_by_tile))
                            del _images_cache_by_tile[oldest_tile_key]
            
            # Log détaillé avec informations utiles
            if len(images) > 0:
                dates_range = f"{images[0]['date']} → {images[-1]['date']}"
                tile_ids = set(img.get('tile_id', '') for img in images if img.get('tile_id'))
                tile_ids_str = ', '.join(sorted(tile_ids)) if tile_ids else 'N/A'
                cloud_covers = [img.get('cloud_cover', 0) for img in images]
                avg_cloud = sum(cloud_covers) / len(cloud_covers) if cloud_covers else 0
                print(f"✅ Trouvé {len(images)} image(s) Sentinel-2: période={dates_range}, tiles=[{tile_ids_str}], année={year}, {bbox_info}")
                print(f"   📊 Couverture nuageuse moyenne: {avg_cloud:.1f}% (min={min(cloud_covers):.1f}%, max={max(cloud_covers):.1f}%)")
            else:
                print(f"⚠️  Aucune image trouvée pour année={year}, période={start_date}→{end_date}, {bbox_info}, cloud_cover<={max_cloud_cover}")
            
            return images
            
        except Exception as e:
            print(f"❌ Erreur lors de la recherche d'images dans le catalog (année={year}, période={start_date}→{end_date}, {bbox_info}): {e}")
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
            
            data = _executer_avec_retry(_get_data, max_retries=5, max_delay=0.1)
            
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
            
            data = _executer_avec_retry(_get_data, max_retries=5, max_delay=0.1)
            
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
    
    def telecharger_toutes_bandes_sentinel(
        self,
        geometry,
        start_date,
        end_date,
        resolution=10,
        save_dir=None,
        parcelle_geometry=None,
        skip_existing=True,
        perf: PerfTracker = None,
        bbox_override=None,
        date_specifique=None,
        save_png=False,  # Par défaut, ne plus créer les PNG individuels
    ):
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
        
        import os  # local import to ensure availability inside nested helpers
        perf_ctx = perf.ctx if perf else (lambda _: nullcontext())

        def _expected_paths(bandes_group, current_res):
            if not save_dir:
                return []
            # Si save_png=False, on ne vérifie pas les PNG mais les TIFF
            if not save_png:
                # Vérifier les TIFF au lieu des PNG
                if date_specifique:
                    tiff_filename = f"toutes_bandes_{current_res}m_{date_specifique}_{date_specifique}.tif"
                else:
                    tiff_filename = f"toutes_bandes_{current_res}m_{start_date}_{end_date}.tif"
                tiff_path = os.path.join(save_dir, tiff_filename)
                return [('ALL', tiff_path)]
            # Ancien comportement: vérifier les PNG
            paths = [
                (band, os.path.join(save_dir, f"bande_{band}_{start_date}_{end_date}.png"))
                for band in bandes_group
            ]
            # CLP/SCL suivent la même fenêtre temporelle
            paths.append(("CLP", os.path.join(save_dir, f"clp_{start_date}_{end_date}.png")))
            paths.append(("SCL", os.path.join(save_dir, f"scl_{start_date}_{end_date}.png")))
            return paths

        def _ready(paths):
            ready = []
            for _, path in paths:
                if os.path.exists(path) and os.path.getsize(path) > 0:
                    ready.append(path)
                else:
                    return None
            return ready

        def _cached_results(paths, bbox_coords, bbox_size, res):
            results = []
            if not bbox_coords or not bbox_size:
                return results
            width, height = bbox_size
            for band, path in paths:
                if band == 'ALL':
                    # C'est un TIFF, créer un résultat pour toutes les bandes
                    # Les bandes individuelles seront servies depuis le TIFF
                    # Extraire le tile_id depuis le chemin si possible
                    tile_id_from_path = None
                    if 'tiles_sentinel' in path:
                        parts = path.split(os.sep)
                        try:
                            idx = parts.index('tiles_sentinel')
                            if idx + 1 < len(parts):
                                tile_id_from_path = parts[idx + 1]
                        except ValueError:
                            pass
                    results.append({
                        'bande': 'ALL',
                        'nom': f'Toutes les bandes ({res}m)',
                        'file_path': path,
                        'bbox': bbox_coords,
                        'size': (width, height),
                        'resolution': res,
                        'num_bands': None,  # Sera déterminé lors de la lecture
                        'bandes': None,
                        'cloud_ratio': None,
                        'cloud_ratio_clp': None,
                        'cloud_ratio_scl': None,
                        'tile_id': tile_id_from_path
                    })
                elif band not in SENTINEL2_BANDS:
                    continue
                else:
                    results.append(
                        {
                            'bande': band,
                            'nom': SENTINEL2_BANDS[band]['name'],
                            'resolution_native': SENTINEL2_BANDS[band]['resolution'],
                            'file_path': path,
                            'bbox': bbox_coords,
                            'size': (width, height),
                            'resolution': res,
                            'cloud_ratio': None,
                            'cloud_ratio_clp': None,
                            'cloud_ratio_scl': None,
                        }
                    )
                if perf:
                    perf.add_file(path)
                    perf.add_event('cache_hits')
            return results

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
            bbox = self.get_bbox_from_geometry(geometry, bbox_override=bbox_override)
            if not bbox:
                print("Erreur: Impossible de créer le bbox depuis la géométrie")
                return []
            
            resultats_combines = []
            bbox_coords = _extraire_coordonnees_bbox(bbox, geometry)
            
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
                
                # Découper le bbox en plusieurs sous-bbox si les dimensions dépassent 2500x2500
                sub_bboxes = _decouper_bbox_si_necessaire(bbox_coords, res, max_size=2500)
                
                # Si le bbox a été découpé, on devra combiner les résultats
                if len(sub_bboxes) > 1:
                    print(f"⚠️ Bbox découpé en {len(sub_bboxes)} sous-bbox pour respecter la limite Sentinel Hub")
                
                # Si toutes les bandes sont déjà présentes sur disque, éviter de redemander l'API
                # Si save_png=False, on vérifie uniquement les TIFF
                expected_paths = _expected_paths(bandes_group, res)
                if skip_existing and expected_paths:
                    ready = _ready(expected_paths)
                    if ready:
                        cached = _cached_results(expected_paths, bbox_coords, bbox_size, res)
                        if cached:
                            resultats_combines.extend(cached)
                            if perf:
                                perf.add_event('cache_groups')
                            continue
                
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
                
                # Si date_specifique est fournie, ne pas utiliser mosaicking_order pour obtenir l'image exacte
                # Sinon, utiliser 'mostRecent' pour une image composite
                mosaicking = None if date_specifique else 'mostRecent'
                
                # Télécharger chaque sous-bbox séparément si nécessaire
                sub_results = []
                for sub_idx, sub_bbox_coords in enumerate(sub_bboxes):
                    sub_bbox = BBox(bbox=sub_bbox_coords, crs=CRS.WGS84)
                    sub_bbox_size = bbox_to_dimensions(sub_bbox, resolution=res)
                    
                    if len(sub_bboxes) > 1:
                        print(f"  📦 Téléchargement sous-bbox {sub_idx + 1}/{len(sub_bboxes)}: {sub_bbox_coords}")
                    
                    # Créer les deux requêtes pour ce sous-bbox
                    input_data_refl = SentinelHubRequest.input_data(
                        data_collection=DataCollection.SENTINEL2_L2A,
                        time_interval=(start_date, end_date),
                    )
                    if mosaicking:
                        input_data_refl.mosaicking_order = mosaicking
                    
                    request_refl = SentinelHubRequest(
                        evalscript=evalscript_refl,
                        input_data=[input_data_refl],
                        responses=[
                            SentinelHubRequest.output_response('default', MimeType.TIFF)
                        ],
                        bbox=sub_bbox,
                        size=sub_bbox_size,
                        config=self.config
                    )
                    
                    input_data_clouds = SentinelHubRequest.input_data(
                        data_collection=DataCollection.SENTINEL2_L2A,
                        time_interval=(start_date, end_date),
                    )
                    if mosaicking:
                        input_data_clouds.mosaicking_order = mosaicking
                    
                    request_clouds = SentinelHubRequest(
                        evalscript=evalscript_clouds,
                        input_data=[input_data_clouds],
                        responses=[
                            SentinelHubRequest.output_response('default', MimeType.TIFF)
                        ],
                        bbox=sub_bbox,
                        size=sub_bbox_size,
                        config=self.config
                    )
                    
                    sub_results.append({
                        'request_refl': request_refl,
                        'request_clouds': request_clouds,
                        'sub_bbox': sub_bbox,
                        'sub_bbox_coords': sub_bbox_coords,
                        'sub_bbox_size': sub_bbox_size
                    })
                
                # Log des requêtes
                if len(sub_bboxes) == 1:
                    print(f"Requête Sentinel Hub (réflectance):")
                    print(f"  Dates: {start_date} à {end_date}")
                    print(f"  Bbox: {bbox}")
                    print(f"  Size: {bbox_size}")
                    print(f"  Bandes: {bandes_group_sh}")
                    print(f"  Résolution: {res}m")
                
                # Télécharger chaque sous-bbox et combiner les résultats
                all_data_refl = []
                all_data_clouds = []
                all_sub_bboxes = []
                
                for sub_result in sub_results:
                    sub_request_refl = sub_result['request_refl']
                    sub_request_clouds = sub_result['request_clouds']
                    sub_bbox_coords = sub_result['sub_bbox_coords']
                    sub_bbox_size = sub_result['sub_bbox_size']
                    
                    # Obtenir les données de réflectance pour ce sous-bbox
                    def _get_data_refl_sub():
                        # Délai adaptatif avant la requête pour éviter les rate limits
                        delay = _sentinel_rate_limiter.get_delay()
                        if delay > 0.1:
                            time.sleep(delay)
                        try:
                            result = sub_request_refl.get_data()
                            if len(sub_bboxes) > 1:
                                print(f"  ✅ Sous-bbox {sub_bbox_coords}: données réflectance reçues")
                            else:
                                print(f"  ✅ Données réflectance reçues de Sentinel Hub")
                            return result
                        except Exception as e:
                            print(f"  ❌ Erreur lors de la requête réflectance pour sous-bbox {sub_bbox_coords}: {e}")
                            raise
                    
                    with perf_ctx("request_refl"):
                        data_refl_sub = _executer_avec_retry(_get_data_refl_sub, max_retries=5, max_delay=0.1)
                    
                    if data_refl_sub is None or not data_refl_sub:
                        print(f"⚠ Impossible d'obtenir les données réflectance pour sous-bbox {sub_bbox_coords}")
                        continue
                    
                    all_data_refl.append({
                        'data': data_refl_sub,
                        'bbox_coords': sub_bbox_coords,
                        'bbox_size': sub_bbox_size
                    })
                    
                    # Obtenir les données CLP/SCL pour ce sous-bbox
                    def _get_data_clouds_sub():
                        # Délai adaptatif avant la requête pour éviter les rate limits
                        delay = _sentinel_rate_limiter.get_delay()
                        if delay > 0.1:
                            time.sleep(delay)
                        try:
                            result = sub_request_clouds.get_data()
                            return result
                        except Exception as e:
                            print(f"  ⚠ Erreur lors de la requête CLP/SCL pour sous-bbox {sub_bbox_coords} (continuons sans): {e}")
                            return None  # Ne pas bloquer si CLP/SCL échoue
                    
                    with perf_ctx("request_clouds"):
                        data_clouds_sub = _executer_avec_retry(_get_data_clouds_sub, max_retries=3, max_delay=0.1)
                    
                    all_data_clouds.append({
                        'data': data_clouds_sub,
                        'bbox_coords': sub_bbox_coords
                    })
                    all_sub_bboxes.append(sub_bbox_coords)
                
                if not all_data_refl:
                    print(f"⚠ Impossible d'obtenir les données réflectance pour la période {start_date} à {end_date} (résolution {res}m)")
                    continue
                
                # Combiner les données de tous les sous-bbox en une seule image
                if len(all_data_refl) == 1:
                    data_refl = all_data_refl[0]['data']
                    data_clouds = all_data_clouds[0]['data'] if all_data_clouds[0]['data'] else None
                else:
                    from rasterio.merge import merge as rio_merge
                    from rasterio.transform import from_bounds
                    mosaics_refl = []
                    transforms_refl = []
                    mosaics_clouds = []
                    transforms_clouds = []
                    
                    # Normaliser et préparer les mosaïques pour chaque sous-bbox
                    for idx, entry in enumerate(all_data_refl):
                        data_entry = entry['data']
                        sub_bbox_coords = entry['bbox_coords']
                        sub_bbox_size = entry['bbox_size']
                        data_arr = data_entry[0] if isinstance(data_entry, list) else data_entry
                        norm = _normaliser_format_image(data_arr, len(bandes_group_sh))
                        if not norm:
                            continue
                        arr_refl, _, h_sub, w_sub = norm
                        transforms_refl.append(from_bounds(*sub_bbox_coords, width=w_sub, height=h_sub))
                        mosaics_refl.append(arr_refl)
                        
                        # Clouds pour ce sous-bbox
                        clouds_entry = all_data_clouds[idx]['data'] if idx < len(all_data_clouds) else None
                        if clouds_entry is not None:
                            clouds_arr = clouds_entry[0] if isinstance(clouds_entry, list) else clouds_entry
                            norm_clouds = _normaliser_format_image(clouds_arr, 2)
                            if norm_clouds:
                                arr_clouds, _, hc, wc = norm_clouds
                                transforms_clouds.append(from_bounds(*sub_bbox_coords, width=wc, height=hc))
                                mosaics_clouds.append(arr_clouds)
                    
                    if not mosaics_refl:
                        print("⚠️ Aucune mosaïque refl valide après découpage, abandon")
                        continue
                    
                    # Créer des DatasetReader temporaires en mémoire pour rio_merge
                    import rasterio
                    from rasterio.io import MemoryFile
                    
                    def create_mem_dataset(arr, transform, num_bands):
                        """Crée un DatasetReader temporaire en mémoire depuis un array numpy"""
                        profile = {
                            'driver': 'GTiff',
                            'dtype': arr.dtype,
                            'count': num_bands,
                            'width': arr.shape[2],
                            'height': arr.shape[1],
                            'transform': transform,
                            'crs': 'EPSG:4326'
                        }
                        memfile = MemoryFile()
                        dataset = memfile.open(**profile)
                        # Écrire les données (arr est en format (bands, height, width))
                        for i in range(num_bands):
                            dataset.write(arr[i], i + 1)
                        # Retourner le dataset ET le memfile pour qu'il reste en vie
                        return dataset, memfile
                    
                    # Créer les datasets temporaires pour la réflectance
                    datasets_refl = []
                    memfiles_refl = []  # Garder les MemoryFile en vie
                    for arr, tr in zip(mosaics_refl, transforms_refl):
                        dataset, memfile = create_mem_dataset(arr, tr, len(bandes_group_sh))
                        datasets_refl.append(dataset)
                        memfiles_refl.append(memfile)  # Garder une référence
                    
                    # Fusionner les sous-bbox
                    data_refl, out_transform = rio_merge(datasets_refl)
                    
                    # Fermer les datasets et libérer les MemoryFile
                    for ds in datasets_refl:
                        ds.close()
                    memfiles_refl.clear()  # Libérer les MemoryFile
                    
                    data_clouds = None
                    if mosaics_clouds:
                        # Créer les datasets temporaires pour les nuages
                        datasets_clouds = []
                        memfiles_clouds = []  # Garder les MemoryFile en vie
                        for arr, tr in zip(mosaics_clouds, transforms_clouds):
                            dataset, memfile = create_mem_dataset(arr, tr, 2)
                            datasets_clouds.append(dataset)
                            memfiles_clouds.append(memfile)  # Garder une référence
                        
                        data_clouds, out_transform_clouds = rio_merge(datasets_clouds)
                        
                        # Fermer les datasets et libérer les MemoryFile
                        for ds in datasets_clouds:
                            ds.close()
                        memfiles_clouds.clear()  # Libérer les MemoryFile
                        
                        # Harmoniser taille si nécessaire
                        if data_clouds.shape[1:] != data_refl.shape[1:]:
                            # Recouper à la taille de data_refl
                            min_h = min(data_clouds.shape[1], data_refl.shape[1])
                            min_w = min(data_clouds.shape[2], data_refl.shape[2])
                            data_clouds = data_clouds[:, :min_h, :min_w]
                            data_refl = data_refl[:, :min_h, :min_w]
                    
                    # Mettre à jour bbox_size pour la suite (width, height)
                    bbox_size = (data_refl.shape[2], data_refl.shape[1])
                
                if data_refl is None or not data_refl:
                    print(f"⚠ Impossible d'obtenir les données réflectance pour la période {start_date} à {end_date} (résolution {res}m)")
                    continue
                
                image_data_refl = data_refl[0] if isinstance(data_refl, list) else data_refl
                
                if not isinstance(image_data_refl, np.ndarray):
                    print(f"Format de données réflectance inattendu: {type(image_data_refl)}")
                    continue
                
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

                    # Sauvegarder chaque bande individuellement en PNG (normalisé 0-255)
                    for idx, (band, band_sh) in enumerate(zip(bandes_group, bandes_group_sh)):
                        band_data = image_data[idx, :, :]
                        
                        # Statistiques avant normalisation
                        # Vérifier d'abord les valeurs brutes (y compris 0 et NaN)
                        total_pixels = band_data.size
                        nan_count = np.sum(np.isnan(band_data))
                        zero_count = np.sum(band_data == 0)
                        positive_count = np.sum(band_data > 0)
                        negative_count = np.sum(band_data < 0)
                        
                        print(f"Bande {band} données brutes: total={total_pixels}, NaN={nan_count}, zéro={zero_count}, "
                              f"positif={positive_count}, négatif={negative_count}, "
                              f"min={np.nanmin(band_data):.6f}, max={np.nanmax(band_data):.6f}, "
                              f"mean={np.nanmean(band_data):.6f}")
                        
                        valid_mask = ~np.isnan(band_data) & (band_data >= 0)  # Inclure 0 pour voir toutes les valeurs
                        if np.any(valid_mask):
                            min_refl = np.min(band_data[valid_mask])
                            max_refl = np.max(band_data[valid_mask])
                            mean_refl = np.mean(band_data[valid_mask])
                            # Compter les valeurs strictement positives
                            positive_mask = valid_mask & (band_data > 0)
                            positive_count_valid = np.sum(positive_mask)
                        else:
                            min_refl = max_refl = mean_refl = 0.0
                            positive_count_valid = 0
                        
                        if positive_count_valid == 0:
                            print(f"⚠️ Bande {band}: AUCUNE valeur positive dans les données Sentinel Hub!")
                            # Essayer de sauvegarder quand même pour debug (peut-être que c'est normal pour certaines zones)
                        
                        # Normaliser les valeurs de réflectance (0-1) vers 0-255
                        # Utiliser une normalisation adaptative pour éviter la saturation
                        normalized = _normaliser_bande_adaptative(band_data, gain_default=3.0, target_max=240)
                        
                        # Statistiques après normalisation
                        valid_norm = normalized[valid_mask] if np.any(valid_mask) else normalized
                        min_norm = int(np.min(valid_norm)) if valid_norm.size > 0 else 0
                        max_norm = int(np.max(valid_norm)) if valid_norm.size > 0 else 0
                        mean_norm = float(np.mean(valid_norm)) if valid_norm.size > 0 else 0.0
                        
                        print(f"Bande {band}: réflectance min={min_refl:.4f}, max={max_refl:.4f}, moy={mean_refl:.4f} -> normalisé min={min_norm}, max={max_norm}, moy={mean_norm:.1f}")

                        # Estimation nébulosité basée sur CLP/SCL si disponibles
                        cloud_ratio_clp = None
                        cloud_ratio_scl = None
                        if clp_data is not None and clp_data.size > 0:
                            # CLP est une probabilité 0-1 (déjà normalisée), seuil 0.4
                            cloud_ratio_clp = float(np.mean(clp_data >= 0.4))
                            print(f"  Cloud ratio CLP: {cloud_ratio_clp:.2%} (seuil 0.4)")
                        if scl_data is not None and scl_data.size > 0:
                            # SCL classes nuages/ombres: 3, 8, 9, 10, 11
                            scl_mask = np.isin(scl_data.astype(np.int32), [3, 8, 9, 10, 11])
                            cloud_ratio_scl = float(np.mean(scl_mask))
                            print(f"  Cloud ratio SCL: {cloud_ratio_scl:.2%} (classes nuages)")
                        
                        # Ne créer les PNG que si save_png=True
                        band_path = None
                        if save_png:
                            # Nom de fichier pour cette bande
                            band_filename = f"bande_{band}_{start_date}_{end_date}.png"
                            band_path = os.path.join(save_dir, band_filename)
                            
                            # Vérifier les valeurs avant découpage
                            if np.any(valid_mask):
                                print(f"Bande {band} AVANT découpage: shape={normalized.shape}, "
                                      f"min={min_norm}, max={max_norm}, moy={mean_norm:.1f}, "
                                      f"pixels non-nuls={np.sum(normalized > 0)}/{normalized.size}")
                            else:
                                print(f"⚠️ Bande {band}: AUCUNE valeur valide avant découpage!")
                            
                            # Si on a la géométrie de la parcelle, découper l'image
                            # MAIS seulement si on a des données valides
                            image_saved = False
                            if parcelle_geometry and positive_count_valid > 0:
                                clipped_path = self._decouper_image_parcelle(
                                    normalized, bbox_coords, parcelle_geometry, band_path
                                )
                                if clipped_path:
                                    band_path = clipped_path
                                    image_saved = True
                                    print(f"Bande {band} découpée et sauvegardée: {band_path}")
                                else:
                                    print(f"⚠️ Échec du découpage pour la bande {band}, sauvegarde sans découpage")
                            elif parcelle_geometry and positive_count_valid == 0:
                                print(f"⚠️ Pas de découpage pour la bande {band}: aucune valeur positive dans les données")
                            
                            # Sauvegarder l'image si elle n'a pas déjà été sauvegardée
                            if not image_saved:
                                img = Image.fromarray(normalized, 'L')  # Mode L = grayscale
                                img.save(band_path, format='PNG')
                                print(f"Bande {band} sauvegardée (sans découpage): {band_path}")
                            
                            if perf:
                                perf.add_file(band_path)
                        else:
                            print(f"Bande {band}: PNG non créé (save_png=False), utilisation du TIFF uniquement")
                        
                        # Extraire le tile_id depuis le chemin du TIFF si possible
                        tile_id_from_path = None
                        if 'tiles_sentinel' in save_dir:
                            parts = save_dir.split(os.sep)
                            try:
                                idx = parts.index('tiles_sentinel')
                                if idx + 1 < len(parts):
                                    tile_id_from_path = parts[idx + 1]
                            except ValueError:
                                pass
                        
                        resultats_combines.append({
                            'bande': band,
                            'nom': SENTINEL2_BANDS[band]['name'],
                            'resolution_native': SENTINEL2_BANDS[band]['resolution'],
                            'file_path': band_path,  # None si save_png=False
                            'bbox': bbox_coords,
                            'size': (actual_width, actual_height),
                            'resolution': res,  # Utiliser la résolution de ce groupe
                            'cloud_ratio': cloud_ratio_clp if cloud_ratio_clp is not None else cloud_ratio_scl,
                            'cloud_ratio_clp': cloud_ratio_clp,
                            'cloud_ratio_scl': cloud_ratio_scl,
                            'tile_id': tile_id_from_path  # Ajouter le tile_id pour référence future
                        })

                    # Sauvegarder une visualisation CLP si disponible (uniquement si save_png=True)
                    if clp_data is not None and save_png:
                        clp_norm = np.clip(clp_data * 255, 0, 255).astype(np.uint8)
                        clp_filename = f"clp_{start_date}_{end_date}.png"
                        clp_path = os.path.join(save_dir, clp_filename)
                        image_saved = False
                        if parcelle_geometry:
                            clipped_path = self._decouper_image_parcelle(
                                clp_norm, bbox_coords, parcelle_geometry, clp_path
                            )
                            if clipped_path:
                                clp_path = clipped_path
                                image_saved = True
                        if not image_saved:
                            img_clp = Image.fromarray(clp_norm, 'L')
                            img_clp.save(clp_path, format='PNG')
                        if perf:
                            perf.add_file(clp_path)
                        resultats_combines.append({
                            'bande': 'CLP',
                            'nom': SENTINEL2_BANDS['CLP']['name'],
                            'resolution_native': res,
                            'file_path': clp_path,
                            'bbox': bbox_coords,
                            'size': (actual_width, actual_height),
                            'resolution': res,
                            'cloud_ratio': cloud_ratio_clp,
                            'cloud_ratio_clp': cloud_ratio_clp,
                            'cloud_ratio_scl': cloud_ratio_scl
                        })

                    # Sauvegarder une visualisation SCL si disponible (uniquement si save_png=True)
                    if scl_data is not None and save_png:
                        scl_norm = np.clip(scl_data * 20, 0, 255).astype(np.uint8)  # étirer pour visualisation
                        scl_filename = f"scl_{start_date}_{end_date}.png"
                        scl_path = os.path.join(save_dir, scl_filename)
                        image_saved = False
                        if parcelle_geometry:
                            clipped_path = self._decouper_image_parcelle(
                                scl_norm, bbox_coords, parcelle_geometry, scl_path
                            )
                            if clipped_path:
                                scl_path = clipped_path
                                image_saved = True
                        if not image_saved:
                            img_scl = Image.fromarray(scl_norm, 'L')
                            img_scl.save(scl_path, format='PNG')
                        if perf:
                            perf.add_file(scl_path)
                        resultats_combines.append({
                            'bande': 'SCL',
                            'nom': SENTINEL2_BANDS['SCL']['name'],
                            'resolution_native': res,
                            'file_path': scl_path,
                            'bbox': bbox_coords,
                            'size': (actual_width, actual_height),
                            'resolution': res,
                            'cloud_ratio': cloud_ratio_scl,
                            'cloud_ratio_clp': cloud_ratio_clp,
                            'cloud_ratio_scl': cloud_ratio_scl
                        })
                    
                    # Sauvegarder aussi un fichier TIFF multi-bandes avec toutes les bandes de ce groupe
                    # Utiliser date_specifique si fournie pour le nom de fichier
                    if date_specifique:
                        tiff_filename = f"toutes_bandes_{res}m_{date_specifique}_{date_specifique}.tif"
                    else:
                        tiff_filename = f"toutes_bandes_{res}m_{start_date}_{end_date}.tif"
                    tiff_path = os.path.join(save_dir, tiff_filename)
                    
                    # Créer le transform pour le géoréférencement
                    minx, miny, maxx, maxy = bbox_coords
                    transform = from_bounds(minx, miny, maxx, maxy, actual_width, actual_height)
                    
                    # Construire la liste des noms de bandes correspondant aux bandes réellement présentes
                    bandes_names_for_tiff = list(bandes_group_sh)
                    if clp_data is not None:
                        bandes_names_for_tiff.append('CLP')
                    if scl_data is not None:
                        bandes_names_for_tiff.append('SCL')
                    
                    # Extraire le tile_id depuis le chemin du TIFF si possible
                    tile_id_for_tiff = None
                    if 'tiles_sentinel' in tiff_path:
                        parts = tiff_path.split(os.sep)
                        try:
                            idx = parts.index('tiles_sentinel')
                            if idx + 1 < len(parts):
                                tile_id_for_tiff = parts[idx + 1]
                        except ValueError:
                            pass
                    
                    # Sauvegarder en TIFF avec géoréférencement (inclut bandes + CLP + SCL si disponibles)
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
                        # Ajouter le tile_id dans les tags du TIFF pour faciliter la recherche
                        if tile_id_for_tiff:
                            dst.update_tags(TILE_ID=tile_id_for_tiff)
                        
                        for idx in range(num_bands):
                            dst.write(image_data[idx, :, :], idx + 1)
                            if idx < len(bandes_names_for_tiff):
                                band_name = bandes_names_for_tiff[idx]
                                if band_name in SENTINEL2_BANDS:
                                    desc = f"{band_name} - {SENTINEL2_BANDS[band_name]['name']}"
                                elif band_name == 'CLP':
                                    desc = "CLP - Cloud probability"
                                elif band_name == 'SCL':
                                    desc = "SCL - Scene classification"
                                else:
                                    desc = band_name
                            else:
                                desc = f"Band {idx + 1}"
                            dst.set_band_description(idx + 1, desc)
                    
                    print(f"Fichier TIFF multi-bandes sauvegardé (résolution {res}m): {tiff_path}")
                    
                    # #region agent log
                    import json
                    import os
                    log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                    with open(log_path, 'a') as f:
                        f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'A', 'location': 'services.py:1552', 'message': 'TIFF file created', 'data': {'tiff_path': tiff_path, 'path_exists': os.path.exists(tiff_path), 'file_size': os.path.getsize(tiff_path) if os.path.exists(tiff_path) else 0, 'resolution': res, 'num_bands': num_bands}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                    # #endregion
                    
                    # Extraire le tile_id depuis le chemin du TIFF si possible
                    tile_id_from_path = None
                    if 'tiles_sentinel' in tiff_path:
                        parts = tiff_path.split(os.sep)
                        try:
                            idx = parts.index('tiles_sentinel')
                            if idx + 1 < len(parts):
                                tile_id_from_path = parts[idx + 1]
                        except ValueError:
                            pass
                    
                    resultats_combines.append({
                        'bande': 'ALL',
                        'nom': f'Toutes les bandes ({res}m)',
                        'file_path': tiff_path,
                        'bbox': bbox_coords,
                        'size': (actual_width, actual_height),
                        'resolution': res,
                        'num_bands': num_bands,
                        'bandes': bandes_names_for_tiff,
                        'tile_id': tile_id_from_path  # Ajouter le tile_id pour référence future
                    })
                    
                    # #region agent log
                    log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                    with open(log_path, 'a') as f:
                        f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'B', 'location': 'services.py:1563', 'message': 'ALL band added to results', 'data': {'resultats_count': len(resultats_combines), 'last_result_bande': resultats_combines[-1].get('bande') if resultats_combines else None}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                    # #endregion
            
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'E', 'location': 'services.py:1575', 'message': 'telecharger_toutes_bandes_sentinel return', 'data': {'resultats_count': len(resultats_combines), 'all_bandes': [r.get('bande') for r in resultats_combines], 'all_paths': [r.get('file_path') for r in resultats_combines]}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            
            return resultats_combines
            
        except Exception as e:
            print(f"Erreur lors du téléchargement de toutes les bandes: {e}")
            import traceback
            traceback.print_exc()
            return []


class TileDownloadService:
    """
    Service pour télécharger les tuiles Sentinel par MGRS tile ID
    Optimise les téléchargements en dédupliquant par tuile au lieu de télécharger par parcelle
    """
    
    def __init__(self):
        self.sentinel_service = SentinelHubService()
    
    def decouper_region_en_tuiles(self, geometry, annee, start_date=None, end_date=None, parcelles=None):
        """
        Découpe une région en tuiles Sentinel MGRS en listant les images disponibles
        
        Args:
            geometry: Géométrie Django de la région
            annee: Année d'analyse
            start_date: Date de début (optionnel, défaut: début d'année)
            end_date: Date de fin (optionnel, défaut: fin d'année)
            parcelles: Liste de parcelles (obligatoire) pour calculer le bbox depuis l'union zone+parcelles
        
        Returns:
            Liste de dictionnaires avec les tuiles MGRS uniques et leurs métadonnées
            Format: [{'tile_id': '31TCJ', 'bbox': [...], 'images': [...]}, ...]
        """
        if parcelles is None:
            raise ValueError("decouper_region_en_tuiles requiert l'argument parcelles (union zone+RPG)")
        if start_date is None:
            start_date = date(annee, 1, 1)
        if end_date is None:
            from datetime import date as _today_date
            end_date = min(date(annee, 12, 31), _today_date.today())
        
        # Lister toutes les images disponibles pour la région
        images = self.sentinel_service.lister_images_disponibles(
            geometry,
            start_date.strftime('%Y-%m-%d') if isinstance(start_date, date) else start_date,
            end_date.strftime('%Y-%m-%d') if isinstance(end_date, date) else end_date,
            max_cloud_cover=100
        )
        
        # Grouper par tile_id MGRS et calculer le bbox de chaque tuile
        tiles_dict = {}
        images_sans_tile_id = 0
        for img in images:
            tile_id = img.get('tile_id', '')
            # Essayer aussi dans les properties directement
            if not tile_id:
                properties = img.get('properties', {})
                tile_id = properties.get('s2:mgrs_tile', '') or properties.get('mgrs_tile', '')
            
            if not tile_id:
                images_sans_tile_id += 1
                # Debug: afficher les clés disponibles pour comprendre le problème
                if images_sans_tile_id == 1:
                    print(f"⚠ Image sans tile_id trouvée. Clés disponibles: {list(img.keys())}")
                    if 'properties' in img:
                        print(f"⚠ Propriétés disponibles: {list(img['properties'].keys())[:10]}")
                continue
            
            if tile_id not in tiles_dict:
                # Calculer le bbox depuis l'union de la zone et des parcelles (si disponibles)
                # Cela garantit que toutes les parcelles sont couvertes par le raster téléchargé
                from django.conf import settings
                buffer_m = getattr(settings, 'SENTINEL_ZONE_BUFFER_METERS', 30)
                
                # Bbox de la zone
                zone_bbox_raw = list(geometry.extent) if geometry else None  # [minx, miny, maxx, maxy]
                
                # Bbox des parcelles (si disponibles)
                parcelles_bbox = None
                if parcelles:
                    parcelles_extents = []
                    for parcelle in parcelles:
                        if parcelle.geometry:
                            extent = parcelle.geometry.extent
                            if extent and len(extent) == 4:
                                parcelles_extents.append(extent)
                    
                    if parcelles_extents:
                        parcelles_bbox = [
                            min(e[0] for e in parcelles_extents),
                            min(e[1] for e in parcelles_extents),
                            max(e[2] for e in parcelles_extents),
                            max(e[3] for e in parcelles_extents)
                        ]
                
                # Calculer l'union des bbox (zone + parcelles)
                if zone_bbox_raw and parcelles_bbox:
                    # Union: prendre le min/max de tous les bbox
                    union_bbox = [
                        min(zone_bbox_raw[0], parcelles_bbox[0]),
                        min(zone_bbox_raw[1], parcelles_bbox[1]),
                        max(zone_bbox_raw[2], parcelles_bbox[2]),
                        max(zone_bbox_raw[3], parcelles_bbox[3])
                    ]
                    bbox_initial = _buffer_bbox_coords(union_bbox, buffer_m=buffer_m)
                elif zone_bbox_raw:
                    bbox_initial = _buffer_bbox_coords(zone_bbox_raw, buffer_m=buffer_m)
                elif parcelles_bbox:
                    bbox_initial = _buffer_bbox_coords(parcelles_bbox, buffer_m=buffer_m)
                else:
                    bbox_initial = None
                
                tiles_dict[tile_id] = {
                    'tile_id': tile_id,
                    'bbox': bbox_initial,  # Bbox union zone+parcelles avec buffer
                    'images': [],
                    'dates': set(),
                    'bbox_calculated': False,
                    'bbox_from_images': None  # Bbox calculé depuis les images (pour référence)
                }
            
            tiles_dict[tile_id]['images'].append(img)
            tiles_dict[tile_id]['dates'].add(img['date'])
            
            # Essayer d'extraire le bbox depuis les propriétés de l'image si disponible
            properties = img.get('properties', {})
            bbox_from_image = None
            
            if 'bbox' in properties:
                bbox_from_image = properties['bbox']
            elif 'geometry' in properties:
                # Essayer d'extraire depuis la géométrie
                try:
                    geom = properties['geometry']
                    if 'coordinates' in geom:
                        # Calculer le bbox depuis les coordonnées
                        coords = geom['coordinates']
                        if geom.get('type') == 'Polygon' and coords:
                            all_coords = []
                            for ring in coords:
                                all_coords.extend(ring)
                            lons = [c[0] for c in all_coords]
                            lats = [c[1] for c in all_coords]
                            bbox_from_image = [min(lons), min(lats), max(lons), max(lats)]
                except:
                    pass
            
            # Mettre à jour le bbox en prenant l'union de tous les bbox des images
            if bbox_from_image:
                if tiles_dict[tile_id]['bbox_from_images'] is None:
                    tiles_dict[tile_id]['bbox_from_images'] = list(bbox_from_image)
                else:
                    # Union des bbox : prendre le min/max de tous les bbox
                    current = tiles_dict[tile_id]['bbox_from_images']
                    tiles_dict[tile_id]['bbox_from_images'] = [
                        min(current[0], bbox_from_image[0]),
                        min(current[1], bbox_from_image[1]),
                        max(current[2], bbox_from_image[2]),
                        max(current[3], bbox_from_image[3])
                    ]
                tiles_dict[tile_id]['bbox_calculated'] = True
        
        # Convertir les sets en listes triées et finaliser les bbox
        tiles_list = []
        zone_bbox = list(geometry.extent) if geometry else None  # [minx, miny, maxx, maxy]
        
        for tile_id, tile_data in tiles_dict.items():
            tile_data['dates'] = sorted(list(tile_data['dates']))
            
            # Utiliser le bbox union zone+parcelles avec buffer pour télécharger la tuile complète
            # Le bbox depuis les images est seulement pour référence, mais on veut couvrir toute la zone ET les parcelles
            bbox_initial = tile_data.get('bbox')  # Bbox union zone+parcelles avec buffer
            bbox_images = tile_data.get('bbox_from_images')  # Bbox depuis les images (pour référence)
            
            if bbox_initial:
                # Utiliser le bbox union zone+parcelles avec buffer (couvre toute la zone ET les parcelles)
                tile_data['bbox'] = bbox_initial
                if bbox_images:
                    print(f"   📍 Tuile {tile_id}: bbox union zone+parcelles (avec buffer)={bbox_initial}, bbox images={bbox_images}")
            elif zone_bbox:
                # Si pas de bbox initial, utiliser celui de la zone
                from django.conf import settings
                buffer_m = getattr(settings, 'SENTINEL_ZONE_BUFFER_METERS', 30)
                tile_data['bbox'] = _buffer_bbox_coords(zone_bbox, buffer_m=buffer_m)
            elif bbox_images:
                # En dernier recours, utiliser le bbox des images
                tile_data['bbox'] = bbox_images
                print(f"   ⚠ Tuile {tile_id}: utilisation du bbox des images (zone bbox non disponible)")
            
            # Nettoyer les clés temporaires
            tile_data.pop('bbox_from_images', None)
            tiles_list.append(tile_data)
        
        if images_sans_tile_id > 0:
            print(f"⚠ {images_sans_tile_id} image(s) sans tile_id ignorée(s) sur {len(images)} total")
        
        print(f"Région découpée en {len(tiles_list)} tuile(s) Sentinel MGRS")
        return tiles_list
    
    def grouper_parcelles_par_tuile(self, parcelles, annee, calculer_bbox=True):
        """
        Groupe les parcelles par tuile Sentinel MGRS
        
        Args:
            parcelles: Liste de TelepacParcelle ou queryset
            annee: Année d'analyse
            calculer_bbox: Si True, calcule le bbox de chaque tuile depuis les parcelles
        
        Returns:
            Dictionnaire {tile_id: {'parcelles': [...], 'bbox': [...]}}
        """
        from collections import defaultdict
        
        # Pour chaque parcelle, déterminer sa tuile MGRS
        # On utilise une approche simple : lister les images pour la parcelle et extraire le tile_id
        parcelles_par_tuile = defaultdict(lambda: {'parcelles': [], 'bbox': None, 'extents': []})
        
        for parcelle in parcelles:
            if not parcelle.geometry:
                continue
            
            # Lister les images pour cette parcelle pour obtenir le tile_id
            start_date = date(annee, 1, 1)
            from datetime import date as _today_date
            end_date = min(date(annee, 12, 31), _today_date.today())
            
            images = self.sentinel_service.lister_images_disponibles(
                parcelle.geometry,
                start_date.strftime('%Y-%m-%d'),
                end_date.strftime('%Y-%m-%d'),
                max_cloud_cover=100
            )
            
            # Extraire les tile_id uniques pour cette parcelle
            tile_ids = set()
            for img in images:
                tile_id = img.get('tile_id', '')
                if tile_id:
                    tile_ids.add(tile_id)
            
            # Ajouter la parcelle à chaque tuile qu'elle chevauche
            for tile_id in tile_ids:
                parcelles_par_tuile[tile_id]['parcelles'].append(parcelle)
                if calculer_bbox and parcelle.geometry:
                    extent = parcelle.geometry.extent
                    if extent and len(extent) == 4:
                        parcelles_par_tuile[tile_id]['extents'].append(extent)
        
        # Calculer le bbox de chaque tuile depuis les extents des parcelles
        result = {}
        for tile_id, data in parcelles_par_tuile.items():
            if calculer_bbox and data['extents']:
                # Calculer le bbox englobant toutes les parcelles de cette tuile
                minx = min(e[0] for e in data['extents'])
                miny = min(e[1] for e in data['extents'])
                maxx = max(e[2] for e in data['extents'])
                maxy = max(e[3] for e in data['extents'])
                data['bbox'] = [minx, miny, maxx, maxy]
            
            result[tile_id] = data['parcelles']
        
        print(f"Parcelles groupées en {len(result)} tuile(s) Sentinel")
        return result
    
    def get_tile_bbox(self, tile_id):
        """
        Calcule le bbox d'une tuile MGRS Sentinel-2
        Les tuiles MGRS font ~110km x 110km
        
        Args:
            tile_id: Identifiant MGRS (ex: '31TCJ')
        
        Returns:
            Bbox [minx, miny, maxx, maxy] en WGS84 ou None
        """
        # Pour l'instant, on retourne None car le calcul exact nécessite une bibliothèque MGRS
        # On utilisera le bbox de la géométrie de la région/parcelles à la place
        # TODO: Implémenter le calcul exact du bbox MGRS si nécessaire
        return None
    
    def telecharger_tuile_complete(self, tile_id, annee, resolution=10, bbox_override=None, 
                                   save_dir=None, dates_disponibles=None):
        """
        Télécharge une tuile Sentinel complète (toutes les bandes, toutes les dates disponibles)
        
        Args:
            tile_id: Identifiant MGRS de la tuile
            annee: Année d'analyse
            resolution: Résolution en mètres
            bbox_override: Bbox à utiliser (optionnel)
            save_dir: Répertoire de sauvegarde (optionnel)
            dates_disponibles: Liste de dates disponibles à télécharger (optionnel, défaut: toutes de l'année)
        
        Returns:
            Liste de chemins des fichiers TIFF téléchargés (un par date) ou liste vide
        """
        if not self.sentinel_service.is_configured:
            return None
        
        # Créer une géométrie bbox pour la tuile
        # Si bbox_override est fourni, l'utiliser
        # Sinon, on ne peut pas télécharger sans bbox
        if bbox_override is None:
            print(f"⚠ Impossible de télécharger la tuile {tile_id}: bbox non fourni")
            return None
        
        # Créer une géométrie Polygon depuis le bbox
        minx, miny, maxx, maxy = bbox_override
        print(f"📥 Téléchargement tuile {tile_id}: bbox utilisé = {bbox_override} (largeur={maxx-minx:.6f}°, hauteur={maxy-miny:.6f}°)")
        from django.contrib.gis.geos import Polygon
        tile_geometry = Polygon.from_bbox(bbox_override)
        
        # Créer le répertoire de sauvegarde
        if save_dir is None:
            from django.conf import settings
            save_dir = os.path.join(settings.MEDIA_ROOT, 'tiles_sentinel', tile_id, str(annee), f'{resolution}m')
        os.makedirs(save_dir, exist_ok=True)
        
        # Si aucune date n'est fournie, lister toutes les images disponibles pour cette tuile
        if dates_disponibles is None or len(dates_disponibles) == 0:
            # Lister toutes les images disponibles pour cette tuile
            from datetime import date as _today_date
            start_date = date(annee, 1, 1)
            end_date = min(date(annee, 12, 31), _today_date.today())
            
            images = self.sentinel_service.lister_images_disponibles(
                tile_geometry,
                start_date.strftime('%Y-%m-%d'),
                end_date.strftime('%Y-%m-%d'),
                max_cloud_cover=100,
                bbox_override=bbox_override
            )
            
            # Filtrer les images pour cette tuile spécifique
            dates_disponibles = sorted(set([
                img['date'] for img in images 
                if img.get('tile_id') == tile_id
            ]))
        
        if not dates_disponibles:
            print(f"⚠ Aucune date disponible pour la tuile {tile_id} en {annee}")
            return []
        
        print(f"📅 Téléchargement de {len(dates_disponibles)} date(s) pour la tuile {tile_id}")
        
        # Télécharger chaque date individuellement
        tuiles_telechargees = []
        from datetime import timedelta
        
        for image_date in dates_disponibles:
            # Créer un intervalle de 1 jour autour de la date pour obtenir l'image exacte
            date_debut = image_date - timedelta(days=0)
            date_fin = image_date + timedelta(days=0)
            
            # Nom de fichier avec la date exacte
            tiff_filename = f"toutes_bandes_{resolution}m_{image_date}_{image_date}.tif"
            tiff_path = os.path.join(save_dir, tiff_filename)
            
            # Vérifier si le fichier existe déjà
            if os.path.exists(tiff_path) and os.path.getsize(tiff_path) > 0:
                print(f"✅ Tuile {tile_id} pour {image_date} déjà téléchargée: {tiff_path}")
                tuiles_telechargees.append({
                    'date': image_date,
                    'tuile_path': tiff_path
                })
                continue
            
            # Télécharger cette date spécifique (sans créer les PNG individuels)
            resultats = self.sentinel_service.telecharger_toutes_bandes_sentinel(
                tile_geometry,
                date_debut.strftime('%Y-%m-%d'),
                date_fin.strftime('%Y-%m-%d'),
                resolution=resolution,
                save_dir=save_dir,
                skip_existing=True,
                bbox_override=bbox_override,
                date_specifique=image_date,  # Passer la date spécifique pour le nom de fichier
                save_png=False  # Ne plus créer les PNG individuels, utiliser uniquement les TIFF
            )
            
            # Chercher le fichier TIFF multi-bandes dans les résultats
            for resultat in resultats:
                if resultat.get('bande') == 'ALL':
                    file_path = resultat.get('file_path')
                    if file_path and os.path.exists(file_path):
                        tuiles_telechargees.append({
                            'date': image_date,
                            'tuile_path': file_path
                        })
                        print(f"✅ Tuile {tile_id} téléchargée pour {image_date}: {file_path}")
                        break
        
        return tuiles_telechargees
    
    def decouper_parcelle_depuis_tuile(self, parcelle, tuile_path, annee, resolution=10, date_reelle=None):
        """
        Découpe une parcelle depuis une tuile Sentinel téléchargée
        
        Args:
            parcelle: TelepacParcelle à découper
            tuile_path: Chemin du fichier TIFF de la tuile
            annee: Année d'analyse
            resolution: Résolution en mètres
            date_reelle: Date réelle de l'image (optionnel, sinon utilise la date médiane de l'année)
        
        Returns:
            Liste de dictionnaires avec les bandes découpées (format compatible avec _creer_bande_sentinel)
        """
        import json
        # #region agent log
        log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
        with open(log_path, 'a') as f:
            f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'G', 'location': 'services.py:1905', 'message': 'decouper_parcelle_depuis_tuile entry', 'data': {'parcelle_id': parcelle.id, 'parcelle_code': parcelle.code_parcelle, 'tuile_path': tuile_path, 'path_exists': os.path.exists(tuile_path)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
        # #endregion
        
        if not os.path.exists(tuile_path):
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'G', 'location': 'services.py:1918', 'message': 'decouper_parcelle_depuis_tuile file not found', 'data': {'tuile_path': tuile_path}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            print(f"⚠ Fichier tuile introuvable: {tuile_path}")
            return []
        
        try:
            # #region agent log - Check env var BEFORE rasterio import (Hypothesis A, B, C)
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            gdal_mem_before = os.environ.get('GDAL_MEM_ENABLE_OPEN', 'NOT_SET')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'A', 'location': 'services.py:1934', 'message': 'GDAL_MEM_ENABLE_OPEN before import', 'data': {'parcelle_id': parcelle.id, 'gdal_mem_value': gdal_mem_before}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            
            # Configurer GDAL pour permettre l'ouverture de datasets en mémoire
            # (nécessaire pour rasterio.mask avec certaines versions de GDAL)
            # IMPORTANT: Définir AVANT l'import de rasterio (Hypothesis C)
            os.environ['GDAL_MEM_ENABLE_OPEN'] = 'YES'
            
            # #region agent log - Check env var AFTER setting but BEFORE import (Hypothesis C)
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            gdal_mem_after_set = os.environ.get('GDAL_MEM_ENABLE_OPEN', 'NOT_SET')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'C', 'location': 'services.py:1942', 'message': 'GDAL_MEM_ENABLE_OPEN after setting before import', 'data': {'parcelle_id': parcelle.id, 'gdal_mem_value': gdal_mem_after_set}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            
            import rasterio
            from rasterio.mask import mask
            import numpy as np
            
            # #region agent log - Check env var AFTER rasterio import (Hypothesis B, E)
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            gdal_mem_after_import = os.environ.get('GDAL_MEM_ENABLE_OPEN', 'NOT_SET')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'B', 'location': 'services.py:1950', 'message': 'GDAL_MEM_ENABLE_OPEN after rasterio import', 'data': {'parcelle_id': parcelle.id, 'gdal_mem_value': gdal_mem_after_import}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            
            # Essayer aussi de configurer GDAL directement via l'API (Hypothesis D)
            try:
                from osgeo import gdal
                gdal.SetConfigOption('GDAL_MEM_ENABLE_OPEN', 'YES')
                # #region agent log - GDAL API config (Hypothesis D)
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                gdal_config_value = gdal.GetConfigOption('GDAL_MEM_ENABLE_OPEN', 'NOT_SET')
                with open(log_path, 'a') as f:
                    f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'services.py:1958', 'message': 'GDAL API config set', 'data': {'parcelle_id': parcelle.id, 'gdal_config_value': gdal_config_value}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                # #endregion
            except ImportError:
                # #region agent log - GDAL API not available (Hypothesis D)
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                with open(log_path, 'a') as f:
                    f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'services.py:1963', 'message': 'GDAL API not available', 'data': {'parcelle_id': parcelle.id}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                # #endregion
                pass
            
            # Charger la tuile
            with rasterio.open(tuile_path) as src:
                # #region agent log
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                with open(log_path, 'a') as f:
                    f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'G', 'location': 'services.py:1928', 'message': 'decouper_parcelle_depuis_tuile rasterio opened', 'data': {'parcelle_id': parcelle.id, 'src_count': src.count, 'src_width': src.width, 'src_height': src.height, 'src_crs': str(src.crs)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                # #endregion
                
                # Obtenir la géométrie de la parcelle et la transformer au CRS de la tuile si nécessaire
                parcelle_geom = parcelle.geometry
                if isinstance(parcelle_geom, GEOSGeometry):
                    # Vérifier et transformer le CRS si nécessaire
                    target_srid = src.crs.to_epsg() if src.crs and hasattr(src.crs, 'to_epsg') else (src.crs.to_string().split(':')[-1] if src.crs else 4326)
                    try:
                        target_srid = int(target_srid)
                    except:
                        target_srid = 4326  # Par défaut EPSG:4326
                    
                    if parcelle_geom.srid != target_srid:
                        # Transformer au CRS de la tuile
                        parcelle_geom = parcelle_geom.transform(target_srid, clone=True)
                    
                    geojson_geom = json.loads(parcelle_geom.geojson)
                else:
                    geojson_geom = parcelle_geom
                
                # #region agent log
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                with open(log_path, 'a') as f:
                    f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'G', 'location': 'services.py:1935', 'message': 'decouper_parcelle_depuis_tuile before mask', 'data': {'parcelle_id': parcelle.id, 'geojson_type': type(geojson_geom).__name__}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                # #endregion
                
                # Découper la tuile selon la géométrie de la parcelle
                # Utiliser crop=True pour obtenir uniquement la zone de la parcelle (évite les zones vides et déformations)
                try:
                    out_image, out_transform = mask(src, [geojson_geom], crop=True, all_touched=False)
                    # #region agent log
                    log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                    with open(log_path, 'a') as f:
                        f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'G', 'location': 'services.py:1937', 'message': 'decouper_parcelle_depuis_tuile mask success', 'data': {'parcelle_id': parcelle.id, 'out_image_shape': list(out_image.shape) if out_image is not None else None, 'out_transform': str(out_transform)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                    # #endregion
                except Exception as e:
                    # #region agent log
                    log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                    with open(log_path, 'a') as f:
                        f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'G', 'location': 'services.py:1938', 'message': 'decouper_parcelle_depuis_tuile mask error', 'data': {'parcelle_id': parcelle.id, 'error': str(e), 'error_type': type(e).__name__}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                    # #endregion
                    print(f"⚠ Erreur lors du découpage de la tuile pour la parcelle {parcelle.code_parcelle}: {e}")
                    return []
                
                # Calculer le nouveau bbox depuis le transform et les dimensions de l'image découpée
                from rasterio.transform import xy
                height, width = out_image.shape[1], out_image.shape[2]
                # Calculer les coins de l'image découpée
                top_left = xy(out_transform, 0, 0)
                bottom_right = xy(out_transform, width, height)
                new_bounds = [top_left[0], bottom_right[1], bottom_right[0], top_left[1]]  # [minx, miny, maxx, maxy]
                
                # Extraire les métadonnées avec le transform et bbox de l'image découpée
                out_meta = src.meta.copy()
                out_meta.update({
                    "driver": "GTiff",
                    "height": height,
                    "width": width,
                    "transform": out_transform  # Transform de l'image découpée
                })
                
                # Extraire chaque bande
                bandes_resultats = []
                num_bands = out_image.shape[0]
                
                # #region agent log
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                with open(log_path, 'a') as f:
                    f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'G', 'location': 'services.py:1953', 'message': 'decouper_parcelle_depuis_tuile num_bands', 'data': {'parcelle_id': parcelle.id, 'num_bands': num_bands, 'out_image_shape': list(out_image.shape)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                # #endregion
                
                # Lire les descriptions des bandes pour identifier les noms
                band_names = []
                for i in range(1, min(num_bands + 1, src.count + 1)):
                    try:
                        desc = src.descriptions[i - 1] if src.descriptions else None
                        if desc:
                            # Extraire le nom de bande depuis la description (ex: "B02 - Blue")
                            band_name = desc.split(' - ')[0] if ' - ' in desc else f"BAND{i}"
                        else:
                            band_name = f"BAND{i}"
                        band_names.append(band_name)
                    except:
                        band_names.append(f"BAND{i}")
                
                # Pour chaque bande, créer un fichier PNG découpé
                from PIL import Image
                from django.conf import settings
                
                save_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel', 
                                       f"{parcelle.code_parcelle}_{annee}")
                os.makedirs(save_dir, exist_ok=True)
                
                # Utiliser la date réelle si fournie, sinon utiliser la date médiane de l'année
                # (car les tuiles contiennent une seule image, pas toute l'année)
                if date_reelle:
                    date_debut = date_reelle
                    date_fin = date_reelle
                else:
                    # Utiliser la date médiane de l'année (1er juillet) comme approximation
                    date_debut = date(annee, 7, 1)
                    date_fin = date(annee, 7, 1)
                
                # Extraire le tile_id depuis le chemin de la tuile
                tile_id_from_path = None
                if 'tiles_sentinel' in tuile_path:
                    parts = tuile_path.split(os.sep)
                    try:
                        idx = parts.index('tiles_sentinel')
                        if idx + 1 < len(parts):
                            tile_id_from_path = parts[idx + 1]
                    except ValueError:
                        pass
                
                for band_idx in range(num_bands):
                    band_data = out_image[band_idx, :, :]
                    
                    # Normaliser les données selon le type
                    if band_data.dtype == np.float32 or band_data.dtype == np.float64:
                        # Données de réflectance (0-1), normaliser à 0-255 avec gain adaptatif
                        normalized = _normaliser_bande_adaptative(band_data, gain_default=3.0, target_max=240)
                    else:
                        normalized = band_data.astype(np.uint8)
                    
                    # Ne plus créer de PNG - utiliser le TIFF directement
                    # Le système utilisera l'endpoint depuis_tiff pour servir les bandes
                    band_name = band_names[band_idx] if band_idx < len(band_names) else f"BAND{band_idx+1}"
                    
                    # Utiliser le bbox de l'image découpée (pas celui de la tuile complète)
                    # Cela évite les déformations et les zones vides
                    bbox_coords = new_bounds  # (minx, miny, maxx, maxy) de l'image découpée
                    
                    bandes_resultats.append({
                        'bande': band_name,
                        'nom': SENTINEL2_BANDS.get(band_name, {}).get('name', band_name),
                        'resolution_native': resolution,
                        'file_path': None,  # Plus de PNG, utilisation du TIFF
                        'bbox': bbox_coords,  # Bbox de l'image découpée (parcelle uniquement)
                        'size': (out_image.shape[2], out_image.shape[1]),
                        'resolution': resolution,
                        'cloud_ratio': None,
                        'cloud_ratio_clp': None,
                        'cloud_ratio_scl': None,
                        'parcelle_geometry': json.loads(parcelle.geometry.geojson) if parcelle.geometry else None,  # Géométrie pour le masque frontend
                        'tile_id': tile_id_from_path,  # Ajouter le tile_id pour référence future
                        'tiff_path': tuile_path  # Chemin du TIFF source
                    })
                
                # #region agent log
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                with open(log_path, 'a') as f:
                    f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'G', 'location': 'services.py:2017', 'message': 'decouper_parcelle_depuis_tuile return', 'data': {'parcelle_id': parcelle.id, 'bandes_count': len(bandes_resultats)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                # #endregion
                
                return bandes_resultats
                
        except Exception as e:
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'G', 'location': 'services.py:2019', 'message': 'decouper_parcelle_depuis_tuile exception', 'data': {'parcelle_id': parcelle.id, 'error': str(e), 'error_type': type(e).__name__}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            print(f"⚠ Erreur lors du découpage de la parcelle depuis la tuile: {e}")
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
            try:
                # Valider et réparer les géométries si nécessaire
                zone_geom = zone.geometry
                parcelle_geom = parcelle.geometry
                
                # Vérifier la validité des géométries (avec gestion d'erreur)
                try:
                    if not zone_geom.valid:
                        # Essayer de réparer la géométrie de la zone
                        zone_geom = zone_geom.buffer(0)
                except Exception:
                    # Si la validation ou la réparation échoue, utiliser la géométrie originale
                    pass
                
                try:
                    if not parcelle_geom.valid:
                        # Essayer de réparer la géométrie de la parcelle
                        parcelle_geom = parcelle_geom.buffer(0)
                except Exception:
                    # Si la validation ou la réparation échoue, utiliser la géométrie originale
                    pass
                
                # Calculer l'intersection
                intersection = zone_geom.intersection(parcelle_geom)
                
                # Vérifier que l'intersection est valide et non vide
                if intersection and hasattr(intersection, 'empty') and not intersection.empty:
                    surface_intersection = intersection.area if intersection else 0
                    surface_zone = zone_geom.area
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
            except Exception as e:
                # Logger l'erreur mais continuer avec les autres parcelles
                print(f"⚠ Erreur lors du calcul de l'intersection pour la parcelle {parcelle.code_parcelle} (année {parcelle.annee}): {e}")
                # #region agent log
                import os
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                try:
                    zone_valid = 'unknown'
                    parcelle_valid = 'unknown'
                    try:
                        zone_valid = zone.geometry.valid
                    except:
                        pass
                    try:
                        parcelle_valid = parcelle.geometry.valid
                    except:
                        pass
                    with open(log_path, 'a') as f:
                        f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'K', 'location': 'services.py:2140', 'message': 'GEOS intersection error', 'data': {'parcelle_id': parcelle.id, 'parcelle_code': parcelle.code_parcelle, 'annee': parcelle.annee, 'error': str(e), 'zone_valid': zone_valid, 'parcelle_valid': parcelle_valid}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                except:
                    pass
                # #endregion
                continue
        
        return resultats
    
    def chercher_parcelles_api(self, zone, annee=None):
        """
        Cherche les parcelles RPG via l'API Carto IGN (publique)
        Gère la pagination avec _start/_limit (limite: 1000 résultats par requête)
        """
        try:
            # L'API Carto utilise une requête POST avec geom et annee dans le body
            geometry_data = json.loads(zone.geometry.geojson)
            
            base_body = {
                'geom': geometry_data
            }
            
            if annee:
                base_body['annee'] = str(annee)
            
            headers = {
                'Content-Type': 'application/json'
            }
            
            # Pagination avec _start/_limit
            all_features = []
            max_results_per_page = 1000
            page = 0
            max_pages = 100  # Limite de sécurité
            total_count = None
            
            while page < max_pages:
                body = base_body.copy()
                
                # Ajouter _start et _limit pour la pagination (sauf première page)
                if page > 0:
                    body['_start'] = page * max_results_per_page
                    body['_limit'] = max_results_per_page
                
                try:
                    response = requests.post(
                        self.api_base_url,
                        json=body,
                        headers=headers,
                        timeout=60
                    )
                    
                    if response.status_code != 200:
                        if page == 0:
                            print(f"Erreur API Carto IGN: {response.status_code} - {response.text[:500]}")
                            return []
                        break
                    
                    data = response.json()
                    features = data.get('features', [])
                    
                    if not features:
                        break
                    
                    all_features.extend(features)
                    
                    # Vérifier si on a récupéré toutes les parcelles
                    page_total = data.get('numberMatched') or data.get('total') or data.get('count')
                    if page_total:
                        total_count = page_total
                    if total_count and len(all_features) >= total_count:
                        break
                    
                    # Si on a reçu moins que la limite, c'est la dernière page
                    if len(features) < max_results_per_page:
                        break
                    
                    page += 1
                    
                    # Log de progression tous les 10 pages
                    if page % 10 == 0:
                        total_info = f"/{total_count}" if total_count else ""
                        print(f"   📥 Pagination RPG: {len(all_features)}{total_info} parcelles récupérées...")
                    
                except Exception as e:
                    if page == 0:
                        raise
                    print(f"⚠ Erreur lors de la pagination RPG (page {page + 1}): {e}")
                    break
            
            if page > 0:
                total_info = f"/{total_count}" if total_count else ""
                print(f"✅ Pagination RPG: {len(all_features)}{total_info} parcelles récupérées sur {page + 1} page(s)")
            
            # Traiter toutes les features récupérées
            resultats = []
            for feature in all_features:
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
                    'geometry': geom,
                    'properties_completes': props
                })
            
            return resultats
                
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
            # #region agent log
            import json
            import os
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'J', 'location': 'services.py:2267', 'message': 'enregistrer_parcelles_zone before chercher_parcelles', 'data': {'zone_id': zone.id, 'annee': annee, 'annees': annees}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            parcelles_trouvees = self.chercher_parcelles(zone, annee, utiliser_api=True)
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'J', 'location': 'services.py:2268', 'message': 'enregistrer_parcelles_zone after chercher_parcelles', 'data': {'zone_id': zone.id, 'annee': annee, 'parcelles_trouvees_count': len(parcelles_trouvees)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            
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
                
                # Toujours ajouter la parcelle (créée ou existante) pour qu'elle soit disponible
                if created:
                    parcelles_enregistrees.append(parcelle)
                elif forcer_mise_a_jour:
                    parcelles_mises_a_jour.append(parcelle)
                else:
                    # Si la parcelle existe déjà et qu'on ne force pas la mise à jour,
                    # l'ajouter quand même à mises_a_jour pour qu'elle soit disponible
                    parcelles_mises_a_jour.append(parcelle)
            
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'J', 'location': 'services.py:2350', 'message': 'enregistrer_parcelles_zone after processing year', 'data': {'zone_id': zone.id, 'annee': annee, 'enregistrees_count': len(parcelles_enregistrees), 'mises_a_jour_count': len(parcelles_mises_a_jour), 'parcelles_trouvees_count': len(parcelles_trouvees)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
        
        # #region agent log
        log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
        with open(log_path, 'a') as f:
            f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'J', 'location': 'services.py:2355', 'message': 'enregistrer_parcelles_zone return', 'data': {'zone_id': zone.id, 'total_enregistrees': len(parcelles_enregistrees), 'total_mises_a_jour': len(parcelles_mises_a_jour), 'total': len(parcelles_enregistrees) + len(parcelles_mises_a_jour)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
        # #endregion
        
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

    def analyser_zone(self, zone, annee, force=False, utiliser_api=True):
        """Analyse une zone : trouve les parcelles et les analyse"""
        # Trouver les parcelles dans la zone
        parcelles_trouvees = self.telepac_service.chercher_parcelles(zone, annee, utiliser_api=utiliser_api)
        
        analyses = []
        
        # Si des parcelles sont trouvées, on suit le chemin classique
        if parcelles_trouvees:
            if utiliser_api:
                # Enregistrer les parcelles trouvées dans la base de données
                self.telepac_service.enregistrer_parcelles_zone(zone, [annee], forcer_mise_a_jour=False)
            
            for parcelle_data in parcelles_trouvees:
                code_parcelle = parcelle_data['code_parcelle']
                annee_parcelle = parcelle_data.get('annee', annee)
                
                # Récupérer ou créer la parcelle dans la base
                try:
                    parcelle = TelepacParcelle.objects.get(
                        code_parcelle=code_parcelle,
                        annee=annee_parcelle
                    )
                except TelepacParcelle.DoesNotExist:
                    # Si la parcelle n'existe pas, on ne peut pas l'analyser
                    continue
                
                # Analyser la parcelle
                analyse = self.analyser_parcelle(parcelle, zone, annee_parcelle, force)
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
            analyse, created = AnalyseCulture.objects.get_or_create(
                parcelle=parcelle_n1,
                annee=annee,
                defaults={'zone': zone}
            )
            
            # Sauvegarder immédiatement après création pour que l'analyse soit visible en temps réel
            if created:
                analyse.save()
            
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
        
        # Toujours rien : créer une analyse placeholder pour la zone/année (année n sans référence)
        analyse_placeholder, created = AnalyseCulture.objects.get_or_create(
            parcelle=None,
            zone=zone,
            annee=annee,
            defaults={
                'libelle_culture': None,  # Sera prédit par le ML
                'code_culture': None,
                'confiance': None,
            }
        )
        
        # Sauvegarder immédiatement après création pour que l'analyse soit visible en temps réel
        if created:
            analyse_placeholder.save()
        
        # marquer probable dans donnees_sentinel
        donnees = analyse_placeholder.donnees_sentinel or {}
        donnees['probable'] = True
        donnees['source_parcelle_annee'] = None
        donnees['prediction_ml_requise'] = True
        donnees['type'] = 'zone_annee_n'  # Zone année n sans référence parcelle
        analyse_placeholder.donnees_sentinel = donnees
        analyse_placeholder.save()
        
        # Tenter de télécharger des bandes directement sur la géométrie de la zone
        try:
            self.telecharger_bandes_analyse(analyse_placeholder, resolution=10, geometry_override=zone.geometry)
            
            # Si des bandes ont été téléchargées, utiliser le ML pour prédire la culture
            if analyse_placeholder.bandes.count() >= 3:
                try:
                    self.predire_culture_ml(analyse_placeholder)
                except Exception as e:
                    print(f"⚠️ Prédiction ML échouée pour analyse {analyse_placeholder.id}: {e}")
        except Exception as e:
            # Ne pas bloquer si le téléchargement échoue
            print(f"⚠ Téléchargement des bandes pour la zone {zone.id} (sans RPG) échoué: {e}")
        
        analyses.append(analyse_placeholder)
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
        
        # Sauvegarder immédiatement après création pour que l'analyse soit visible en temps réel
        if created:
            analyse.save()
        
        # Si l'analyse existe déjà et qu'on ne force pas, retourner l'analyse existante
        if not created and analyse.libelle_culture and not force:
            return analyse
        
        # Mettre à jour la zone si nécessaire
        if zone and analyse.zone != zone:
            analyse.zone = zone
            analyse.save()  # Sauvegarder immédiatement la mise à jour de zone
        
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

    def telecharger_bandes_analyse(self, analyse, periode=None, resolution=10, geometry_override=None):
        """
        Télécharge toutes les bandes spectrales Sentinel Hub pour une analyse
        Récupère toutes les images disponibles pour l'année de l'analyse
        
        Args:
            analyse: AnalyseCulture à traiter
            periode: Paramètre ignoré (conservé pour compatibilité)
            resolution: Résolution en mètres (10, 20, ou 60)
            geometry_override: Géométrie à utiliser à la place de celle de la parcelle/zone
        """
        parcelle = analyse.parcelle if hasattr(analyse, 'parcelle') else None
        
        # IMPORTANT: Utiliser TOUJOURS la géométrie de la parcelle pour le téléchargement si elle existe
        # Ne pas utiliser la géométrie de la zone si une parcelle existe
        # geometry_override peut être utilisé pour forcer une géométrie spécifique (ex: parcelle n-1)
        if geometry_override:
            geometry = geometry_override
        elif parcelle and parcelle.geometry:
            # Priorité 1: Géométrie de la parcelle
            geometry = parcelle.geometry
        elif analyse and hasattr(analyse, 'zone') and analyse.zone and analyse.zone.geometry:
            # Priorité 2: Géométrie de la zone (seulement si pas de parcelle)
            geometry = analyse.zone.geometry
        else:
            geometry = None
        
        # Pour le découpage, utiliser toujours la géométrie de la parcelle si elle existe
        # Sinon utiliser la géométrie de téléchargement (zone)
        parcelle_geometry_for_clipping = parcelle.geometry if parcelle and parcelle.geometry else geometry
        
        # Log pour debug
        if parcelle and parcelle.geometry:
            print(f"✅ Utilisation de la géométrie de la parcelle {parcelle.code_parcelle} pour le téléchargement")
        elif geometry:
            print(f"⚠️ Utilisation de la géométrie de la zone (pas de parcelle) pour le téléchargement")
        
        code_support = parcelle.code_parcelle if parcelle else f"zone_{analyse.zone.id if analyse and hasattr(analyse, 'zone') and analyse.zone else 'sans_parcelle'}"
        if geometry is None:
            print(f"⚠️ Impossible de télécharger les bandes: aucune géométrie disponible pour l'analyse {analyse.id if analyse else 'None'}")
            return []
        annee = analyse.annee
        perf = PerfTracker(
            "telecharger_bandes_analyse",
            {
                'analyse_id': getattr(analyse, 'id', None),
                'parcelle': parcelle.code_parcelle if parcelle else None,
                'annee': annee,
            },
        )
        
        # Définir la période pour l'année, plafonnée à aujourd'hui pour couvrir jusqu'à la date courante
        date_debut_annee = date(annee, 1, 1)
        from datetime import date as _today_date
        date_fin_theorique = date(annee, 12, 31)
        # Ne pas dépasser aujourd'hui si on est sur l'année en cours
        date_fin_annee = min(date_fin_theorique, _today_date.today())
        
        # Lister toutes les images disponibles pour cette année (pas de filtre nuage en amont)
        # Appliquer un buffer pour couvrir les bordures de toutes les parcelles de la zone
        buffer_m = getattr(settings, 'SENTINEL_ZONE_BUFFER_METERS', 30)
        bbox_coords_raw = geometry.extent if geometry else None
        bbox_coords_buffered = _buffer_bbox_coords(bbox_coords_raw, buffer_m=buffer_m) if bbox_coords_raw else None

        with perf.section("catalog_lookup"):
            images_disponibles = self.sentinel_service.lister_images_disponibles(
                geometry,
                date_debut_annee.strftime('%Y-%m-%d'),
                date_fin_annee.strftime('%Y-%m-%d'),
                max_cloud_cover=100,  # on récupère tout
                bbox_override=bbox_coords_buffered
            )
        # Ordonner du plus récent au plus ancien (on décidera ensuite de la nébulosité)
        images_disponibles.sort(key=lambda img: img.get('date'), reverse=True)
        
        print(f"Images disponibles (sans filtre nuage, ordre décroissant): {len(images_disponibles)}")
        
        bandes_telechargees = []
        import os
        # Réduire le parallélisme par défaut et ajuster selon les rate limits
        base_max_workers = getattr(settings, 'SENTINEL_DOWNLOAD_WORKERS', 2)  # Réduit de 4 à 2 par défaut
        # Réduire encore si on a rencontré des rate limits récemment
        rate_limit_count = _sentinel_rate_limiter.rate_limit_count
        if rate_limit_count > 0:
            # Réduire le parallélisme si on a eu des rate limits
            max_workers = max(1, base_max_workers - min(rate_limit_count // 2, base_max_workers - 1))
            print(f"📊 Parallélisme réduit à {max_workers} worker(s) suite à {rate_limit_count} rate limit(s)")
        else:
            max_workers = base_max_workers
        
        # Si aucune image trouvée via le catalog, utiliser une méthode alternative
        # en téléchargeant par période courte (hebdomadaire) pour couvrir toute l'année
        if not images_disponibles:
            print(f"Aucune image trouvée via le catalog, utilisation de la méthode alternative par périodes hebdomadaires")
            # Générer les périodes hebdomadaires et les parcourir du plus récent au plus ancien
            periodes = list(reversed(self._generer_periodes_hebdomadaires(annee)))
            save_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel', f"{code_support}_{annee}")
            os.makedirs(save_dir, exist_ok=True)

            def _telecharger_periode(date_debut_date, date_fin_date):
                return (
                    date_debut_date,
                    date_fin_date,
                    self.sentinel_service.telecharger_toutes_bandes_sentinel(
                        geometry,
                        date_debut_date.strftime('%Y-%m-%d'),
                        date_fin_date.strftime('%Y-%m-%d'),
                        resolution=resolution,
                        save_dir=save_dir,
                        parcelle_geometry=parcelle_geometry_for_clipping,
                        skip_existing=True,
                        perf=perf,
                        bbox_override=bbox_coords_buffered,
                        save_png=False  # Ne plus créer les PNG individuels, utiliser uniquement les TIFF
                    ),
                )

            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = []
                # Espacer les soumissions de tâches pour éviter les rate limits
                delay_between_submissions = _sentinel_rate_limiter.get_delay() / max_workers
                for idx, (date_debut, date_fin) in enumerate(periodes):
                    if idx > 0:
                        time.sleep(delay_between_submissions)
                    futures.append(
                        executor.submit(
                            _telecharger_periode,
                            date_debut.date() if isinstance(date_debut, datetime) else date_debut,
                            date_fin.date() if isinstance(date_fin, datetime) else date_fin,
                        )
                    )

                for future in as_completed(futures):
                    date_debut_date, date_fin_date, resultats_bandes = future.result()
                    
                    # Chercher le résultat 'ALL' (TIFF) pour extraire le tile_id
                    tiff_result = None
                    tile_id_from_tiff = None
                    for resultat in resultats_bandes:
                        if resultat['bande'] == 'ALL':
                            tiff_result = resultat
                            tile_id_from_tiff = resultat.get('tile_id')
                            break
                    
                    # Traiter chaque bande individuelle
                    for resultat_bande in resultats_bandes:
                        if resultat_bande['bande'] == 'ALL':
                            continue
                        
                        # Ajouter le tile_id depuis le TIFF si disponible
                        metadata_extra = {
                            'cloud_ratio': resultat_bande.get('cloud_ratio'),
                            'cloud_ratio_clp': resultat_bande.get('cloud_ratio_clp'),
                            'cloud_ratio_scl': resultat_bande.get('cloud_ratio_scl')
                        }
                        if tile_id_from_tiff:
                            metadata_extra['tile_id'] = tile_id_from_tiff
                        
                        bande = self._creer_bande_sentinel(
                            analyse, parcelle, resultat_bande, date_debut_date, date_fin_date, resolution,
                            metadata_extra=metadata_extra,
                            geometry=geometry
                        )
                        if bande:
                            bandes_telechargees.append(bande)
        else:
            # Télécharger pour chaque image disponible
            print(f"Téléchargement des bandes pour {len(images_disponibles)} image(s) disponible(s)")
            
            save_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel', f"{code_support}_{annee}")
            os.makedirs(save_dir, exist_ok=True)

            def _telecharger_image(image_info):
                image_date = image_info['date']
                date_debut_image = image_date - timedelta(days=1)
                date_fin_image = image_date + timedelta(days=1)
                bandes = self.sentinel_service.telecharger_toutes_bandes_sentinel(
                    geometry,
                    date_debut_image.strftime('%Y-%m-%d'),
                    date_fin_image.strftime('%Y-%m-%d'),
                    resolution=resolution,
                    save_dir=save_dir,
                    parcelle_geometry=parcelle_geometry_for_clipping,
                    skip_existing=True,
                    perf=perf,
                    bbox_override=bbox_coords_buffered,
                    save_png=False  # Ne plus créer les PNG individuels, utiliser uniquement les TIFF
                )
                return image_info, bandes

            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = []
                # Espacer les soumissions de tâches pour éviter les rate limits
                delay_between_submissions = _sentinel_rate_limiter.get_delay() / max_workers
                for idx, image_info in enumerate(images_disponibles):
                    if idx > 0:
                        time.sleep(delay_between_submissions)
                    futures.append(executor.submit(_telecharger_image, image_info))

                for future in as_completed(futures):
                    image_info, resultats_bandes = future.result()
                    image_date = image_info['date']

                    # Chercher le résultat 'ALL' (TIFF) pour extraire le tile_id
                    tiff_result = None
                    tile_id_from_tiff = None
                    for resultat in resultats_bandes:
                        if resultat['bande'] == 'ALL':
                            tiff_result = resultat
                            tile_id_from_tiff = resultat.get('tile_id')
                            break
                    
                    # Utiliser le tile_id du TIFF si disponible, sinon celui de l'image
                    tile_id_final = tile_id_from_tiff or image_info.get('tile_id')

                    # Créer un enregistrement pour chaque bande avec la date exacte de l'image
                    for resultat_bande in resultats_bandes:
                        if resultat_bande['bande'] == 'ALL':
                            continue
                        
                        bande = self._creer_bande_sentinel(
                            analyse, parcelle, resultat_bande, image_date, image_date, resolution,
                            metadata_extra={
                                'cloud_cover': image_info.get('cloud_cover'),
                                'tile_id': tile_id_final,
                                'item_id': image_info.get('item_id'),
                                'cloud_ratio': resultat_bande.get('cloud_ratio'),
                                'cloud_ratio_clp': resultat_bande.get('cloud_ratio_clp'),
                                'cloud_ratio_scl': resultat_bande.get('cloud_ratio_scl')
                            },
                            geometry=geometry
                        )
                        if bande:
                            bandes_telechargees.append(bande)
        
        print(f"Total: {len(bandes_telechargees)} bande(s) téléchargée(s) et référencée(s) dans la DB")
        if perf:
            perf.log("[PERF]")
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
            
            # Sauvegarder le fichier dans le modèle (uniquement si file_path existe)
            import os
            from django.core.files import File
            file_path = resultat_bande.get('file_path')
            
            # Si pas de fichier PNG (save_png=False), on ne sauvegarde pas de fichier
            # Le système utilisera les TIFF via l'endpoint depuis_tiff
            if file_path and os.path.exists(file_path):
                nom_fichier = os.path.basename(file_path)
                relative_path = None
                try:
                    if settings.MEDIA_ROOT and os.path.commonpath([settings.MEDIA_ROOT, file_path]) == settings.MEDIA_ROOT:
                        relative_path = os.path.relpath(file_path, settings.MEDIA_ROOT)
                except Exception:
                    relative_path = None

                if relative_path:
                    # Éviter de recopier le fichier déjà écrit sur disque
                    bande.fichier.name = relative_path
                else:
                    with open(file_path, 'rb') as f:
                        bande.fichier.save(nom_fichier, File(f), save=False)
            else:
                # Pas de fichier PNG, on laisse fichier=None
                # Le serializer utilisera l'endpoint depuis_tiff si tile_id est disponible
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
            
            # Ajouter le tile_id si disponible (depuis resultat_bande ou metadata_extra)
            tile_id = resultat_bande.get('tile_id') or (metadata_extra.get('tile_id') if metadata_extra else None)
            if tile_id:
                metadata['tile_id'] = tile_id
            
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
                model_path = os.path.join(settings.BASE_DIR, "models", "checkpoints", "checkpoint-345")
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
        # Ignorer les libelle_culture qui commencent par "[ML" car ce sont déjà des résultats ML
        # Toujours faire la prédiction si force=True ou si le libelle_culture n'est pas un résultat ML
        libelle_existant = analyse.libelle_culture or ''
        is_resultat_ml = libelle_existant.startswith('[ML') or libelle_existant.startswith('[ML=')
        
        if not force and libelle_existant and libelle_existant != 'Parcelle probable' and is_resultat_ml:
            # Déjà un résultat ML, ne pas refaire sauf si force=True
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

