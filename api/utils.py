from typing import List, Optional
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


def _est_dossier_vide(dossier_path: str) -> bool:
    """Vérifie si un dossier est vide."""
    try:
        return os.path.exists(dossier_path) and os.path.isdir(dossier_path) and not os.listdir(dossier_path)
    except OSError:
        return False


def _supprimer_dossier_si_vide(dossier_path: str) -> bool:
    """
    Supprime un dossier s'il est vide.
    
    Returns:
        True si le dossier a été supprimé, False sinon
    """
    try:
        if _est_dossier_vide(dossier_path):
            os.rmdir(dossier_path)
            return True
    except OSError:
        pass
    return False


def nettoyer_dossiers_vides(base_dir: str, dossiers_a_verifier: List[str] = None):
    """
    Nettoie les dossiers vides dans le répertoire de base.
    
    Args:
        base_dir: Répertoire de base à nettoyer
        dossiers_a_verifier: Liste de chemins de dossiers spécifiques à vérifier (optionnel)
    """
    if not os.path.exists(base_dir):
        return
    
    dossiers_verifies = set()
    
    # Si des dossiers spécifiques sont fournis, les vérifier
    if dossiers_a_verifier:
        for dossier_path in dossiers_a_verifier:
            if os.path.exists(dossier_path) and os.path.isdir(dossier_path):
                dossiers_verifies.add(dossier_path)
    
    # Sinon, parcourir récursivement tous les sous-dossiers
    if not dossiers_a_verifier:
        for root, dirs, files in os.walk(base_dir, topdown=False):
            dossiers_verifies.add(root)
    
    # Supprimer les dossiers vides de manière récursive (du plus profond au plus superficiel)
    dossiers_tries = sorted(dossiers_verifies, key=lambda x: x.count(os.sep), reverse=True)
    
    for dossier in dossiers_tries:
        _supprimer_dossier_si_vide(dossier)
        # Essayer aussi de nettoyer le dossier parent si vide
        dossier_parent = os.path.dirname(dossier)
        if dossier_parent != dossier and dossier_parent.startswith(base_dir):
            _supprimer_dossier_si_vide(dossier_parent)


def nettoyer_dossier_parent_si_vide(fichier_path: str, base_dir: str = None):
    """
    Nettoie le dossier parent d'un fichier s'il est vide, ainsi que ses parents récursivement.
    
    Args:
        fichier_path: Chemin du fichier supprimé
        base_dir: Répertoire de base au-delà duquel on ne nettoie pas (optionnel)
    """
    if not fichier_path:
        return
    
    dossier_parent = os.path.dirname(fichier_path)
    
    # Nettoyer récursivement les dossiers parents vides
    while dossier_parent and dossier_parent != os.path.dirname(dossier_parent):
        # Arrêter si on dépasse le répertoire de base
        if base_dir and not dossier_parent.startswith(base_dir):
            break
        
        if not _supprimer_dossier_si_vide(dossier_parent):
            break
        
        dossier_parent = os.path.dirname(dossier_parent)


def collecter_dossiers_bandes_parcelle(parcelle_code: str, annees: List[int] = None, base_dir: str = None) -> set:
    """
    Collecte les dossiers de bandes Sentinel associés à une parcelle.
    
    Args:
        parcelle_code: Code de la parcelle
        annees: Liste des années à vérifier (optionnel, défaut: 2020-2030)
        base_dir: Répertoire de base des bandes (optionnel)
    
    Returns:
        Set des chemins de dossiers trouvés
    """
    from django.conf import settings
    
    dossiers = set()
    
    if base_dir is None:
        base_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel')
    
    if not os.path.exists(base_dir):
        return dossiers
    
    if annees is None:
        annees = list(range(2020, 2030))
    
    for annee in annees:
        # Pattern: {code_parcelle}_{annee}
        dossier_parcelle = os.path.join(base_dir, f"{parcelle_code}_{annee}")
        if os.path.exists(dossier_parcelle):
            dossiers.add(dossier_parcelle)
        
        # Pattern: RPG_{code_parcelle}_{annee}_{annee}
        dossier_rpg = os.path.join(base_dir, f"RPG_{parcelle_code}_{annee}_{annee}")
        if os.path.exists(dossier_rpg):
            dossiers.add(dossier_rpg)
    
    return dossiers


def collecter_dossiers_bandes_analyses(analyses_qs) -> set:
    """
    Collecte les dossiers de bandes Sentinel associés à des analyses.
    
    Args:
        analyses_qs: QuerySet d'analyses avec leurs bandes préchargées
    
    Returns:
        Set des chemins de dossiers trouvés
    """
    from django.conf import settings
    
    dossiers = set()
    
    for analyse in analyses_qs:
        for bande in analyse.bandes.all():
            if bande.fichier and bande.fichier.name:
                fichier_dir = os.path.dirname(bande.fichier.name)
                if fichier_dir:
                    dossiers.add(os.path.join(settings.MEDIA_ROOT, fichier_dir))
    
    return dossiers

