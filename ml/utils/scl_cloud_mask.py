"""
Gestion du masque de nuages basé sur la bande SCL (Scene Classification Layer)
Utilise les classes SCL pour identifier et masquer les pixels nuageux
"""
import numpy as np
from typing import Optional, Tuple
from PIL import Image
import os


# Classes SCL selon la documentation Sentinel-2
# Source: https://custom-scripts.sentinel-hub.com/custom-scripts/sentinel-2/scene-classification/
SCL_CLASSES = {
    0: 'NO_DATA',
    1: 'SATURATED_OR_DEFECTIVE',
    2: 'DARK_AREA_PIXELS',
    3: 'CLOUD_SHADOWS',
    4: 'VEGETATION',
    5: 'NOT_VEGETATED',
    6: 'WATER',
    7: 'UNCLASSIFIED',
    8: 'CLOUD_MEDIUM_PROBABILITY',
    9: 'CLOUD_HIGH_PROBABILITY',
    10: 'THIN_CIRRUS',
    11: 'SNOW_ICE',
}

# Classes à masquer (nuages et ombres)
CLOUD_CLASSES = [3,  # Cloud shadows
                 8,  # Cloud medium probability
                 9,  # Cloud high probability
                 10,  # Thin cirrus
                 ]

# Classes à masquer strictement (pour l'apprentissage)
STRICT_CLOUD_CLASSES = [3, 8, 9, 10, 11]  # Inclut aussi snow/ice pour être sûr


def load_scl_band(scl_path: str, target_size: Optional[Tuple[int, int]] = None) -> Optional[np.ndarray]:
    """
    Charge la bande SCL depuis un fichier
    
    Args:
        scl_path: Chemin vers le fichier SCL
        target_size: Taille cible (H, W) pour redimensionner (optionnel)
    
    Returns:
        Array numpy avec les valeurs SCL ou None si erreur
    """
    if not scl_path or not os.path.exists(scl_path):
        return None
    
    try:
        img = Image.open(scl_path)
        # SCL est généralement en mode 'L' (grayscale) ou 'P' (palette)
        if img.mode != 'L':
            img = img.convert('L')
        
        scl_array = np.array(img, dtype=np.uint8)
        
        # Redimensionner si nécessaire
        if target_size and scl_array.shape[:2] != target_size:
            img_resized = img.resize(target_size, Image.NEAREST)  # NEAREST pour préserver les valeurs discrètes
            scl_array = np.array(img_resized, dtype=np.uint8)
        
        return scl_array
    except Exception as e:
        print(f"⚠️ Erreur lors du chargement de SCL depuis {scl_path}: {e}")
        return None


def create_cloud_mask(scl_array: np.ndarray, strict: bool = False) -> np.ndarray:
    """
    Crée un masque binaire pour les pixels nuageux
    
    Args:
        scl_array: Array SCL avec valeurs de classe
        strict: Si True, utilise STRICT_CLOUD_CLASSES, sinon CLOUD_CLASSES
    
    Returns:
        Masque binaire (1 = pixel valide, 0 = pixel nuageux à masquer)
    """
    if scl_array is None:
        # Si pas de SCL, retourner un masque valide partout
        return np.ones_like(scl_array, dtype=np.float32) if scl_array is not None else None
    
    mask = np.ones_like(scl_array, dtype=np.float32)
    
    # Classes à masquer
    classes_to_mask = STRICT_CLOUD_CLASSES if strict else CLOUD_CLASSES
    
    # Marquer les pixels nuageux comme 0
    for cloud_class in classes_to_mask:
        mask[scl_array == cloud_class] = 0.0
    
    return mask


def apply_cloud_mask(band_array: np.ndarray, cloud_mask: np.ndarray, 
                     fill_value: float = 0.0) -> np.ndarray:
    """
    Applique le masque de nuages à une bande
    
    Args:
        band_array: Array de la bande (2D: H, W)
        cloud_mask: Masque binaire (1 = valide, 0 = nuageux) (2D: H, W)
        fill_value: Valeur à utiliser pour les pixels masqués
    
    Returns:
        Bande avec les pixels nuageux remplacés par fill_value
    """
    if cloud_mask is None:
        return band_array
    
    # S'assurer que les dimensions sont compatibles
    if band_array.shape != cloud_mask.shape:
        # Redimensionner le masque si nécessaire (utiliser PIL pour plus de précision)
        from PIL import Image
        mask_img = Image.fromarray((cloud_mask * 255).astype(np.uint8), mode='L')
        mask_img = mask_img.resize((band_array.shape[1], band_array.shape[0]), Image.NEAREST)
        cloud_mask = np.array(mask_img, dtype=np.float32) / 255.0
    
    # Appliquer le masque (2D: H, W)
    masked = band_array * cloud_mask + fill_value * (1 - cloud_mask)
    
    return masked.astype(band_array.dtype)


def get_cloud_coverage(scl_array: np.ndarray, strict: bool = False) -> float:
    """
    Calcule le pourcentage de couverture nuageuse
    
    Args:
        scl_array: Array SCL
        strict: Si True, utilise STRICT_CLOUD_CLASSES
    
    Returns:
        Pourcentage de pixels nuageux (0-100)
    """
    if scl_array is None:
        return 0.0
    
    mask = create_cloud_mask(scl_array, strict=strict)
    cloud_pixels = np.sum(mask == 0)
    total_pixels = mask.size
    
    if total_pixels == 0:
        return 0.0
    
    return (cloud_pixels / total_pixels) * 100.0


def filter_by_cloud_coverage(scl_path: str, max_cloud_coverage: float = 20.0, 
                             strict: bool = False) -> bool:
    """
    Vérifie si une image passe le filtre de couverture nuageuse
    
    Args:
        scl_path: Chemin vers le fichier SCL
        max_cloud_coverage: Pourcentage maximum de nuages accepté
        strict: Si True, utilise STRICT_CLOUD_CLASSES
    
    Returns:
        True si l'image passe le filtre, False sinon
    """
    scl_array = load_scl_band(scl_path)
    if scl_array is None:
        return False  # Si pas de SCL, on rejette par sécurité
    
    coverage = get_cloud_coverage(scl_array, strict=strict)
    return coverage <= max_cloud_coverage

