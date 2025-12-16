"""
Calcul des indices agronomiques à partir des bandes Sentinel-2
"""
import numpy as np
from typing import Dict, Optional, List


def calculate_ndvi(b04: np.ndarray, b08: np.ndarray, eps: float = 1e-8) -> np.ndarray:
    """
    Calcule le NDVI (Normalized Difference Vegetation Index)
    
    NDVI = (NIR - Red) / (NIR + Red)
    
    Args:
        b04: Bande rouge (B04)
        b08: Bande proche infrarouge (B08)
        eps: Petite valeur pour éviter la division par zéro
    
    Returns:
        NDVI normalisé entre -1 et 1
    """
    numerator = b08 - b04
    denominator = b08 + b04 + eps
    ndvi = numerator / denominator
    return np.clip(ndvi, -1.0, 1.0)


def calculate_evi(b02: np.ndarray, b04: np.ndarray, b08: np.ndarray) -> np.ndarray:
    """
    Calcule l'EVI (Enhanced Vegetation Index)
    
    EVI = 2.5 * (NIR - Red) / (NIR + 6*Red - 7.5*Blue + 1)
    
    Args:
        b02: Bande bleue (B02)
        b04: Bande rouge (B04)
        b08: Bande proche infrarouge (B08)
    
    Returns:
        EVI normalisé
    """
    numerator = b08 - b04
    denominator = b08 + 6.0 * b04 - 7.5 * b02 + 1.0
    evi = 2.5 * numerator / denominator
    return np.clip(evi, -1.0, 1.0)


def calculate_ndre(b05: np.ndarray, b08a: np.ndarray, eps: float = 1e-8) -> np.ndarray:
    """
    Calcule le NDRE (Normalized Difference Red Edge)
    
    NDRE = (NIR - RedEdge) / (NIR + RedEdge)
    
    Args:
        b05: Bande red edge (B05)
        b08a: Bande red edge NIR (B08A)
        eps: Petite valeur pour éviter la division par zéro
    
    Returns:
        NDRE normalisé entre -1 et 1
    """
    numerator = b08a - b05
    denominator = b08a + b05 + eps
    ndre = numerator / denominator
    return np.clip(ndre, -1.0, 1.0)


def calculate_ndwi(b03: np.ndarray, b08: np.ndarray, eps: float = 1e-8) -> np.ndarray:
    """
    Calcule le NDWI (Normalized Difference Water Index)
    
    NDWI = (Green - NIR) / (Green + NIR)
    
    Args:
        b03: Bande verte (B03)
        b08: Bande proche infrarouge (B08)
        eps: Petite valeur pour éviter la division par zéro
    
    Returns:
        NDWI normalisé entre -1 et 1
    """
    numerator = b03 - b08
    denominator = b03 + b08 + eps
    ndwi = numerator / denominator
    return np.clip(ndwi, -1.0, 1.0)


def calculate_savi(b04: np.ndarray, b08: np.ndarray, l: float = 0.5, eps: float = 1e-8) -> np.ndarray:
    """
    Calcule le SAVI (Soil Adjusted Vegetation Index)
    
    SAVI = (1 + L) * (NIR - Red) / (NIR + Red + L)
    
    Args:
        b04: Bande rouge (B04)
        b08: Bande proche infrarouge (B08)
        l: Facteur d'ajustement du sol (par défaut 0.5)
        eps: Petite valeur pour éviter la division par zéro
    
    Returns:
        SAVI normalisé
    """
    numerator = (1.0 + l) * (b08 - b04)
    denominator = b08 + b04 + l + eps
    savi = numerator / denominator
    return np.clip(savi, -1.0, 1.0)


def calculate_gci(b02: np.ndarray, b03: np.ndarray, b04: np.ndarray, b08: np.ndarray, eps: float = 1e-8) -> np.ndarray:
    """
    Calcule le GCI (Green Chlorophyll Index)
    
    GCI = (NIR / Green) - 1
    
    Args:
        b02: Bande bleue (B02)
        b03: Bande verte (B03)
        b04: Bande rouge (B04)
        b08: Bande proche infrarouge (B08)
        eps: Petite valeur pour éviter la division par zéro
    
    Returns:
        GCI normalisé
    """
    gci = (b08 / (b03 + eps)) - 1.0
    return np.clip(gci, -1.0, 10.0)  # GCI peut être > 1


