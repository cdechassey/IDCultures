from typing import List, Optional, Dict, Tuple
from datetime import date, datetime
import re
import json
import os

from django.utils import timezone
from django.conf import settings

from api.models import ApplicationSettings


DEFAULT_YEAR_SPAN = 5


def get_application_settings() -> ApplicationSettings:
    """Return the singleton containing global application settings."""
    return ApplicationSettings.get_solo()


def get_reference_year() -> int:
    """Year used as reference across the project."""
    return get_application_settings().reference_year


def set_reference_year(year: int) -> int:
    """Update and persist the reference year."""
    settings = get_application_settings()
    settings.reference_year = year
    settings.save(update_fields=["reference_year", "updated_at"])
    return settings.reference_year


def get_years_window(
    span: int = DEFAULT_YEAR_SPAN,
    reference_year: Optional[int] = None,
) -> List[int]:
    """
    Compute an inclusive list of years ending at the reference year.

    Example: reference Y, span 5 → [Y-4, Y-3, Y-2, Y-1, Y]
    """
    ref = reference_year or get_reference_year()
    start = ref - span + 1
    return list(range(start, ref + 1))


def get_current_year() -> int:
    """Expose current year to avoid duplicating timezone calls elsewhere."""
    return timezone.now().year


def rechercher_dates_campagne(code_culture: str, libelle_culture: str, utiliser_web: bool = True) -> Optional[Dict[str, date]]:
    """
    Recherche les dates approximatives de semis et récolte pour une culture.
    
    Args:
        code_culture: Code de la culture (ex: BTH, MIS, COLZ)
        libelle_culture: Libellé de la culture
        utiliser_web: Si True, tente une recherche web avant d'utiliser les données par défaut
        
    Returns:
        Dict avec les clés: date_semis_debut, date_semis_fin, date_recolte_debut, date_recolte_fin
        ou None si les dates n'ont pas pu être trouvées
    """
    # D'abord, essayer les données par défaut (plus fiables)
    dates_par_defaut = _dates_par_defaut(code_culture, libelle_culture)
    
    # Si on a des données par défaut et qu'on ne veut pas utiliser le web, les retourner
    if dates_par_defaut and not utiliser_web:
        return dates_par_defaut
    
    # Optionnellement, essayer une recherche web pour améliorer les données
    if utiliser_web:
        try:
            import requests
            from bs4 import BeautifulSoup
            
            # Recherche web pour obtenir les dates
            query = f"{libelle_culture} dates semis récolte France calendrier agricole"
            
            # Utiliser DuckDuckGo pour la recherche (pas de clé API nécessaire)
            search_url = f"https://html.duckduckgo.com/html/?q={query.replace(' ', '+')}"
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
            }
            
            response = requests.get(search_url, headers=headers, timeout=10)
            response.raise_for_status()
            
            soup = BeautifulSoup(response.text, 'html.parser')
            text_content = soup.get_text().lower()
            
            # Extraire les dates approximatives depuis le texte
            dates_web = _extraire_dates_depuis_texte(text_content, libelle_culture)
            
            # Si on a trouvé des dates via le web, les utiliser
            if dates_web:
                return dates_web
                
        except Exception:
            # En cas d'erreur, continuer avec les données par défaut
            pass
    
    # Retourner les données par défaut (ou None si aucune donnée)
    return dates_par_defaut


