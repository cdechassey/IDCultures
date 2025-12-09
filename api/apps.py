from django.apps import AppConfig


class ApiConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'api'

    def ready(self):
        # Enregistrer les signaux (suppression des fichiers associés aux bandes)
        from . import models  # noqa: F401
