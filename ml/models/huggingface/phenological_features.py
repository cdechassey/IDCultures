"""
Module pour calculer les features phénologiques à partir des séries temporelles
"""
import numpy as np
import torch
from typing import Dict, List, Optional, Tuple
from datetime import datetime, date
import json
from pathlib import Path


def day_of_year(d: date) -> int:
    """Calcule le jour de l'année (DOY) pour une date donnée"""
    return d.timetuple().tm_yday


def get_crop_dates(code_culture: str, annee: int, dates_json_path: Optional[str] = None) -> Optional[Dict]:
    """
    Récupère les dates de semis et récolte pour une culture donnée
    
    Args:
        code_culture: Code de la culture (ex: 'BTH', 'MIS')
        annee: Année de la campagne
        dates_json_path: Chemin vers le fichier JSON des dates (optionnel)
    
    Returns:
        Dictionnaire avec 'semis_debut', 'semis_fin', 'recolte_debut', 'recolte_fin'
        ou None si non trouvé
    """
    if dates_json_path is None:
        # Chemin par défaut
        dates_json_path = Path(__file__).parent.parent.parent.parent / 'api' / 'data' / 'codes_cultures_dates.json'
    
    try:
        with open(dates_json_path, 'r') as f:
            data = json.load(f)
        
        crop_data = data.get('codes_cultures', {}).get(code_culture)
        if not crop_data:
            return None
        
        dates_info = crop_data.get('dates', {})
        if not dates_info:
            return None
        
        # Convertir les mois en dates pour l'année donnée
        semis_debut = date(annee, dates_info['semis_debut_mois'], 1)
        # Pour la fin, prendre le dernier jour du mois
        if dates_info['semis_fin_mois'] == 12:
            semis_fin = date(annee, 12, 31)
        else:
            # Premier jour du mois suivant - 1
            semis_fin = date(annee, dates_info['semis_fin_mois'] + 1, 1)
            from datetime import timedelta
            semis_fin = semis_fin - timedelta(days=1)
        
        recolte_debut = date(annee, dates_info['recolte_debut_mois'], 1)
        if dates_info['recolte_fin_mois'] == 12:
            recolte_fin = date(annee, 12, 31)
        else:
            recolte_fin = date(annee, dates_info['recolte_fin_mois'] + 1, 1)
            from datetime import timedelta
            recolte_fin = recolte_fin - timedelta(days=1)
        
        return {
            'semis_debut': semis_debut,
            'semis_fin': semis_fin,
            'recolte_debut': recolte_debut,
            'recolte_fin': recolte_fin,
        }
    except Exception as e:
        print(f"⚠️ Erreur lors du chargement des dates pour {code_culture}: {e}")
        return None