def _extraire_dates_depuis_texte(texte: str, libelle_culture: str) -> Optional[Dict[str, date]]:
    """
    Extrait les dates de semis et récolte depuis un texte.
    
    Args:
        texte: Texte à analyser
        libelle_culture: Nom de la culture pour contexte
        
    Returns:
        Dict avec les dates ou None
    """
    current_year = get_current_year()
    
    # Patterns pour trouver les mois dans le texte
    mois_fr = {
        'janvier': 1, 'février': 2, 'fevrier': 2, 'mars': 3, 'avril': 4,
        'mai': 5, 'juin': 6, 'juillet': 7, 'août': 8, 'aout': 8,
        'septembre': 9, 'octobre': 10, 'novembre': 11, 'décembre': 12, 'decembre': 12
    }
    
    # Chercher les mentions de semis
    semis_patterns = [
        r'semis.*?(?:de|en|du|au)\s+(\w+)',
        r'semer.*?(?:en|au)\s+(\w+)',
        r'plantation.*?(?:en|au)\s+(\w+)',
    ]
    
    # Chercher les mentions de récolte
    recolte_patterns = [
        r'récolte.*?(?:de|en|du|au)\s+(\w+)',
        r'recolte.*?(?:de|en|du|au)\s+(\w+)',
        r'moisson.*?(?:en|au)\s+(\w+)',
    ]
    
    semis_mois = []
    recolte_mois = []
    
    for pattern in semis_patterns:
        matches = re.finditer(pattern, texte, re.IGNORECASE)
        for match in matches:
            mois_nom = match.group(1).lower()
            if mois_nom in mois_fr:
                semis_mois.append(mois_fr[mois_nom])
    
    for pattern in recolte_patterns:
        matches = re.finditer(pattern, texte, re.IGNORECASE)
        for match in matches:
            mois_nom = match.group(1).lower()
            if mois_nom in mois_fr:
                recolte_mois.append(mois_fr[mois_nom])
    
    # Si on a trouvé des mois, créer les dates
    if semis_mois and recolte_mois:
        semis_debut_mois = min(semis_mois)
        semis_fin_mois = max(semis_mois) if len(semis_mois) > 1 else semis_debut_mois + 1
        recolte_debut_mois = min(recolte_mois)
        recolte_fin_mois = max(recolte_mois) if len(recolte_mois) > 1 else recolte_debut_mois + 1
        
        return {
            'date_semis_debut': date(current_year, semis_debut_mois, 1),
            'date_semis_fin': date(current_year, min(semis_fin_mois, 12), 28),
            'date_recolte_debut': date(current_year, recolte_debut_mois, 1),
            'date_recolte_fin': date(current_year, min(recolte_fin_mois, 12), 28),
        }
    
    return None


