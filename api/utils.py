from typing import List, Optional

from django.utils import timezone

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