def calculate_phenological_features(
    ndvi_series: np.ndarray,
    dates: List[date],
    code_culture: Optional[str] = None,
    annee: Optional[int] = None,
    dates_json_path: Optional[str] = None,
) -> Dict[str, float]:
    """
    Calcule les features phénologiques à partir d'une série NDVI
    
    Args:
        ndvi_series: Array 1D de valeurs NDVI dans le temps
        dates: Liste de dates correspondant aux valeurs NDVI
        code_culture: Code de la culture (optionnel, pour calculer les phases)
        annee: Année de la campagne (optionnel)
        dates_json_path: Chemin vers le fichier JSON des dates (optionnel)
    
    Returns:
        Dictionnaire avec les features phénologiques:
        - ndvi_max: Valeur maximale de NDVI
        - ndvi_max_doy: Jour de l'année du pic NDVI
        - ndvi_mean: Valeur moyenne de NDVI
        - ndvi_std: Écart-type de NDVI
        - ndvi_integral: Intégrale de NDVI (surface sous la courbe)
        - growth_rate: Vitesse de croissance moyenne (dérivée NDVI)
        - growth_duration: Durée de croissance estimée (en jours)
        - phase_levée: Proportion de dates en phase de levée
        - phase_croissance: Proportion de dates en phase de croissance
        - phase_maturation: Proportion de dates en phase de maturation
        - phase_recolte: Proportion de dates en phase de récolte
    """
    if len(ndvi_series) == 0 or len(dates) == 0:
        # Retourner des valeurs par défaut
        return {
            'ndvi_max': 0.0,
            'ndvi_max_doy': 0.0,
            'ndvi_mean': 0.0,
            'ndvi_std': 0.0,
            'ndvi_integral': 0.0,
            'growth_rate': 0.0,
            'growth_duration': 0.0,
            'phase_levée': 0.0,
            'phase_croissance': 0.0,
            'phase_maturation': 0.0,
            'phase_recolte': 0.0,
        }
    
    # Features basiques
    ndvi_max = float(np.max(ndvi_series))
    ndvi_mean = float(np.mean(ndvi_series))
    ndvi_std = float(np.std(ndvi_series))
    
    # Trouver l'index du pic NDVI
    ndvi_max_idx = int(np.argmax(ndvi_series))
    if ndvi_max_idx < len(dates):
        ndvi_max_doy = float(day_of_year(dates[ndvi_max_idx]))
    else:
        ndvi_max_doy = 0.0
    
    # Intégrale NDVI (approximation par trapèzes)
    if len(ndvi_series) > 1:
        # Calculer les intervalles de temps en jours
        doys = [day_of_year(d) for d in dates]
        intervals = np.diff(doys)
        # Éviter les intervalles négatifs (changement d'année)
        intervals = np.maximum(intervals, 1.0)
        # Calculer l'intégrale
        ndvi_integral = float(np.sum((ndvi_series[:-1] + ndvi_series[1:]) / 2.0 * intervals))
    else:
        ndvi_integral = 0.0
    
    # Vitesse de croissance (dérivée NDVI)
    if len(ndvi_series) > 1:
        doys = np.array([day_of_year(d) for d in dates])
        # Calculer la dérivée
        dndvi = np.diff(ndvi_series)
        dtime = np.diff(doys)
        # Éviter la division par zéro
        dtime = np.maximum(dtime, 1.0)
        growth_rates = dndvi / dtime
        growth_rate = float(np.mean(growth_rates))
    else:
        growth_rate = 0.0
    
    # Durée de croissance estimée (nombre de jours entre le début et le pic)
    if len(dates) > 0:
        first_date = dates[0]
        if ndvi_max_idx < len(dates):
            peak_date = dates[ndvi_max_idx]
            growth_duration = float((peak_date - first_date).days)
        else:
            growth_duration = 0.0
    else:
        growth_duration = 0.0
    
    # Phases phénologiques (si on a les dates de semis/récolte)
    phase_levée = 0.0
    phase_croissance = 0.0
    phase_maturation = 0.0
    phase_recolte = 0.0
    
    if code_culture and annee:
        crop_dates = get_crop_dates(code_culture, annee, dates_json_path)
        if crop_dates:
            semis_debut = crop_dates['semis_debut']
            semis_fin = crop_dates['semis_fin']
            recolte_debut = crop_dates['recolte_debut']
            recolte_fin = crop_dates['recolte_fin']
            
            # Compter les dates dans chaque phase
            total_dates = len(dates)
            if total_dates > 0:
                phase_levée_count = sum(1 for d in dates if semis_debut <= d <= semis_fin)
                phase_croissance_count = sum(1 for d in dates if semis_fin < d < recolte_debut)
                phase_maturation_count = sum(1 for d in dates if recolte_debut <= d <= recolte_fin)
                phase_recolte_count = sum(1 for d in dates if d > recolte_fin)
                
                phase_levée = float(phase_levée_count) / total_dates
                phase_croissance = float(phase_croissance_count) / total_dates
                phase_maturation = float(phase_maturation_count) / total_dates
                phase_recolte = float(phase_recolte_count) / total_dates
    
    return {
        'ndvi_max': ndvi_max,
        'ndvi_max_doy': ndvi_max_doy,
        'ndvi_mean': ndvi_mean,
        'ndvi_std': ndvi_std,
        'ndvi_integral': ndvi_integral,
        'growth_rate': growth_rate,
        'growth_duration': growth_duration,
        'phase_levée': phase_levée,
        'phase_croissance': phase_croissance,
        'phase_maturation': phase_maturation,
        'phase_recolte': phase_recolte,
    }


def create_phenological_encoding(
    dates: List[date],
    code_culture: Optional[str] = None,
    annee: Optional[int] = None,
    dates_json_path: Optional[str] = None,
    embedding_dim: int = 32,
) -> np.ndarray:
    """
    Crée un encoding phénologique pour chaque date
    
    Args:
        dates: Liste de dates
        code_culture: Code de la culture
        annee: Année de la campagne
        dates_json_path: Chemin vers le fichier JSON des dates
        embedding_dim: Dimension de l'embedding
    
    Returns:
        Array de shape (len(dates), embedding_dim) avec les encodings phénologiques
    """
    encodings = []
    
    crop_dates = None
    if code_culture and annee:
        crop_dates = get_crop_dates(code_culture, annee, dates_json_path)
    
    for d in dates:
        encoding = np.zeros(embedding_dim)
        
        # Jour de l'année (normalisé)
        doy = day_of_year(d)
        encoding[0] = doy / 365.0  # Normalisé entre 0 et 1
        
        # Mois (normalisé)
        encoding[1] = d.month / 12.0
        
        # Saison (one-hot encoding approximatif)
        if d.month in [12, 1, 2]:  # Hiver
            encoding[2] = 1.0
        elif d.month in [3, 4, 5]:  # Printemps
            encoding[3] = 1.0
        elif d.month in [6, 7, 8]:  # Été
            encoding[4] = 1.0
        else:  # Automne
            encoding[5] = 1.0
        
        # Phase phénologique (si on a les dates)
        if crop_dates:
            semis_debut = crop_dates['semis_debut']
            semis_fin = crop_dates['semis_fin']
            recolte_debut = crop_dates['recolte_debut']
            recolte_fin = crop_dates['recolte_fin']
            
            if semis_debut <= d <= semis_fin:
                encoding[6] = 1.0  # Phase levée
            elif semis_fin < d < recolte_debut:
                encoding[7] = 1.0  # Phase croissance
            elif recolte_debut <= d <= recolte_fin:
                encoding[8] = 1.0  # Phase maturation
            else:
                encoding[9] = 1.0  # Phase récolte/post-récolte
        
        # Remplir le reste avec des valeurs aléatoires basées sur la date (pour avoir embedding_dim)
        # Utiliser un hash simple de la date pour la reproductibilité
        date_hash = hash(d) % 1000
        for i in range(10, embedding_dim):
            encoding[i] = (date_hash + i) % 1000 / 1000.0
        
        encodings.append(encoding)
    
    return np.array(encodings, dtype=np.float32)

