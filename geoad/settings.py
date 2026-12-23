"""
Integral — Système de Gestion de Régie Publicitaire
Settings Django
"""
import os  # <--- CRITIQUE : Ne pas oublier d'importer os pour os.environ
from pathlib import Path
from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')
DEBUG = os.environ.get('DEBUG', 'False').strip().lower() in {'1', 'true', 'yes', 'on'}
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY')

if not SECRET_KEY:
    raise ImproperlyConfigured('DJANGO_SECRET_KEY must be set in the environment.')

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get(
        'ALLOWED_HOSTS',
        'localhost,127.0.0.1' if DEBUG else 'integralcarte.regies.tech',
    ).split(',')
    if host.strip()
]
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        'CSRF_TRUSTED_ORIGINS',
        'https://integralcarte.regies.tech' if not DEBUG else '',
    ).split(',')
    if origin.strip()
]

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURATION EMAIL
# ─────────────────────────────────────────────────────────────────────────────
if DEBUG:
    EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'  # temporaire pour test
    EMAIL_HOST = os.environ.get('EMAIL_HOST', 'smtp.gmail.com')
    EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 587))
    EMAIL_USE_TLS = True
    EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER')
    EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD')
    DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', EMAIL_HOST_USER)
else:
    EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
    EMAIL_HOST = os.environ.get('EMAIL_HOST', 'smtp.gmail.com')
    EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 587))
    EMAIL_USE_TLS = True
    EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER')
    EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD')
    DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', EMAIL_HOST_USER)
# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURATION DES APPLICATIONS
# ─────────────────────────────────────────────────────────────────────────────
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    # Apps tierces
    'crispy_forms',
    'crispy_bootstrap5',
    # Apps GeoAd / Integral
    'accounts',
    'inventory',
    'campaigns',
    'piges',
    'planning',
    'reports',
    'core',
    'integrations',
    'branding',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'accounts.middleware.AuditRequestMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'geoad.urls'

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
                'geoad.context_processors.design_config',
                'geoad.context_processors.inventory_villes',
                'campaigns.context_processors.alerts_data',
                'campaigns.context_processors.campaign_category_nav',
                'geoad.context_processors.contact_info',  # ← ajoute cette ligne
            ],
        },
    },
]

WSGI_APPLICATION = 'geoad.wsgi.application'

# ─────────────────────────────────────────────────────────────────────────────
# BASE DE DONNÉES
# ─────────────────────────────────────────────────────────────────────────────
_data_db = BASE_DIR / 'data' / 'db.sqlite3'
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': os.environ.get('DATABASE_PATH') or (_data_db if _data_db.exists() else BASE_DIR / 'db.sqlite3'),
        'OPTIONS': {
            'timeout': 30,
            'transaction_mode': 'IMMEDIATE',
        },
    }
}

# Configuration de l'authentification personnalisée
AUTH_USER_MODEL = 'accounts.User'
LOGIN_URL = '/gestion/accounts/login/'
LOGIN_REDIRECT_URL = '/gestion/'
LOGOUT_REDIRECT_URL = '/gestion/accounts/login/'

# ─────────────────────────────────────────────────────────────────────────────
# INTERNATIONALISATION & HORAIRES
# ─────────────────────────────────────────────────────────────────────────────
LANGUAGE_CODE = 'fr-fr'
TIME_ZONE = 'Africa/Ouagadougou'  # Alignement parfait pour la gestion locale
USE_I18N = True
USE_TZ = True