def calculate_ndmi(b08: np.ndarray, b11: np.ndarray, eps: float = 1e-8) -> np.ndarray:
    """
    Calcule le NDMI (Normalized Difference Moisture Index)
    
    NDMI = (NIR - SWIR) / (NIR + SWIR)
    
    Args:
        b08: Bande proche infrarouge (B08)
        b11: Bande SWIR (B11)
        eps: Petite valeur pour éviter la division par zéro
    
    Returns:
        NDMI normalisé entre -1 et 1
    """
    numerator = b08 - b11
    denominator = b08 + b11 + eps
    ndmi = numerator / denominator
    return np.clip(ndmi, -1.0, 1.0)


def calculate_ndbi(b08: np.ndarray, b11: np.ndarray, eps: float = 1e-8) -> np.ndarray:
    """
    Calcule le NDBI (Normalized Difference Built-up Index)
    
    NDBI = (SWIR - NIR) / (SWIR + NIR)
    
    Args:
        b08: Bande proche infrarouge (B08)
        b11: Bande SWIR (B11)
        eps: Petite valeur pour éviter la division par zéro
    
    Returns:
        NDBI normalisé entre -1 et 1
    """
    numerator = b11 - b08
    denominator = b11 + b08 + eps
    ndbi = numerator / denominator
    return np.clip(ndbi, -1.0, 1.0)


def calculate_ci_red_edge(b05: np.ndarray, b08: np.ndarray, eps: float = 1e-8) -> np.ndarray:
    """
    Calcule le CI Red Edge (Chlorophyll Index Red Edge)
    
    CI Red Edge = (NIR / RedEdge) - 1
    
    Args:
        b05: Bande red edge (B05)
        b08: Bande proche infrarouge (B08)
        eps: Petite valeur pour éviter la division par zéro
    
    Returns:
        CI Red Edge normalisé
    """
    ci = (b08 / (b05 + eps)) - 1.0
    return np.clip(ci, -1.0, 10.0)


def calculate_arvi(b02: np.ndarray, b04: np.ndarray, b08: np.ndarray, gamma: float = 1.0) -> np.ndarray:
    """
    Calcule l'ARVI (Atmosphere Resistant Vegetation Index)
    
    ARVI = (NIR - (Red - gamma * (Blue - Red))) / (NIR + (Red - gamma * (Blue - Red)))
    
    Args:
        b02: Bande bleue (B02)
        b04: Bande rouge (B04)
        b08: Bande proche infrarouge (B08)
        gamma: Facteur de correction atmosphérique (par défaut 1.0)
    
    Returns:
        ARVI normalisé entre -1 et 1
    """
    rb = b04 - gamma * (b02 - b04)
    numerator = b08 - rb
    denominator = b08 + rb
    arvi = numerator / (denominator + 1e-8)
    return np.clip(arvi, -1.0, 1.0)


def calculate_osavi(b04: np.ndarray, b08: np.ndarray, y: float = 0.16, eps: float = 1e-8) -> np.ndarray:
    """
    Calcule l'OSAVI (Optimized Soil Adjusted Vegetation Index)
    
    OSAVI = (NIR - Red) / (NIR + Red + y)
    
    Args:
        b04: Bande rouge (B04)
        b08: Bande proche infrarouge (B08)
        y: Facteur d'ajustement (par défaut 0.16)
        eps: Petite valeur pour éviter la division par zéro
    
    Returns:
        OSAVI normalisé
    """
    numerator = b08 - b04
    denominator = b08 + b04 + y + eps
    osavi = numerator / denominator
    return np.clip(osavi, -1.0, 1.0)


