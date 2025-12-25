"""
Calcul des indices agronomiques et phénologiques à partir des bandes Sentinel-2.

Ce module fournit des fonctions pour calculer les indices de végétation
et autres indices agronomiques couramment utilisés en agriculture de précision.
"""
import numpy as np


def calculate_ndvi(b04, b08):
    """
    Calcule l'indice NDVI (Normalized Difference Vegetation Index).
    
    NDVI = (NIR - Red) / (NIR + Red)
    Range: -1 à 1 (végétation saine: 0.2 à 0.8)
    
    Args:
        b04: Bande rouge (B04) - numpy array
        b08: Bande proche infrarouge (B08) - numpy array
    
    Returns:
        Array numpy avec les valeurs NDVI
    """
    denominator = b08 + b04
    # Éviter la division par zéro
    ndvi = np.where(denominator != 0, (b08 - b04) / denominator, 0)
    # Clamp entre -1 et 1
    ndvi = np.clip(ndvi, -1.0, 1.0)
    return ndvi


def calculate_evi(b02, b04, b08):
    """
    Calcule l'indice EVI (Enhanced Vegetation Index).
    
    EVI = 2.5 * ((NIR - Red) / (NIR + 6*Red - 7.5*Blue + 1))
    Range: -1 à 1 (végétation saine: 0.2 à 0.8)
    
    Args:
        b02: Bande bleue (B02) - numpy array
        b04: Bande rouge (B04) - numpy array
        b08: Bande proche infrarouge (B08) - numpy array
    
    Returns:
        Array numpy avec les valeurs EVI
    """
    denominator = b08 + 6 * b04 - 7.5 * b02 + 1
    evi = np.where(denominator != 0, 2.5 * (b08 - b04) / denominator, 0)
    evi = np.clip(evi, -1.0, 1.0)
    return evi


def calculate_ndwi(b03, b08):
    """
    Calcule l'indice NDWI (Normalized Difference Water Index).
    
    NDWI = (Green - NIR) / (Green + NIR)
    Range: -1 à 1 (eau: > 0.3)
    
    Args:
        b03: Bande verte (B03) - numpy array
        b08: Bande proche infrarouge (B08) - numpy array
    
    Returns:
        Array numpy avec les valeurs NDWI
    """
    denominator = b03 + b08
    ndwi = np.where(denominator != 0, (b03 - b08) / denominator, 0)
    ndwi = np.clip(ndwi, -1.0, 1.0)
    return ndwi


def calculate_gndvi(b03, b08):
    """
    Calcule l'indice GNDVI (Green Normalized Difference Vegetation Index).
    
    GNDVI = (NIR - Green) / (NIR + Green)
    Range: -1 à 1
    
    Args:
        b03: Bande verte (B03) - numpy array
        b08: Bande proche infrarouge (B08) - numpy array
    
    Returns:
        Array numpy avec les valeurs GNDVI
    """
    denominator = b08 + b03
    gndvi = np.where(denominator != 0, (b08 - b03) / denominator, 0)
    gndvi = np.clip(gndvi, -1.0, 1.0)
    return gndvi


def calculate_ndre(b05, b08):
    """
    Calcule l'indice NDRE (Normalized Difference Red Edge).
    
    NDRE = (NIR - Red Edge) / (NIR + Red Edge)
    Range: -1 à 1
    Utile pour détecter le stress azoté
    
    Args:
        b05: Bande red edge (B05) - numpy array
        b08: Bande proche infrarouge (B08) - numpy array
    
    Returns:
        Array numpy avec les valeurs NDRE
    """
    denominator = b08 + b05
    ndre = np.where(denominator != 0, (b08 - b05) / denominator, 0)
    ndre = np.clip(ndre, -1.0, 1.0)
    return ndre


def calculate_ndmi(b08, b11):
    """
    Calcule l'indice NDMI (Normalized Difference Moisture Index).
    
    NDMI = (NIR - SWIR) / (NIR + SWIR)
    Range: -1 à 1
    Utile pour détecter le stress hydrique
    
    Args:
        b08: Bande proche infrarouge (B08) - numpy array
        b11: Bande SWIR (B11) - numpy array
    
    Returns:
        Array numpy avec les valeurs NDMI
    """
    denominator = b08 + b11
    ndmi = np.where(denominator != 0, (b08 - b11) / denominator, 0)
    ndmi = np.clip(ndmi, -1.0, 1.0)
    return ndmi


