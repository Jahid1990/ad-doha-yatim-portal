"""Settings come from environment variables, so no secret is stored in the repository."""
import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SITE_DIR = BASE_DIR.parent  # index.html and images/ live here

DEBUG = os.environ.get('ADDOHA_DEBUG') == '1'
SECRET_KEY = os.environ.get('ADDOHA_SECRET_KEY') or ('local-development-only' if DEBUG else '')
ALLOWED_HOSTS = os.environ.get('ADDOHA_HOSTS', 'localhost,127.0.0.1').split(',')

INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.staticfiles',
    'portal',
]
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'portal.security.headers',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]
ROOT_URLCONF = 'addoha.urls'
WSGI_APPLICATION = 'addoha.wsgi.application'

if os.environ.get('ADDOHA_DB') == 'postgres':
    # connects over the local socket as the system user, so there is no database password
    DATABASES = {'default': {'ENGINE': 'django.db.backends.postgresql', 'NAME': 'addoha',
                             'HOST': '/var/run/postgresql'}}
else:
    DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': BASE_DIR / 'db.sqlite3'}}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
]

HTTPS = os.environ.get('ADDOHA_HTTPS') == '1'
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = HTTPS
if HTTPS:  # nginx handles the encryption and says so in this header
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_HSTS_SECONDS = 365 * 24 * 60 * 60  # browsers then refuse to open the site without encryption
    SECURE_SSL_REDIRECT = True
# own cookie names, because other applications share this server's address
# "__Host-" makes browsers refuse a copy set by any other site or without encryption
SESSION_COOKIE_NAME = '__Host-addoha_session' if HTTPS else 'addoha_session'
CSRF_COOKIE_NAME = '__Host-addoha_csrf' if HTTPS else 'addoha_csrf'
SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = 'Strict'
SESSION_COOKIE_AGE = 60 * 60 * 8
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024

# The number donors send bKash gifts to, shown on the donate page. Kept out of the public repository.
BKASH_NUMBER = re.sub(r'\D', '', os.environ.get('ADDOHA_BKASH_NUMBER', '')).removeprefix('88')

TIME_ZONE = 'Asia/Dhaka'
USE_TZ = True
DEFAULT_AUTO_FIELD = 'django.db.models.AutoField'
STATIC_URL = '/static/'
STATIC_ROOT = os.environ.get('ADDOHA_STATIC_ROOT') or BASE_DIR / 'staticfiles'

# errors go to the service log
LOGGING = {
    'version': 1, 'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'loggers': {'django.request': {'handlers': ['console'], 'level': 'ERROR'}},
}