def calculate_ndvi2(b05: np.ndarray, b08: np.ndarray, eps: float = 1e-8) -> np.ndarray:
    """
    Calcule le NDVI2 (NDVI utilisant la red edge au lieu du rouge)
    
    NDVI2 = (NIR - RedEdge) / (NIR + RedEdge)
    
    Args:
        b05: Bande red edge (B05)
        b08: Bande proche infrarouge (B08)
        eps: Petite valeur pour éviter la division par zéro
    
    Returns:
        NDVI2 normalisé entre -1 et 1
    """
    numerator = b08 - b05
    denominator = b08 + b05 + eps
    ndvi2 = numerator / denominator
    return np.clip(ndvi2, -1.0, 1.0)


def calculate_psri(b04: np.ndarray, b05: np.ndarray, b06: np.ndarray, eps: float = 1e-8) -> np.ndarray:
    """
    Calcule le PSRI (Plant Senescence Reflectance Index)
    
    PSRI = (Red - Blue) / RedEdge
    
    Args:
        b04: Bande rouge (B04)
        b05: Bande red edge (B05)
        b06: Bande red edge (B06) - on utilise B05 si B06 n'est pas disponible
        eps: Petite valeur pour éviter la division par zéro
    
    Returns:
        PSRI normalisé
    """
    red_edge = b06 if b06 is not None else b05
    numerator = b04 - b05  # Utiliser B05 comme proxy pour Blue si nécessaire
    denominator = red_edge + eps
    psri = numerator / denominator
    return np.clip(psri, -5.0, 5.0)


def calculate_all_indices(bandes_dict: Dict[str, np.ndarray], indices_to_calculate: Optional[List[str]] = None) -> Dict[str, np.ndarray]:
    """
    Calcule tous les indices agronomiques à partir d'un dictionnaire de bandes
    
    Args:
        bandes_dict: Dictionnaire avec clés 'B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12'
                    et valeurs = arrays numpy
        indices_to_calculate: Liste des indices à calculer (None = tous les indices disponibles)
    
    Returns:
        Dictionnaire avec les indices calculés
    """
    # Liste de tous les indices disponibles
    all_available_indices = [
        'NDVI', 'EVI', 'NDRE', 'NDWI', 'SAVI', 'GCI', 'NDMI', 'NDBI',
        'CI_Red_Edge', 'ARVI', 'OSAVI', 'NDVI2', 'PSRI'
    ]
    
    # Si aucune liste spécifiée, calculer tous les indices
    if indices_to_calculate is None:
        indices_to_calculate = all_available_indices
    
    indices = {}
    
    # NDVI nécessite B04 et B08
    if 'NDVI' in indices_to_calculate and 'B04' in bandes_dict and 'B08' in bandes_dict:
        indices['NDVI'] = calculate_ndvi(bandes_dict['B04'], bandes_dict['B08'])
    
    # EVI nécessite B02, B04 et B08
    if 'EVI' in indices_to_calculate and 'B02' in bandes_dict and 'B04' in bandes_dict and 'B08' in bandes_dict:
        indices['EVI'] = calculate_evi(bandes_dict['B02'], bandes_dict['B04'], bandes_dict['B08'])
    
    # NDRE nécessite B05 et B08A
    if 'NDRE' in indices_to_calculate and 'B05' in bandes_dict and 'B08A' in bandes_dict:
        indices['NDRE'] = calculate_ndre(bandes_dict['B05'], bandes_dict['B08A'])
    
    # NDWI nécessite B03 et B08
    if 'NDWI' in indices_to_calculate and 'B03' in bandes_dict and 'B08' in bandes_dict:
        indices['NDWI'] = calculate_ndwi(bandes_dict['B03'], bandes_dict['B08'])
    
    # SAVI nécessite B04 et B08
    if 'SAVI' in indices_to_calculate and 'B04' in bandes_dict and 'B08' in bandes_dict:
        indices['SAVI'] = calculate_savi(bandes_dict['B04'], bandes_dict['B08'])
    
    # GCI nécessite B03 et B08
    if 'GCI' in indices_to_calculate and 'B03' in bandes_dict and 'B08' in bandes_dict:
        indices['GCI'] = calculate_gci(bandes_dict.get('B02'), bandes_dict['B03'], 
                                      bandes_dict.get('B04'), bandes_dict['B08'])
    
    # NDMI nécessite B08 et B11
    if 'NDMI' in indices_to_calculate and 'B08' in bandes_dict and 'B11' in bandes_dict:
        indices['NDMI'] = calculate_ndmi(bandes_dict['B08'], bandes_dict['B11'])
    
    # NDBI nécessite B08 et B11
    if 'NDBI' in indices_to_calculate and 'B08' in bandes_dict and 'B11' in bandes_dict:
        indices['NDBI'] = calculate_ndbi(bandes_dict['B08'], bandes_dict['B11'])
    
    # CI Red Edge nécessite B05 et B08
    if 'CI_Red_Edge' in indices_to_calculate and 'B05' in bandes_dict and 'B08' in bandes_dict:
        indices['CI_Red_Edge'] = calculate_ci_red_edge(bandes_dict['B05'], bandes_dict['B08'])
    
    # ARVI nécessite B02, B04 et B08
    if 'ARVI' in indices_to_calculate and 'B02' in bandes_dict and 'B04' in bandes_dict and 'B08' in bandes_dict:
        indices['ARVI'] = calculate_arvi(bandes_dict['B02'], bandes_dict['B04'], bandes_dict['B08'])
    
    # OSAVI nécessite B04 et B08
    if 'OSAVI' in indices_to_calculate and 'B04' in bandes_dict and 'B08' in bandes_dict:
        indices['OSAVI'] = calculate_osavi(bandes_dict['B04'], bandes_dict['B08'])
    
    # NDVI2 nécessite B05 et B08
    if 'NDVI2' in indices_to_calculate and 'B05' in bandes_dict and 'B08' in bandes_dict:
        indices['NDVI2'] = calculate_ndvi2(bandes_dict['B05'], bandes_dict['B08'])
    
    # PSRI nécessite B04, B05 et B06
    if 'PSRI' in indices_to_calculate and 'B04' in bandes_dict and 'B05' in bandes_dict and 'B06' in bandes_dict:
        indices['PSRI'] = calculate_psri(bandes_dict['B04'], bandes_dict['B05'], bandes_dict['B06'])
    
    return indices


