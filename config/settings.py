import os
from pathlib import Path
import environ

env = environ.Env()

BASE_DIR = Path(__file__).resolve().parent.parent

environ.Env.read_env(os.path.join(BASE_DIR, '.env'))

SECRET_KEY = env('SECRET_KEY', default='django-insecure-change-me-in-production')

DEBUG = env('DEBUG', default=True)

ALLOWED_HOSTS = ['*']

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.gis',
    'rest_framework',
    'corsheaders',
    'django_browser_reload',
    'api',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'api.middleware.DisableCSRFForAPI',  # Désactiver CSRF pour l'API
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'django_browser_reload.middleware.BrowserReloadMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# Détecter si on est dans Docker ou non
def is_docker_environment():
    """Détecte si on est dans un conteneur Docker"""
    # Méthode 1: Vérifier le fichier /.dockerenv
    if os.path.exists('/.dockerenv'):
        return True
    # Méthode 2: Vérifier si HOSTNAME contient le nom du conteneur
    hostname = os.environ.get('HOSTNAME', '')
    if hostname and ('idcultures' in hostname.lower() or 'web' in hostname.lower() or 'celery' in hostname.lower()):
        return True
    return False

# Déterminer le host de la base de données selon l'environnement
# Si POSTGRES_HOST est explicitement défini dans l'environnement, l'utiliser
# Sinon, utiliser 'db' dans Docker, 'localhost' hors Docker
explicit_postgres_host = os.environ.get('POSTGRES_HOST')
is_docker = is_docker_environment()

if explicit_postgres_host:
    # Utiliser la valeur explicite si fournie
    db_host = explicit_postgres_host
elif is_docker:
    # Dans Docker: utiliser le nom du service
    db_host = 'db'
else:
    # Hors Docker: utiliser localhost (le port est exposé)
    db_host = 'localhost'

# Debug: afficher la configuration (peut être commenté en production)
if DEBUG:
    print(f"[DB Config] Docker: {is_docker}, POSTGRES_HOST env: {explicit_postgres_host}, Using host: {db_host}")

DATABASES = {
    'default': {
        'ENGINE': 'django.contrib.gis.db.backends.postgis',
        'NAME': env('POSTGRES_DB', default='idcultures'),
        'USER': env('POSTGRES_USER', default='postgres'),
        'PASSWORD': env('POSTGRES_PASSWORD', default='postgres'),
        'HOST': db_host,
        'PORT': env('POSTGRES_PORT', default='5432'),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

LANGUAGE_CODE = 'fr-fr'
TIME_ZONE = 'Europe/Paris'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

REST_FRAMEWORK = {
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.AllowAny',
    ],
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 100
}

CORS_ALLOWED_ORIGINS = [
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]

CORS_ALLOW_ALL_ORIGINS = True

# Configuration CSRF pour l'API
CSRF_TRUSTED_ORIGINS = ['http://localhost:8000', 'http://127.0.0.1:8000', 'http://localhost', 'http://127.0.0.1']
CSRF_COOKIE_SECURE = False  # En développement
CSRF_COOKIE_HTTPONLY = False
CSRF_USE_SESSIONS = False

# Sentinel Hub configuration - nécessite client_id et client_secret pour OAuth2
SENTINELHUB_CLIENT_ID = env('SENTINELHUB_CLIENT_ID', default='')
SENTINELHUB_CLIENT_SECRET = env('SENTINELHUB_CLIENT_SECRET', default='')

# Note: L'API Carto IGN (RPG) est publique et ne nécessite pas de clé API
# Elle est utilisée automatiquement par TelepacService

# Configuration Celery
CELERY_BROKER_URL = env('CELERY_BROKER_URL', default='redis://localhost:6379/0')
CELERY_RESULT_BACKEND = env('CELERY_RESULT_BACKEND', default='redis://localhost:6379/0')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
# Pas de limite de temps pour les tâches (peuvent prendre plusieurs heures si nécessaire)
CELERY_TASK_TIME_LIMIT = None  # Pas de limite hard
CELERY_TASK_SOFT_TIME_LIMIT = None  # Pas de limite soft
CELERY_WORKER_PREFETCH_MULTIPLIER = 1  # Éviter de précharger trop de tâches
CELERY_WORKER_CONCURRENCY = int(env('CELERY_WORKERS', default='8'))  # Nombre de workers (par défaut: 8)

