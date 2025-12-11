import csv
import time
from typing import Dict, Tuple

import requests

DATASET_URL = "https://www.data.gouv.fr/api/1/datasets/codes-cultures-pac/"
CACHE_TTL_SECONDS = 12 * 60 * 60  # 12h

_cache: Dict[str, Tuple[float, Dict[str, str]]] = {}


def _fetch_csv_url() -> str:
    """Return the latest CSV resource URL from data.gouv dataset."""
    resp = requests.get(DATASET_URL, timeout=10)
    resp.raise_for_status()
    data = resp.json()
    resources = data.get("resources", [])
    for res in resources:
        fmt = (res.get("format") or "").lower()
        if fmt == "csv":
            return res.get("latest") or res.get("url")
    raise RuntimeError("Aucune ressource CSV trouvée pour les codes cultures PAC")


def _parse_mapping(csv_url: str) -> Dict[str, str]:
    """Download and parse the CSV mapping code -> libellé."""
    resp = requests.get(csv_url, timeout=15)
    resp.raise_for_status()
    content = resp.content.decode("utf-8")
    reader = csv.DictReader(content.splitlines())

    # Try to find column names that look like code/libelle
    code_fields = [c for c in reader.fieldnames or [] if "code" in c.lower()]
    libelle_fields = [c for c in reader.fieldnames or [] if "libell" in c.lower()]
    if not code_fields or not libelle_fields:
        raise RuntimeError("Colonnes code/libellé introuvables dans le CSV codes cultures PAC")

    code_field = code_fields[0]
    lib_field = libelle_fields[0]

    mapping: Dict[str, str] = {}
    for row in reader:
        code = (row.get(code_field) or "").strip()
        lib = (row.get(lib_field) or "").strip()
        if code:
            mapping[code] = lib or code
    if not mapping:
        raise RuntimeError("Aucun mapping code->libellé trouvé dans le CSV codes cultures PAC")
    return mapping


def _charger_mapping_local() -> Dict[str, str]:
    """
    Charge le mapping depuis le fichier JSON local en fallback.
    
    Returns:
        Dict code -> libellé ou dict vide
    """
    import json
    import os
    
    try:
        # Chemin vers le fichier JSON dans api/data/
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        json_path = os.path.join(base_dir, 'api', 'data', 'codes_cultures_dates.json')
        
        if os.path.exists(json_path):
            with open(json_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                codes_data = data.get('codes_cultures', {})
                # Extraire le mapping code -> libellé
                mapping = {}
                for code, info in codes_data.items():
                    if isinstance(info, dict) and 'libelle' in info:
                        mapping[code] = info['libelle']
                return mapping
    except Exception as e:
        print(f"⚠️  Erreur lors du chargement du mapping local: {e}")
    
    return {}


def get_codes_cultures_mapping(force_refresh: bool = False) -> Dict[str, str]:
    """
    Return mapping code -> libellé (cached).
    
    Essaie d'abord depuis data.gouv.fr, puis utilise le fichier local en fallback.
    """
    now = time.time()
    if not force_refresh:
        cached = _cache.get("codes")
        if cached:
            ts, mapping = cached
            if now - ts < CACHE_TTL_SECONDS:
                return mapping

    # Essayer de récupérer depuis data.gouv.fr
    try:
        csv_url = _fetch_csv_url()
        mapping = _parse_mapping(csv_url)
        _cache["codes"] = (now, mapping)
        return mapping
    except Exception as e:
        print(f"⚠️  Impossible de récupérer le mapping depuis data.gouv.fr: {e}")
        print("📦 Utilisation du mapping local en fallback...")
        
        # Fallback: utiliser le fichier local
        mapping_local = _charger_mapping_local()
        if mapping_local:
            _cache["codes"] = (now, mapping_local)
            return mapping_local
        
        # Si même le fichier local échoue, retourner un dict vide
        print("❌ Aucun mapping disponible (ni API, ni fichier local)")
        return {}
















