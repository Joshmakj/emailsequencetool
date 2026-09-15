import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding='utf-8').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_env_file(BASE_DIR / '.env')


def _as_bool(value: str, default: bool = False) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: str, default: int) -> int:
    if value is None or not str(value).strip():
        return default
    return int(value)


SECRET_KEY = os.getenv('DJANGO_SECRET_KEY', 'django-insecure-falayn-local-dev-key')
DEBUG = _as_bool(os.getenv('DEBUG', 'true'))  # Default to True for development
ALLOWED_HOSTS = os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'dashboard',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'falayn_site.urls'

# Admin email configuration for error notifications
ADMINS = [
    ('Admin', os.getenv('ADMIN_EMAIL', 'admin@yourdomain.com')),
]
MANAGERS = ADMINS

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'falayn_site.wsgi.application'
ASGI_APPLICATION = 'falayn_site.asgi.application'

DATABASES = {
    'default': (
        {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.getenv('POSTGRES_DB', ''),
            'USER': os.getenv('POSTGRES_USER', ''),
            'PASSWORD': os.getenv('POSTGRES_PASSWORD', ''),
            'HOST': os.getenv('POSTGRES_HOST', 'localhost'),
            'PORT': os.getenv('POSTGRES_PORT', '5432'),
        }
        if os.getenv('POSTGRES_DB')
        else {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    )
}

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Calcutta'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# SMTP configuration
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.getenv('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = _as_int(os.getenv('EMAIL_PORT'), 587)
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = ''.join(os.getenv('EMAIL_HOST_PASSWORD', '').split())
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'true').lower() == 'true'
EMAIL_USE_SSL = os.getenv('EMAIL_USE_SSL', 'false').lower() == 'true'
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', EMAIL_HOST_USER or '')
EMAIL_TRANSPORT = os.getenv('EMAIL_TRANSPORT', 'smtp').strip().lower() or 'smtp'  # smtp | api
EMAIL_API_PROVIDER = os.getenv('EMAIL_API_PROVIDER', 'sendgrid').strip().lower() or 'sendgrid'  # sendgrid | resend
EMAIL_API_KEY = os.getenv('EMAIL_API_KEY', '')
SENDGRID_API_URL = os.getenv('SENDGRID_API_URL', 'https://api.sendgrid.com/v3/mail/send')
RESEND_API_URL = os.getenv('RESEND_API_URL', 'https://api.resend.com/emails')
DELIVERY_MAX_RETRIES = _as_int(os.getenv('DELIVERY_MAX_RETRIES'), 3)
DELIVERY_RETRY_DELAY_SECONDS = _as_int(os.getenv('DELIVERY_RETRY_DELAY_SECONDS'), 120)

# Deliverability guardrails
DAILY_SEND_LIMIT = _as_int(os.getenv('DAILY_SEND_LIMIT'), 120)
SEQUENCE_MAX_TOUCHES = _as_int(os.getenv('SEQUENCE_MAX_TOUCHES'), 5)
AUTOMATION_MAX_TOUCHES = _as_int(os.getenv('AUTOMATION_MAX_TOUCHES'), 12)
MIN_FOLLOWUP_GAP_DAYS = _as_int(os.getenv('MIN_FOLLOWUP_GAP_DAYS'), 2)
MAX_FOLLOWUP_GAP_DAYS = _as_int(os.getenv('MAX_FOLLOWUP_GAP_DAYS'), 4)
BOUNCE_WEBHOOK_KEY = os.getenv('BOUNCE_WEBHOOK_KEY', '')
REPLY_WEBHOOK_KEY = os.getenv('REPLY_WEBHOOK_KEY', '')
SITE_BASE_URL = os.getenv('SITE_BASE_URL', '')
GMAIL_PRIMARY_MODE = _as_bool(os.getenv('GMAIL_PRIMARY_MODE', 'false'))
AUTO_SEQUENCE_TICK_ON_REQUEST = _as_bool(os.getenv('AUTO_SEQUENCE_TICK_ON_REQUEST', 'true'))
AUTO_SEQUENCE_TICK_INTERVAL_SECONDS = _as_int(os.getenv('AUTO_SEQUENCE_TICK_INTERVAL_SECONDS'), 30)

# Security hardening switches
REQUIRE_LOGIN_FOR_APP = _as_bool(os.getenv('REQUIRE_LOGIN_FOR_APP', 'false'))
APP_API_WRITE_KEY = os.getenv('APP_API_WRITE_KEY', '')
TRACKING_LINK_TTL_SECONDS = _as_int(os.getenv('TRACKING_LINK_TTL_SECONDS'), 60 * 60 * 24 * 30)

# Production security settings
if not DEBUG:
    SECURE_SSL_REDIRECT = _as_bool(os.getenv('SECURE_SSL_REDIRECT', 'true'))
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = _as_int(os.getenv('SECURE_HSTS_SECONDS'), 31536000)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_SECURITY_POLICY = {
        "default-src": ("'self'",),
        "script-src": ("'self'", "'unsafe-inline'", "cdn.jsdelivr.net"),
        "style-src": ("'self'", "'unsafe-inline'", "fonts.googleapis.com"),
        "font-src": ("'self'", "fonts.gstatic.com"),
        "img-src": ("'self'", "data:", "https:"),
    }

# CSRF and CORS configuration
CSRF_TRUSTED_ORIGINS = os.getenv('CSRF_TRUSTED_ORIGINS', 'http://localhost:8000').split(',')

# Logging configuration
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {process:d} {thread:d} {message}',
            'style': '{',
        },
        'simple': {
            'format': '{levelname} {message}',
            'style': '{',
        },
    },
    'filters': {
        'require_debug_false': {
            '()': 'django.utils.log.RequireDebugFalse',
        },
        'require_debug_true': {
            '()': 'django.utils.log.RequireDebugTrue',
        },
    },
    'handlers': {
        'console': {
            'level': 'INFO',
            'class': 'logging.StreamHandler',
            'formatter': 'simple',
        },
        'file': {
            'level': 'WARNING',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': BASE_DIR / 'logs' / 'django.log',
            'maxBytes': 1024 * 1024 * 10,
            'backupCount': 10,
            'formatter': 'verbose',
        },
        'mail_admins': {
            'level': 'ERROR',
            'filters': ['require_debug_false'],
            'class': 'django.utils.log.AdminEmailHandler',
        }
    },
    'loggers': {
        'django': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
        },
        'django.request': {
            'handlers': ['mail_admins', 'file'],
            'level': 'ERROR',
            'propagate': False,
        },
        'dashboard': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
        },
    },
}