def _charger_dates_depuis_json() -> Optional[Dict]:
    """
    Charge les dates de cultures depuis le fichier JSON local.
    
    Returns:
        Dict avec les données ou None si le fichier n'existe pas
    """
    try:
        # Chemin vers le fichier JSON dans api/data/
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        json_path = os.path.join(base_dir, 'api', 'data', 'codes_cultures_dates.json')
        
        if os.path.exists(json_path):
            with open(json_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data.get('codes_cultures', {})
    except Exception as e:
        print(f"⚠️  Erreur lors du chargement du fichier JSON: {e}")
    
    return None


def _dates_par_defaut(code_culture: str, libelle_culture: str) -> Optional[Dict[str, date]]:
    """
    Retourne les dates par défaut basées sur le type de culture.
    Ces dates sont des approximations générales pour la France.
    
    Ordre de priorité:
    1. Fichier JSON local (api/data/codes_cultures_dates.json)
    2. Mapping en dur dans le code
    3. Détection par libellé
    """
    current_year = get_current_year()
    libelle_lower = libelle_culture.lower()
    code_upper = code_culture.upper()
    
    # 1. Essayer de charger depuis le fichier JSON local
    dates_json = _charger_dates_depuis_json()
    if dates_json and code_upper in dates_json:
        culture_data = dates_json[code_upper]
        dates_data = culture_data.get('dates', {})
        if dates_data:
            return {
                'date_semis_debut': date(current_year, dates_data['semis_debut_mois'], 1),
                'date_semis_fin': date(current_year, dates_data['semis_fin_mois'], 28),
                'date_recolte_debut': date(current_year, dates_data['recolte_debut_mois'], 1),
                'date_recolte_fin': date(current_year, dates_data['recolte_fin_mois'], 28),
            }
    
    # 2. Mapping en dur dans le code (fallback)
    # Format: (semis_debut_mois, semis_fin_mois, recolte_debut_mois, recolte_fin_mois)
    dates_cultures = {
        # Blés
        'BTH': (10, 11, 7, 8),  # Blé tendre d'hiver: semis oct-nov, récolte juil-août
        'BTP': (3, 4, 8, 9),    # Blé tendre de printemps: semis mars-avr, récolte août-sept
        'BDH': (10, 11, 7, 8),  # Blé dur d'hiver: semis oct-nov, récolte juil-août
        'BDP': (3, 4, 8, 9),    # Blé dur de printemps: semis mars-avr, récolte août-sept
        'BLE': (10, 4, 7, 9),   # Blé (non précisé): semis oct-avr, récolte juil-sept
        
        # Orges
        'ORH': (10, 11, 7, 8),  # Orge d'hiver: semis oct-nov, récolte juil-août
        'ORP': (3, 4, 7, 8),    # Orge de printemps: semis mars-avr, récolte juil-août
        'ORGE': (10, 4, 7, 8),  # Orge: semis oct-avr, récolte juil-août
        
        # Maïs
        'MIS': (4, 5, 9, 10),   # Maïs: semis avr-mai, récolte sept-oct
        'MAIS': (4, 5, 9, 10),  # Maïs: semis avr-mai, récolte sept-oct
        
        # Colza
        'COLZ': (8, 9, 7, 8),   # Colza: semis août-sept, récolte juil-août
        
        # Tournesol
        'TOUR': (4, 5, 9, 10),  # Tournesol: semis avr-mai, récolte sept-oct
        
        # Betterave
        'BTN': (3, 4, 9, 11),   # Betterave sucrière: semis mars-avr, récolte sept-nov
        
        # Pois
        'POIS': (3, 4, 7, 8),   # Pois: semis mars-avr, récolte juil-août
        'PEH': (10, 11, 7, 8),  # Pois protéagineux d'hiver: semis oct-nov, récolte juil-août
        'PEP': (3, 4, 7, 8),    # Pois protéagineux de printemps: semis mars-avr, récolte juil-août
        
        # Soja
        'SOJA': (4, 5, 9, 10),  # Soja: semis avr-mai, récolte sept-oct
        
        # Avoine
        'AVH': (10, 11, 7, 8),  # Avoine d'hiver: semis oct-nov, récolte juil-août
        'AVP': (3, 4, 7, 8),    # Avoine de printemps: semis mars-avr, récolte juil-août
        'AVO': (10, 4, 7, 8),   # Avoine: semis oct-avr, récolte juil-août
        
        # Seigle
        'SEH': (10, 11, 7, 8),  # Seigle d'hiver: semis oct-nov, récolte juil-août
        'SEP': (3, 4, 7, 8),    # Seigle de printemps: semis mars-avr, récolte juil-août
        'SEIG': (10, 4, 7, 8),  # Seigle: semis oct-avr, récolte juil-août
        
        # Triticale
        'TRH': (10, 11, 7, 8),  # Triticale d'hiver: semis oct-nov, récolte juil-août
        'TRP': (3, 4, 7, 8),    # Triticale de printemps: semis mars-avr, récolte juil-août
        'TRIT': (10, 4, 7, 8),  # Triticale: semis oct-avr, récolte juil-août
    }
    
    # Chercher d'abord par code (utiliser code_upper pour cohérence)
    if code_upper in dates_cultures:
        semis_debut, semis_fin, recolte_debut, recolte_fin = dates_cultures[code_upper]
        return {
            'date_semis_debut': date(current_year, semis_debut, 1),
            'date_semis_fin': date(current_year, semis_fin, 28),
            'date_recolte_debut': date(current_year, recolte_debut, 1),
            'date_recolte_fin': date(current_year, recolte_fin, 28),
        }
    
    # Si pas trouvé par code, essayer de deviner depuis le libellé
    # Céréales d'hiver (semis automne, récolte été)
    if any(mot in libelle_lower for mot in ['blé', 'ble', 'orge', 'avoine', 'seigle', 'triticale']):
        if any(mot in libelle_lower for mot in ['hiver', 'automne', 'octobre', 'novembre']):
            return {
                'date_semis_debut': date(current_year, 10, 1),
                'date_semis_fin': date(current_year, 11, 28),
                'date_recolte_debut': date(current_year, 7, 1),
                'date_recolte_fin': date(current_year, 8, 28),
            }
        elif any(mot in libelle_lower for mot in ['printemps', 'mars', 'avril']):
            return {
                'date_semis_debut': date(current_year, 3, 1),
                'date_semis_fin': date(current_year, 4, 28),
                'date_recolte_debut': date(current_year, 7, 1),
                'date_recolte_fin': date(current_year, 9, 28),
            }
        else:
            # Céréale non précisée
            return {
                'date_semis_debut': date(current_year, 10, 1),
                'date_semis_fin': date(current_year, 4, 28),
                'date_recolte_debut': date(current_year, 7, 1),
                'date_recolte_fin': date(current_year, 9, 28),
            }
    
    # Maïs
    if 'maïs' in libelle_lower or 'mais' in libelle_lower:
        return {
            'date_semis_debut': date(current_year, 4, 1),
            'date_semis_fin': date(current_year, 5, 28),
            'date_recolte_debut': date(current_year, 9, 1),
            'date_recolte_fin': date(current_year, 10, 28),
        }
    
    # Colza
    if 'colza' in libelle_lower:
        return {
            'date_semis_debut': date(current_year, 8, 1),
            'date_semis_fin': date(current_year, 9, 28),
            'date_recolte_debut': date(current_year, 7, 1),
            'date_recolte_fin': date(current_year, 8, 28),
        }
    
    # Tournesol
    if 'tournesol' in libelle_lower:
        return {
            'date_semis_debut': date(current_year, 4, 1),
            'date_semis_fin': date(current_year, 5, 28),
            'date_recolte_debut': date(current_year, 9, 1),
            'date_recolte_fin': date(current_year, 10, 28),
        }
    
    # Betterave
    if 'betterave' in libelle_lower:
        return {
            'date_semis_debut': date(current_year, 3, 1),
            'date_semis_fin': date(current_year, 4, 28),
            'date_recolte_debut': date(current_year, 9, 1),
            'date_recolte_fin': date(current_year, 11, 28),
        }
    
    # Légumineuses (pois, soja, fève, etc.)
    if any(mot in libelle_lower for mot in ['pois', 'soja', 'fève', 'féverole', 'lentille', 'pois chiche']):
        if 'hiver' in libelle_lower:
            return {
                'date_semis_debut': date(current_year, 10, 1),
                'date_semis_fin': date(current_year, 11, 28),
                'date_recolte_debut': date(current_year, 7, 1),
                'date_recolte_fin': date(current_year, 8, 28),
            }
        else:
            return {
                'date_semis_debut': date(current_year, 3, 1),
                'date_semis_fin': date(current_year, 5, 28),
                'date_recolte_debut': date(current_year, 7, 1),
                'date_recolte_fin': date(current_year, 9, 28),
            }
    
    # Prairies (pas de semis/récolte classique, mais période de pousse)
    if any(mot in libelle_lower for mot in ['prairie', 'fourrage', 'herbe']):
        return {
            'date_semis_debut': date(current_year, 3, 1),
            'date_semis_fin': date(current_year, 5, 28),
            'date_recolte_debut': date(current_year, 5, 1),
            'date_recolte_fin': date(current_year, 10, 28),
        }
    
    # Par défaut, retourner None si aucune correspondance
    return None

