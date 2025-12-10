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


def get_codes_cultures_mapping(force_refresh: bool = False) -> Dict[str, str]:
    """Return mapping code -> libellé (cached)."""
    now = time.time()
    if not force_refresh:
        cached = _cache.get("codes")
        if cached:
            ts, mapping = cached
            if now - ts < CACHE_TTL_SECONDS:
                return mapping

    csv_url = _fetch_csv_url()
    mapping = _parse_mapping(csv_url)
    _cache["codes"] = (now, mapping)
    return mapping