def calculate_savi(b04, b08, l=0.5):
    """
    Calcule l'indice SAVI (Soil-Adjusted Vegetation Index).
    
    SAVI = ((NIR - Red) / (NIR + Red + L)) * (1 + L)
    L = facteur de correction du sol (0.5 par défaut)
    Range: -1 à 1
    
    Args:
        b04: Bande rouge (B04) - numpy array
        b08: Bande proche infrarouge (B08) - numpy array
        l: Facteur de correction du sol (défaut: 0.5)
    
    Returns:
        Array numpy avec les valeurs SAVI
    """
    denominator = b08 + b04 + l
    savi = np.where(denominator != 0, ((b08 - b04) / denominator) * (1 + l), 0)
    savi = np.clip(savi, -1.0, 1.0)
    return savi


def calculate_all_indices(bandes_dict):
    """
    Calcule tous les indices agronomiques disponibles à partir des bandes Sentinel-2.
    
    Args:
        bandes_dict: Dictionnaire avec les bandes Sentinel-2
                    Clés: 'B02', 'B03', 'B04', 'B05', 'B08', 'B11', etc.
                    Valeurs: Arrays numpy avec les valeurs de réflectance (0-1)
    
    Returns:
        Dictionnaire avec les indices calculés:
        {
            'NDVI': array,
            'EVI': array,
            'NDWI': array,
            'GNDVI': array,
            'NDRE': array (si B05 disponible),
            'NDMI': array (si B11 disponible),
            'SAVI': array,
            ...
        }
    """
    indices = {}
    
    # Vérifier que les bandes essentielles sont présentes
    if 'B04' not in bandes_dict or 'B08' not in bandes_dict:
        print("⚠️ Bandes B04 (Red) ou B08 (NIR) manquantes, impossible de calculer les indices")
        return indices
    
    b04 = bandes_dict['B04']
    b08 = bandes_dict['B08']
    
    # NDVI - toujours disponible si B04 et B08 sont présents
    try:
        indices['NDVI'] = calculate_ndvi(b04, b08)
    except Exception as e:
        print(f"⚠️ Erreur lors du calcul de NDVI: {e}")
    
    # EVI - nécessite B02, B04, B08
    if 'B02' in bandes_dict:
        try:
            b02 = bandes_dict['B02']
            indices['EVI'] = calculate_evi(b02, b04, b08)
        except Exception as e:
            print(f"⚠️ Erreur lors du calcul de EVI: {e}")
    
    # NDWI - nécessite B03, B08
    if 'B03' in bandes_dict:
        try:
            b03 = bandes_dict['B03']
            indices['NDWI'] = calculate_ndwi(b03, b08)
        except Exception as e:
            print(f"⚠️ Erreur lors du calcul de NDWI: {e}")
        
        # GNDVI - nécessite B03, B08
        try:
            indices['GNDVI'] = calculate_gndvi(b03, b08)
        except Exception as e:
            print(f"⚠️ Erreur lors du calcul de GNDVI: {e}")
    
    # NDRE - nécessite B05, B08
    if 'B05' in bandes_dict:
        try:
            b05 = bandes_dict['B05']
            indices['NDRE'] = calculate_ndre(b05, b08)
        except Exception as e:
            print(f"⚠️ Erreur lors du calcul de NDRE: {e}")
    
    # NDMI - nécessite B08, B11
    if 'B11' in bandes_dict:
        try:
            b11 = bandes_dict['B11']
            indices['NDMI'] = calculate_ndmi(b08, b11)
        except Exception as e:
            print(f"⚠️ Erreur lors du calcul de NDMI: {e}")
    
    # SAVI - nécessite B04, B08
    try:
        indices['SAVI'] = calculate_savi(b04, b08)
    except Exception as e:
        print(f"⚠️ Erreur lors du calcul de SAVI: {e}")
    
    return indices


def normalize_indices_for_model(indices_dict):
    """
    Normalise les indices pour l'entrée dans un modèle ML.
    
    Les indices sont normalisés entre 0 et 1 pour une meilleure convergence
    du modèle. La formule utilisée est: (x + 1) / 2 pour transformer
    les valeurs de [-1, 1] vers [0, 1].
    
    Args:
        indices_dict: Dictionnaire avec les indices calculés (valeurs entre -1 et 1)
    
    Returns:
        Dictionnaire avec les indices normalisés (0-1)
    """
    normalized = {}
    
    for idx_name, idx_array in indices_dict.items():
        if idx_array is None:
            continue
        
        # Normaliser entre 0 et 1 (les indices sont généralement entre -1 et 1)
        # Formule: (x - (-1)) / (1 - (-1)) = (x + 1) / 2
        normalized_array = (idx_array + 1.0) / 2.0
        normalized_array = np.clip(normalized_array, 0.0, 1.0)
        normalized[idx_name] = normalized_array
    
    return normalized


def get_default_indices_list():
    """
    Retourne la liste des indices par défaut attendus par le modèle ML.
    
    Returns:
        Liste des noms d'indices par défaut
    """
    return [
        'NDVI',
        'EVI',
        'NDWI',
        'GNDVI',
        'NDRE',
        'NDMI',
        'SAVI'
    ]
