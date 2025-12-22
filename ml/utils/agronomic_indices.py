"""
Module pour le calcul des indices phénologiques et agronomiques à partir des bandes Sentinel-2

Ce module fournit des fonctions pour calculer tous les indices possibles à partir des bandes spectrales
Sentinel-2, incluant les indices de végétation, d'eau, de sol, et phénologiques.
"""
import numpy as np
from typing import Dict, List, Optional


def calculate_ndvi(nir: np.ndarray, red: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Vegetation Index
    NDVI = (NIR - Red) / (NIR + Red)
    Range: -1 to 1
    """
    denominator = nir + red
    return np.where(denominator != 0, (nir - red) / denominator, 0)


def calculate_evi(nir: np.ndarray, red: np.ndarray, blue: np.ndarray) -> np.ndarray:
    """
    Enhanced Vegetation Index
    EVI = 2.5 * (NIR - Red) / (NIR + 6*Red - 7.5*Blue + 1)
    Range: -1 to 1
    """
    denominator = nir + 6 * red - 7.5 * blue + 1
    return np.where(denominator != 0, 2.5 * (nir - red) / denominator, 0)


def calculate_evi2(nir: np.ndarray, red: np.ndarray) -> np.ndarray:
    """
    Enhanced Vegetation Index 2 (sans bande bleue)
    EVI2 = 2.5 * (NIR - Red) / (NIR + 2.4*Red + 1)
    Range: -1 to 1
    """
    denominator = nir + 2.4 * red + 1
    return np.where(denominator != 0, 2.5 * (nir - red) / denominator, 0)


def calculate_savi(nir: np.ndarray, red: np.ndarray, l: float = 0.5) -> np.ndarray:
    """
    Soil-Adjusted Vegetation Index
    SAVI = (NIR - Red) / (NIR + Red + L) * (1 + L)
    L = 0.5 (facteur de correction du sol)
    Range: -1 to 1
    """
    denominator = nir + red + l
    return np.where(denominator != 0, (nir - red) / denominator * (1 + l), 0)


def calculate_ndwi(nir: np.ndarray, swir: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Water Index
    NDWI = (NIR - SWIR) / (NIR + SWIR)
    Range: -1 to 1
    """
    denominator = nir + swir
    return np.where(denominator != 0, (nir - swir) / denominator, 0)


def calculate_ndwi2(green: np.ndarray, nir: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Water Index 2 (McFeeters)
    NDWI2 = (Green - NIR) / (Green + NIR)
    Range: -1 to 1
    """
    denominator = green + nir
    return np.where(denominator != 0, (green - nir) / denominator, 0)


def calculate_mndwi(green: np.ndarray, swir: np.ndarray) -> np.ndarray:
    """
    Modified Normalized Difference Water Index
    MNDWI = (Green - SWIR) / (Green + SWIR)
    Range: -1 to 1
    """
    denominator = green + swir
    return np.where(denominator != 0, (green - swir) / denominator, 0)


def calculate_ndre(nir: np.ndarray, red_edge: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Red Edge
    NDRE = (NIR - RedEdge) / (NIR + RedEdge)
    Range: -1 to 1
    """
    denominator = nir + red_edge
    return np.where(denominator != 0, (nir - red_edge) / denominator, 0)


def calculate_ndre1(nir: np.ndarray, b05: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Red Edge 1 (B05)
    NDRE1 = (NIR - B05) / (NIR + B05)
    Range: -1 to 1
    """
    return calculate_ndre(nir, b05)


def calculate_ndre2(nir: np.ndarray, b06: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Red Edge 2 (B06)
    NDRE2 = (NIR - B06) / (NIR + B06)
    Range: -1 to 1
    """
    return calculate_ndre(nir, b06)


def calculate_ndre3(nir: np.ndarray, b07: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Red Edge 3 (B07)
    NDRE3 = (NIR - B07) / (NIR + B07)
    Range: -1 to 1
    """
    return calculate_ndre(nir, b07)


def calculate_ndre4(nir: np.ndarray, b08a: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Red Edge 4 (B08A)
    NDRE4 = (NIR - B08A) / (NIR + B08A)
    Range: -1 to 1
    """
    return calculate_ndre(nir, b08a)


def calculate_gci(green: np.ndarray, nir: np.ndarray) -> np.ndarray:
    """
    Green Chlorophyll Index
    GCI = (NIR / Green) - 1
    Range: -1 to inf
    """
    return np.where(green != 0, (nir / green) - 1, 0)


def calculate_reci(nir: np.ndarray, red_edge: np.ndarray) -> np.ndarray:
    """
    Red Edge Chlorophyll Index
    RECI = (NIR / RedEdge) - 1
    Range: -1 to inf
    """
    return np.where(red_edge != 0, (nir / red_edge) - 1, 0)


def calculate_reci1(nir: np.ndarray, b05: np.ndarray) -> np.ndarray:
    """Red Edge Chlorophyll Index 1 (B05)"""
    return calculate_reci(nir, b05)


def calculate_reci2(nir: np.ndarray, b06: np.ndarray) -> np.ndarray:
    """Red Edge Chlorophyll Index 2 (B06)"""
    return calculate_reci(nir, b06)


def calculate_reci3(nir: np.ndarray, b07: np.ndarray) -> np.ndarray:
    """Red Edge Chlorophyll Index 3 (B07)"""
    return calculate_reci(nir, b07)


def calculate_ndmi(nir: np.ndarray, swir: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Moisture Index
    NDMI = (NIR - SWIR) / (NIR + SWIR)
    Range: -1 to 1
    """
    return calculate_ndwi(nir, swir)  # Même formule que NDWI


def calculate_ndsi(swir1: np.ndarray, swir2: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Snow Index
    NDSI = (SWIR1 - SWIR2) / (SWIR1 + SWIR2)
    Range: -1 to 1
    """
    denominator = swir1 + swir2
    return np.where(denominator != 0, (swir1 - swir2) / denominator, 0)


def calculate_bsi(red: np.ndarray, blue: np.ndarray, nir: np.ndarray, swir: np.ndarray) -> np.ndarray:
    """
    Bare Soil Index
    BSI = ((SWIR + Red) - (NIR + Blue)) / ((SWIR + Red) + (NIR + Blue))
    Range: -1 to 1
    """
    numerator = (swir + red) - (nir + blue)
    denominator = (swir + red) + (nir + blue)
    return np.where(denominator != 0, numerator / denominator, 0)


def calculate_ndbi(nir: np.ndarray, swir: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Built-up Index
    NDBI = (SWIR - NIR) / (SWIR + NIR)
    Range: -1 to 1
    """
    denominator = swir + nir
    return np.where(denominator != 0, (swir - nir) / denominator, 0)


def calculate_ndvi_re1(red_edge1: np.ndarray, red: np.ndarray) -> np.ndarray:
    """
    NDVI using Red Edge 1
    NDVI_RE1 = (RedEdge1 - Red) / (RedEdge1 + Red)
    Range: -1 to 1
    """
    denominator = red_edge1 + red
    return np.where(denominator != 0, (red_edge1 - red) / denominator, 0)


def calculate_ndvi_re2(red_edge2: np.ndarray, red: np.ndarray) -> np.ndarray:
    """
    NDVI using Red Edge 2
    NDVI_RE2 = (RedEdge2 - Red) / (RedEdge2 + Red)
    Range: -1 to 1
    """
    denominator = red_edge2 + red
    return np.where(denominator != 0, (red_edge2 - red) / denominator, 0)


def calculate_ndvi_re3(red_edge3: np.ndarray, red: np.ndarray) -> np.ndarray:
    """
    NDVI using Red Edge 3
    NDVI_RE3 = (RedEdge3 - Red) / (RedEdge3 + Red)
    Range: -1 to 1
    """
    denominator = red_edge3 + red
    return np.where(denominator != 0, (red_edge3 - red) / denominator, 0)


def calculate_psri(red: np.ndarray, green: np.ndarray, red_edge: np.ndarray) -> np.ndarray:
    """
    Plant Senescence Reflectance Index
    PSRI = (Red - Green) / RedEdge
    Range: -inf to inf
    """
    return np.where(red_edge != 0, (red - green) / red_edge, 0)


def calculate_psri1(red: np.ndarray, green: np.ndarray, b05: np.ndarray) -> np.ndarray:
    """Plant Senescence Reflectance Index 1 (B05)"""
    return calculate_psri(red, green, b05)


def calculate_psri2(red: np.ndarray, green: np.ndarray, b06: np.ndarray) -> np.ndarray:
    """Plant Senescence Reflectance Index 2 (B06)"""
    return calculate_psri(red, green, b06)


def calculate_psri3(red: np.ndarray, green: np.ndarray, b07: np.ndarray) -> np.ndarray:
    """Plant Senescence Reflectance Index 3 (B07)"""
    return calculate_psri(red, green, b07)


def calculate_ari(green: np.ndarray, red_edge: np.ndarray) -> np.ndarray:
    """
    Anthocyanin Reflectance Index
    ARI = (1 / Green) - (1 / RedEdge)
    Range: -inf to inf
    """
    green_inv = np.where(green != 0, 1 / green, 0)
    red_edge_inv = np.where(red_edge != 0, 1 / red_edge, 0)
    return green_inv - red_edge_inv


def calculate_ari1(green: np.ndarray, b05: np.ndarray) -> np.ndarray:
    """Anthocyanin Reflectance Index 1 (B05)"""
    return calculate_ari(green, b05)


def calculate_ari2(green: np.ndarray, b06: np.ndarray) -> np.ndarray:
    """Anthocyanin Reflectance Index 2 (B06)"""
    return calculate_ari(green, b06)


def calculate_ari3(green: np.ndarray, b07: np.ndarray) -> np.ndarray:
    """Anthocyanin Reflectance Index 3 (B07)"""
    return calculate_ari(green, b07)


def calculate_cari(red_edge: np.ndarray, red: np.ndarray, green: np.ndarray) -> np.ndarray:
    """
    Chlorophyll Absorption Ratio Index
    CARI = ((RedEdge - Red) / 150) - ((RedEdge - Green) / 50)
    Range: -inf to inf
    """
    term1 = (red_edge - red) / 150.0
    term2 = (red_edge - green) / 50.0
    return term1 - term2


def calculate_cari1(b05: np.ndarray, red: np.ndarray, green: np.ndarray) -> np.ndarray:
    """Chlorophyll Absorption Ratio Index 1 (B05)"""
    return calculate_cari(b05, red, green)


def calculate_cari2(b06: np.ndarray, red: np.ndarray, green: np.ndarray) -> np.ndarray:
    """Chlorophyll Absorption Ratio Index 2 (B06)"""
    return calculate_cari(b06, red, green)


def calculate_cari3(b07: np.ndarray, red: np.ndarray, green: np.ndarray) -> np.ndarray:
    """Chlorophyll Absorption Ratio Index 3 (B07)"""
    return calculate_cari(b07, red, green)


def calculate_mtci(nir: np.ndarray, red_edge1: np.ndarray, red_edge2: np.ndarray) -> np.ndarray:
    """
    MERIS Terrestrial Chlorophyll Index
    MTCI = (NIR - RedEdge1) / (RedEdge1 - RedEdge2)
    Range: -inf to inf
    """
    denominator = red_edge1 - red_edge2
    return np.where(denominator != 0, (nir - red_edge1) / denominator, 0)


def calculate_mtci_s2(nir: np.ndarray, b05: np.ndarray, b06: np.ndarray) -> np.ndarray:
    """MERIS Terrestrial Chlorophyll Index for Sentinel-2"""
    return calculate_mtci(nir, b05, b06)


def calculate_ci_red_edge(red_edge: np.ndarray, red: np.ndarray) -> np.ndarray:
    """
    Chlorophyll Index Red Edge
    CI_RedEdge = (RedEdge / Red) - 1
    Range: -1 to inf
    """
    return np.where(red != 0, (red_edge / red) - 1, 0)


def calculate_ci_red_edge1(b05: np.ndarray, red: np.ndarray) -> np.ndarray:
    """Chlorophyll Index Red Edge 1 (B05)"""
    return calculate_ci_red_edge(b05, red)


def calculate_ci_red_edge2(b06: np.ndarray, red: np.ndarray) -> np.ndarray:
    """Chlorophyll Index Red Edge 2 (B06)"""
    return calculate_ci_red_edge(b06, red)


def calculate_ci_red_edge3(b07: np.ndarray, red: np.ndarray) -> np.ndarray:
    """Chlorophyll Index Red Edge 3 (B07)"""
    return calculate_ci_red_edge(b07, red)


def calculate_ndci(red: np.ndarray, red_edge: np.ndarray) -> np.ndarray:
    """
    Normalized Difference Chlorophyll Index
    NDCI = (RedEdge - Red) / (RedEdge + Red)
    Range: -1 to 1
    """
    denominator = red_edge + red
    return np.where(denominator != 0, (red_edge - red) / denominator, 0)


def calculate_ndci1(b05: np.ndarray, red: np.ndarray) -> np.ndarray:
    """Normalized Difference Chlorophyll Index 1 (B05)"""
    return calculate_ndci(red, b05)


def calculate_ndci2(b06: np.ndarray, red: np.ndarray) -> np.ndarray:
    """Normalized Difference Chlorophyll Index 2 (B06)"""
    return calculate_ndci(red, b06)


def calculate_ndci3(b07: np.ndarray, red: np.ndarray) -> np.ndarray:
    """Normalized Difference Chlorophyll Index 3 (B07)"""
    return calculate_ndci(red, b07)


def calculate_s2rep(nir: np.ndarray, red: np.ndarray, red_edge1: np.ndarray, red_edge2: np.ndarray) -> np.ndarray:
    """
    Sentinel-2 Red Edge Position
    S2REP = 705 + 35 * (((NIR + Red) / 2 - RedEdge1) / (RedEdge2 - RedEdge1))
    Range: ~700-750 nm
    """
    numerator = (nir + red) / 2.0 - red_edge1
    denominator = red_edge2 - red_edge1
    return np.where(denominator != 0, 705 + 35 * (numerator / denominator), 705)


def calculate_s2rep_s2(nir: np.ndarray, red: np.ndarray, b05: np.ndarray, b06: np.ndarray) -> np.ndarray:
    """Sentinel-2 Red Edge Position"""
    return calculate_s2rep(nir, red, b05, b06)


def calculate_all_indices(bandes: Dict[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """
    Calcule tous les indices possibles à partir des bandes disponibles
    
    Args:
        bandes: Dictionnaire avec les bandes spectrales (B02, B03, B04, B05, B06, B07, B08, B08A, B11, B12)
                Les valeurs doivent être des arrays numpy de réflectance (0-1)
    
    Returns:
        Dictionnaire avec tous les indices calculés
    """
    indices = {}
    
    # Extraire les bandes nécessaires
    blue = bandes.get('B02')
    green = bandes.get('B03')
    red = bandes.get('B04')
    b05 = bandes.get('B05')
    b06 = bandes.get('B06')
    b07 = bandes.get('B07')
    nir = bandes.get('B08')
    # Vérifier explicitement None pour éviter l'erreur avec les arrays numpy
    b08a = bandes.get('B08A')
    if b08a is None:
        b08a = bandes.get('B8A')
    swir1 = bandes.get('B11')
    swir2 = bandes.get('B12')
    
    # Indices de base nécessitant NIR et Red
    if nir is not None and red is not None:
        indices['NDVI'] = calculate_ndvi(nir, red)
        indices['EVI2'] = calculate_evi2(nir, red)
        indices['SAVI'] = calculate_savi(nir, red)
    
    # EVI nécessite Blue
    if nir is not None and red is not None and blue is not None:
        indices['EVI'] = calculate_evi(nir, red, blue)
    
    # Indices d'eau
    if nir is not None and swir1 is not None:
        indices['NDWI'] = calculate_ndwi(nir, swir1)
        indices['NDMI'] = calculate_ndmi(nir, swir1)
    
    if green is not None and nir is not None:
        indices['NDWI2'] = calculate_ndwi2(green, nir)
    
    if green is not None and swir1 is not None:
        indices['MNDWI'] = calculate_mndwi(green, swir1)
    
    # Indices Red Edge
    if nir is not None and b05 is not None:
        indices['NDRE1'] = calculate_ndre1(nir, b05)
        indices['RECI1'] = calculate_reci1(nir, b05)
        indices['CI_RedEdge1'] = calculate_ci_red_edge1(b05, red) if red is not None else None
        indices['NDCI1'] = calculate_ndci1(b05, red) if red is not None else None
        indices['NDVI_RE1'] = calculate_ndvi_re1(b05, red) if red is not None else None
        indices['PSRI1'] = calculate_psri1(red, green, b05) if red is not None and green is not None else None
        indices['ARI1'] = calculate_ari1(green, b05) if green is not None else None
        indices['CARI1'] = calculate_cari1(b05, red, green) if red is not None and green is not None else None
    
    if nir is not None and b06 is not None:
        indices['NDRE2'] = calculate_ndre2(nir, b06)
        indices['RECI2'] = calculate_reci2(nir, b06)
        indices['CI_RedEdge2'] = calculate_ci_red_edge2(b06, red) if red is not None else None
        indices['NDCI2'] = calculate_ndci2(b06, red) if red is not None else None
        indices['NDVI_RE2'] = calculate_ndvi_re2(b06, red) if red is not None else None
        indices['PSRI2'] = calculate_psri2(red, green, b06) if red is not None and green is not None else None
        indices['ARI2'] = calculate_ari2(green, b06) if green is not None else None
        indices['CARI2'] = calculate_cari2(b06, red, green) if red is not None and green is not None else None
    
    if nir is not None and b07 is not None:
        indices['NDRE3'] = calculate_ndre3(nir, b07)
        indices['RECI3'] = calculate_reci3(nir, b07)
        indices['CI_RedEdge3'] = calculate_ci_red_edge3(b07, red) if red is not None else None
        indices['NDCI3'] = calculate_ndci3(b07, red) if red is not None else None
        indices['NDVI_RE3'] = calculate_ndvi_re3(b07, red) if red is not None else None
        indices['PSRI3'] = calculate_psri3(red, green, b07) if red is not None and green is not None else None
        indices['ARI3'] = calculate_ari3(green, b07) if green is not None else None
        indices['CARI3'] = calculate_cari3(b07, red, green) if red is not None and green is not None else None
    
    if nir is not None and b08a is not None:
        indices['NDRE4'] = calculate_ndre4(nir, b08a)
    
    # MTCI nécessite NIR, B05 et B06
    if nir is not None and b05 is not None and b06 is not None:
        indices['MTCI'] = calculate_mtci_s2(nir, b05, b06)
    
    # S2REP nécessite NIR, Red, B05 et B06
    if nir is not None and red is not None and b05 is not None and b06 is not None:
        indices['S2REP'] = calculate_s2rep_s2(nir, red, b05, b06)
    
    # Indices de chlorophylle
    if green is not None and nir is not None:
        indices['GCI'] = calculate_gci(green, nir)
    
    # Indices de sol
    if red is not None and blue is not None and nir is not None and swir1 is not None:
        indices['BSI'] = calculate_bsi(red, blue, nir, swir1)
    
    if nir is not None and swir1 is not None:
        indices['NDBI'] = calculate_ndbi(nir, swir1)
    
    # Indices de neige
    if swir1 is not None and swir2 is not None:
        indices['NDSI'] = calculate_ndsi(swir1, swir2)
    
    # Nettoyer les indices None
    indices = {k: v for k, v in indices.items() if v is not None}
    
    return indices


def get_default_indices_list() -> List[str]:
    """
    Retourne la liste des indices par défaut à calculer
    
    Returns:
        Liste des noms d'indices
    """
    return [
        'NDVI', 'EVI', 'EVI2', 'SAVI',
        'NDWI', 'NDWI2', 'MNDWI', 'NDMI',
        'NDRE1', 'NDRE2', 'NDRE3', 'NDRE4',
        'RECI1', 'RECI2', 'RECI3',
        'GCI', 'CI_RedEdge1', 'CI_RedEdge2', 'CI_RedEdge3',
        'NDCI1', 'NDCI2', 'NDCI3',
        'NDVI_RE1', 'NDVI_RE2', 'NDVI_RE3',
        'PSRI1', 'PSRI2', 'PSRI3',
        'ARI1', 'ARI2', 'ARI3',
        'CARI1', 'CARI2', 'CARI3',
        'MTCI', 'S2REP',
        'BSI', 'NDBI', 'NDSI'
    ]


def normalize_indices_for_model(indices: Dict[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """
    Normalise les indices pour l'entrée dans un modèle ML
    Les indices sont normalisés entre -1 et 1 ou 0 et 1 selon leur plage théorique
    
    Args:
        indices: Dictionnaire d'indices bruts
    
    Returns:
        Dictionnaire d'indices normalisés
    """
    normalized = {}
    
    # Indices avec plage -1 à 1 (pas de normalisation nécessaire, mais on clamp)
    indices_range_neg1_1 = ['NDVI', 'EVI', 'EVI2', 'SAVI', 'NDWI', 'NDWI2', 'MNDWI', 'NDMI',
                           'NDRE1', 'NDRE2', 'NDRE3', 'NDRE4', 'NDCI1', 'NDCI2', 'NDCI3',
                           'NDVI_RE1', 'NDVI_RE2', 'NDVI_RE3', 'BSI', 'NDBI', 'NDSI']
    
    # Indices avec plage -1 à inf (on normalise en utilisant une fonction sigmoïde ou clamp)
    indices_range_inf = ['GCI', 'RECI1', 'RECI2', 'RECI3', 'CI_RedEdge1', 'CI_RedEdge2', 'CI_RedEdge3',
                         'PSRI1', 'PSRI2', 'PSRI3', 'ARI1', 'ARI2', 'ARI3', 'CARI1', 'CARI2', 'CARI3',
                         'MTCI', 'S2REP']
    
    for idx_name, idx_array in indices.items():
        if idx_name in indices_range_neg1_1:
            # Clamp entre -1 et 1
            normalized[idx_name] = np.clip(idx_array, -1, 1)
        elif idx_name in indices_range_inf:
            # Normaliser avec une fonction sigmoïde pour les valeurs infinies
            # On utilise tanh pour mapper vers -1 à 1
            normalized[idx_name] = np.tanh(np.clip(idx_array, -10, 10))
        else:
            # Par défaut, clamp entre -1 et 1
            normalized[idx_name] = np.clip(idx_array, -1, 1)
    
    return normalized