def get_num_indices_channels(indices_dict: Dict[str, np.ndarray]) -> int:
    """
    Retourne le nombre de channels d'indices calculés
    
    Args:
        indices_dict: Dictionnaire d'indices
    
    Returns:
        Nombre d'indices calculés
    """
    return len(indices_dict)


def normalize_indices_for_model(indices: Dict[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """
    Normalise les indices pour qu'ils soient dans la plage [0, 1] pour le modèle
    
    Les indices sont normalement dans [-1, 1] ou autres plages, on les transforme en [0, 1]
    
    Args:
        indices: Dictionnaire d'indices
    
    Returns:
        Dictionnaire d'indices normalisés
    """
    normalized = {}
    for name, values in indices.items():
        # Normaliser selon le type d'indice
        if name in ['GCI', 'CI_Red_Edge']:
            # Ces indices peuvent être > 1, on les normalise différemment
            # Clipper à une plage raisonnable puis normaliser
            clipped = np.clip(values, -1.0, 10.0)
            normalized[name] = (clipped + 1.0) / 11.0  # Normaliser de [-1, 10] vers [0, 1]
        elif name == 'PSRI':
            # PSRI peut être négatif ou positif avec une large plage
            clipped = np.clip(values, -5.0, 5.0)
            normalized[name] = (clipped + 5.0) / 10.0  # Normaliser de [-5, 5] vers [0, 1]
        else:
            # Pour la plupart des indices, normaliser de [-1, 1] vers [0, 1]
            normalized[name] = (values + 1.0) / 2.0
    return normalized


def get_default_indices_list() -> List[str]:
    """
    Retourne la liste des indices par défaut à calculer
    
    Returns:
        Liste des noms d'indices
    """
    return [
        'NDVI', 'EVI', 'NDRE', 'NDWI', 'SAVI', 'GCI', 'NDMI', 'NDBI',
        'CI_Red_Edge', 'ARVI', 'OSAVI', 'NDVI2', 'PSRI'
    ]

