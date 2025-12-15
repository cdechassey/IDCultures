"""
Configuration Celery pour les tâches asynchrones
"""
import os
from celery import Celery

# Définir le module de configuration Django par défaut
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

app = Celery('idcultures')

# Charger la configuration depuis les settings Django
# Utiliser le namespace 'CELERY' pour toutes les configurations Celery
app.config_from_object('django.conf:settings', namespace='CELERY')

# Découvrir automatiquement les tâches dans toutes les apps Django
app.autodiscover_tasks()

@app.task(bind=True, ignore_result=True)
def debug_task(self):
    """Tâche de debug pour tester Celery"""
    print(f'Request: {self.request!r}')





