# ─────────────────────────────────────────────────────────────────────────────
# FICHIERS STATIQUES ET MÉDIAS
# ─────────────────────────────────────────────────────────────────────────────
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ─────────────────────────────────────────────────────────────────────────────
# DESIGN SYSTEM — Configuration centralisée des couleurs
# Modifiez ces valeurs pour personnaliser toute l'interface
# ─────────────────────────────────────────────────────────────────────────────
DESIGN_CONFIG = {
    # Couleurs des marqueurs carte (utilisées par Leaflet JS)
    'COLOR_DISPONIBLE':  "#16a34a",   # gris — support libre
    'COLOR_OCCUPE':      "#22c55e",   # Vert — support sous contrat
    'COLOR_RESERVE':     "#7c3aed",   # Orange — support réservé (en négociation) #6a8068
    'COLOR_PANNE': '#6c757d',   # Rouge — support en panne
    
    'COLOR_DISPONIBLE_BG':  "#e2f1ff",   
    'COLOR_OCCUPE_BG':      "#d8ffe6",   
    'COLOR_RESERVE_BG':     "#f2eaff",   
    'COLOR_PANNE_BG': '#ffe6e6',  
    
    'COLOR_MAINTENANCE':  '#f97316',   # Orange — support en maintenance
    'COLOR_BIENTOT':     '#7c3aed',   # Violet — campagne à venir
    # Identité visuelle de l'application (Charte Promo Pub Integral)
    'COLOR_PRIMARY':     "#932E2BFF",   # Marron / Rouge bordeaux — couleur principale UI
    'COLOR_SECONDARY':   '#FDDD48',   # Jaune — accent secondaire
    'COLOR_NOIR':        '#231f20',   # Noir — texte principal
    # Fonds et surfaces (thème CLAIR)
    'COLOR_BG_DARK':     '#f1f5f9',   # Fond principal (gris très clair)
    'COLOR_BG_CARD':     '#ffffff',   # Fond des cartes (blanc)
    'COLOR_BORDER':      '#e2e8f0',   # Bordures (gris clair)
    # Taux d'occupation
    'TAUX_ALERTE':       75,          # % au-delà duquel afficher une alerte orange
    'TAUX_CRITIQUE':     90,          # % au-delà duquel afficher une alerte rouge
}
CONTACT_EMAIL1 = "reseau@promopub-integral.com"  # ou l'adresse que tu veux recevoir les demandes
CONTACT_EMAIL = "support-it@promopub-integral.com"
CONTACT_EMAIL2 = "secretariat@promopub-integral.com"
CONTACT_RECIPIENTS = [CONTACT_EMAIL, CONTACT_EMAIL1, CONTACT_EMAIL2]
CONTACT_TEL1 = "+22658800909"
CONTACT_TEL2 = "+22678873301"
CONTACT_TEL3 = "+22658906695"
CONTACT_TEL01 = "+226 58 80 09 09"
CONTACT_TEL02 = "+226 78 87 33 01"
CONTACT_TEL03 = "+226 58 90 66 95"

# Horaires de diffusion par défaut pour le planning des panneaux
DIFFUSION_HEURE_DEBUT = 6    # 06:00
DIFFUSION_HEURE_FIN   = 22   # 22:00

# Configuration de Django Crispy Forms
CRISPY_ALLOWED_TEMPLATE_PACKS = "bootstrap5"
CRISPY_TEMPLATE_PACK = "bootstrap5"
# settings.py
DEFAULT_SUPPORT_PHOTO_URL = '/static/img/logo.jpg'

from django.contrib.messages import constants as messages_constants

MESSAGE_TAGS = {
    messages_constants.ERROR: 'danger',
}

# Dolibarr : désactivé par défaut, clé lue uniquement côté serveur.
DOLIBARR_ENABLED = os.environ.get("DOLIBARR_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
DOLIBARR_URL = os.environ.get("DOLIBARR_URL", "")
DOLIBARR_API_KEY = os.environ.get("DOLIBARR_API_KEY", "")
DOLIBARR_INSTANCE = os.environ.get("DOLIBARR_INSTANCE", "integral")
GI_DEMANDES_SECRET = os.environ.get("GI_DEMANDES_SECRET", "")
GI_TVA = os.environ.get("GI_TVA", "18")
