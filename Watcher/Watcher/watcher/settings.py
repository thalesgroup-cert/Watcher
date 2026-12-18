"""Django settings of Watcher: https://docs.djangoproject.com/en/stable/ref/settings/"""

import os
import sys

import ldap
from django_auth_ldap.config import LDAPSearch
from datetime import timedelta

# LiteLLM reads the price list it ships with, instead of downloading it at each start of Django (each
# manage.py command): behind a proxy or offline, the download times out and fills the output with warnings.
# LITELLM_LOCAL_MODEL_COST_MAP=False in .env downloads the latest one.
os.environ.setdefault('LITELLM_LOCAL_MODEL_COST_MAP', 'True')

# LDAP Setup
AUTH_LDAP_SERVER_URI = os.environ.get('AUTH_LDAP_SERVER_URI', "")

# TLS/SSL Certificate Verification
AUTH_LDAP_VERIFY_SSL = os.environ.get('AUTH_LDAP_VERIFY_SSL', 'False')
if AUTH_LDAP_VERIFY_SSL == 'False':
    AUTH_LDAP_GLOBAL_OPTIONS = {ldap.OPT_X_TLS_REQUIRE_CERT: ldap.OPT_X_TLS_NEVER}

AUTH_LDAP_BIND_DN = os.environ.get('AUTH_LDAP_BIND_DN', "")
AUTH_LDAP_BIND_PASSWORD = os.environ.get('AUTH_LDAP_BIND_PASSWORD', "")

AUTH_LDAP_USER_SEARCH = LDAPSearch(os.environ.get('AUTH_LDAP_BASE_DN', ""),
                                   ldap.SCOPE_SUBTREE,
                                   os.environ.get('AUTH_LDAP_FILTER', "(uid=%(user)s)"))

AUTH_LDAP_USER_ATTR_MAP = {
    "first_name": "givenName",
    "last_name": "sn",
    "email": "mail"
}

AUTHENTICATION_BACKENDS = (
    "django_auth_ldap.backend.LDAPBackend",
    "accounts.oidc.WatcherOIDCBackend",
    "django.contrib.auth.backends.ModelBackend",
)

# Build paths inside the project like this: os.path.join(BASE_DIR, ...)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/1.11/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret! You can set DJANGO_SECRET_KEY environment variable
# to change it within the .env file.
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '9t4yzl@%fg*vd-@%jxn%e29v)j_pl_9-qu(onjic((jfca$z(!')
if SECRET_KEY == '':
    SECRET_KEY = '9t4yzl@%fg*vd-@%jxn%e29v)j_pl_9-qu(onjic((jfca$z(!'

# SECURITY WARNING: keep this key secret in production! You can set CONNECTORS_ENCRYPTION_KEY
# environment variable to change it within the .env file. It encrypts sensitive connector credentials.
CONNECTORS_ENCRYPTION_KEY = os.environ.get('CONNECTORS_ENCRYPTION_KEY', 'mGcn94AWsOHh8i4s0yHshr4wcoPnmAnsqZXZPcrRbtY=')
if CONNECTORS_ENCRYPTION_KEY == '':
    CONNECTORS_ENCRYPTION_KEY = 'mGcn94AWsOHh8i4s0yHshr4wcoPnmAnsqZXZPcrRbtY='

# SECURITY WARNING: In production please put DJANGO_DEBUG environment variable to False in the .env file!
DEBUG = os.environ.get('DJANGO_DEBUG', '') != 'False'

ALLOWED_HOSTS = [
    '0.0.0.0',
    '127.0.0.1',
    'localhost',
] + os.environ.get('ALLOWED_HOSTS', '').split(',')

if os.environ.get('CSRF_TRUSTED_ORIGINS', '') != '':
    CSRF_TRUSTED_ORIGINS = [
        'https://' + os.environ.get('CSRF_TRUSTED_ORIGINS', ''),
        'http://' + os.environ.get('CSRF_TRUSTED_ORIGINS', '')
    ]

# threats_watcher APP settings
# Will use django-constance to store these settings in db

# Feed Parser Configuration
POSTS_DEPTH = 30
WORDS_OCCURRENCE = 5
# Example for daily watch : PostsDepth = 30 et WordsOccurrence = 5
# Example for a continuous watch : PostsDepth = 3 et WordsOccurrence = 8
# Example for a Monday morning watch : PostsDepth = 50 et WordsOccurrence = 0

# Email Configuration
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.environ.get('SMTP_SERVER', '') 
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 25))
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', False)
if EMAIL_USE_TLS == "True":
    EMAIL_USE_TLS = True
if EMAIL_USE_TLS == "False":
    EMAIL_USE_TLS = False
EMAIL_USE_SSL = os.environ.get('EMAIL_USE_SSL', False)
if EMAIL_USE_SSL == "True":
    EMAIL_USE_SSL = True
if EMAIL_USE_SSL == "False":
    EMAIL_USE_SSL = False
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '') 
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')  
EMAIL_FROM = os.environ.get('EMAIL_FROM', '')  
SUBJECT_TAG_SITE_MONITORING = os.environ.get('SUBJECT_TAG_SITE_MONITORING', 'INCIDENT')
# Display at the end of the email notification
EMAIL_CLASSIFICATION = os.environ.get('EMAIL_CLASSIFICATION', 'Internal')
# Website url, link in e-mails body
WATCHER_URL = os.environ.get('WATCHER_URL', '')

# Screenshot service (the `screenshotter` container): empty switches the screenshots of the monitored pages off
SCREENSHOT_SERVICE_URL = os.environ.get('SCREENSHOT_SERVICE_URL', '')
SCREENSHOT_TIMEOUT = int(os.environ.get('SCREENSHOT_TIMEOUT', '60'))
# Screenshots kept for each object (the oldest are deleted)
SCREENSHOT_KEEP = int(os.environ.get('SCREENSHOT_KEEP', '10'))

# Cyber Watch keeps the CVEs and the ransomware victims this many days, then a nightly job takes them out (0 keeps everything).
# The CVEs exploited in the wild (CISA catalogue) and what a watch rule matched always stay.
CYBER_WATCH_CVE_RETENTION_DAYS = int(os.environ.get('CYBER_WATCH_CVE_RETENTION_DAYS', '365'))
CYBER_WATCH_VICTIM_RETENTION_DAYS = int(os.environ.get('CYBER_WATCH_VICTIM_RETENTION_DAYS', '365'))
# The AI summaries (one more at each Regenerate) and the activity journal (every change made in the modules); 0 keeps everything
# From this many alerts of one notification in a job run, Slack and Citadel get one message that lists them (0 = never group)
NOTIFICATION_DIGEST_THRESHOLD = int(os.environ.get('NOTIFICATION_DIGEST_THRESHOLD', '4'))
SUMMARY_RETENTION_DAYS = int(os.environ.get('SUMMARY_RETENTION_DAYS', '90'))
TIMELINE_RETENTION_DAYS = int(os.environ.get('TIMELINE_RETENTION_DAYS', '365'))
# Computing threads the entity model (Threats Watcher) may use while it reads the titles; 0 leaves torch free to take every core
NER_TORCH_THREADS = int(os.environ.get('NER_TORCH_THREADS', '2'))
# Watcher Logo
WATCHER_LOGO = os.environ.get('WATCHER_LOGO', '')
GITHUB_LOGO = os.environ.get('GITHUB_LOGO', '')

# Help button (custom link shown in the Header help dropdown)
WATCHER_HELP_BUTTON_LABEL = os.environ.get('WATCHER_HELP_BUTTON_LABEL', 'API Docs')
WATCHER_HELP_BUTTON_URL   = os.environ.get('WATCHER_HELP_BUTTON_URL',   '/api/docs/')
WATCHER_DOCS_URL = os.environ.get('WATCHER_DOCS_URL', 'https://thalesgroup-cert.github.io/Watcher/')
WATCHER_SUPPORT_EMAIL = os.environ.get('WATCHER_SUPPORT_EMAIL', '')

# Maximum number of lines accepted by a single bulk-create request ("One item per line" forms)
BULK_CREATE_MAX_ITEMS = int(os.environ.get('BULK_CREATE_MAX_ITEMS', 200))
# Maximum number of selected rows accepted by a bulk update / delete / export request
BULK_ACTION_MAX_ITEMS = int(os.environ.get('BULK_ACTION_MAX_ITEMS', 200))

# Proxy setup
HTTP_PROXY = os.environ.get('HTTP_PROXY', '')
HTTPS_PROXY = os.environ.get('HTTPS_PROXY', '')

# The certificates of the AI endpoints are checked, the API keys go to them. Only an endpoint with a self-signed certificate
# needs LITELLM_VERIFY_SSL=False (or CA_PATH, to trust its authority).
LITELLM_VERIFY_SSL = os.environ.get('LITELLM_VERIFY_SSL', 'True')

CA_PATH = os.environ.get('CA_PATH', '')
if CA_PATH and os.path.exists(CA_PATH):
    os.environ['REQUESTS_CA_BUNDLE'] = CA_PATH
    os.environ['SSL_CERT_FILE'] = CA_PATH

# CertStream URL
CERT_STREAM_URL = os.environ.get('CERT_STREAM_URL', 'wss://certstream.calidog.io')

# Link to SearxNG Server API. An empty value (left by older deployment/.env files, loaded after
# the root .env) falls back to the default instead of switching Data Leak off.
DATA_LEAK_SEARX_URL = os.environ.get('DATA_LEAK_SEARX_URL') or 'http://searxng:8080/'

# Suspicious, the phishing analysis platform of the CERT (read only; an empty address switches it off)
SUSPICIOUS_URL = os.environ.get('SUSPICIOUS_URL', '')
SUSPICIOUS_API_KEY = os.environ.get('SUSPICIOUS_API_KEY', '')
SUSPICIOUS_VERIFY_SSL = os.environ.get('SUSPICIOUS_VERIFY_SSL', 'True')

# Cyber Watch - External Threat Intelligence APIs
CYBER_WATCH_CVE_API_URL = os.environ.get('CYBER_WATCH_CVE_API_URL', 'https://cve.circl.lu/api/last')
# CISA's catalogue of the vulnerabilities exploited in the wild (once a day) and FIRST.org's EPSS scores (once a day). Empty: off.
CYBER_WATCH_KEV_URL = os.environ.get('CYBER_WATCH_KEV_URL', 'https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json')
CYBER_WATCH_EPSS_API_URL = os.environ.get('CYBER_WATCH_EPSS_API_URL', 'https://api.first.org/data/v1/epss')
CYBER_WATCH_RANSOMWARE_GROUPS_URL = os.environ.get('CYBER_WATCH_RANSOMWARE_GROUPS_URL', 'https://api.ransomware.live/v2/groups')
CYBER_WATCH_RANSOMWARE_VICTIMS_URL = os.environ.get('CYBER_WATCH_RANSOMWARE_VICTIMS_URL', 'https://api.ransomware.live/v2/recentvictims')
CYBER_WATCH_RANSOMLOOK_GROUPS_URL = os.environ.get('CYBER_WATCH_RANSOMLOOK_GROUPS_URL', 'https://www.ransomlook.io/api/groups')
CYBER_WATCH_RANSOMLOOK_RECENT_URL = os.environ.get('CYBER_WATCH_RANSOMLOOK_RECENT_URL', 'https://www.ransomlook.io/api/recent')
CYBER_WATCH_RANSOMLOOK_ACTORS_URL = os.environ.get('CYBER_WATCH_RANSOMLOOK_ACTORS_URL', 'https://www.ransomlook.io/api/actors')

# The Hive Setup
THE_HIVE_URL = os.environ.get('THE_HIVE_URL', '')
THE_HIVE_VERIFY_SSL = os.environ.get('THE_HIVE_VERIFY_SSL', False)
if THE_HIVE_VERIFY_SSL == "True":
    THE_HIVE_VERIFY_SSL = True
if THE_HIVE_VERIFY_SSL == "False":
    THE_HIVE_VERIFY_SSL = False
THE_HIVE_KEY = os.environ.get('THE_HIVE_KEY', '')
THE_HIVE_CUSTOM_FIELD = os.environ.get('THE_HIVE_CUSTOM_FIELD', 'watcher-id')
THE_HIVE_EMAIL_SENDER = os.environ.get('THE_HIVE_EMAIL_SENDER', 'watcher@watcher.com')
THE_HIVE_TAGS = os.environ.get('THE_HIVE_TAGS', "Watcher,Impersonation,Malicious Domain,Typosquatting").split(",")

# MISP Setup
MISP_URL = os.environ.get('MISP_URL', 'https://127.0.0.1')
MISP_VERIFY_SSL = os.environ.get('MISP_VERIFY_SSL', False)
if MISP_VERIFY_SSL == "True":
    MISP_VERIFY_SSL = True
if MISP_VERIFY_SSL == "False":
    MISP_VERIFY_SSL = False
MISP_KEY = os.environ.get('MISP_KEY', '')
MISP_TICKETING_URL = os.environ.get('MISP_TICKETING_URL', '')
MISP_TAGS = os.environ.get('MISP_TAGS', "Watcher,Impersonation,Malicious Domain,Typosquatting,tlp:amber").split(",")

# Slack configuration
SLACK_API_TOKEN = os.environ.get('SLACK_API_TOKEN', '')
SLACK_CHANNEL = os.environ.get('SLACK_CHANNEL', '')

# Citadel configuration
CITADEL_API_TOKEN = os.environ.get('CITADEL_API_TOKEN', '')
CITADEL_ROOM_ID = os.environ.get('CITADEL_ROOM_ID', '')
CITADEL_URL = os.environ.get('CITADEL_URL', '')

# Weekly Summary Configuration
WEEKLY_SUMMARY_DAY = os.environ.get('WEEKLY_SUMMARY_DAY', 'Thursday')
WEEKLY_SUMMARY_HOUR = os.environ.get('WEEKLY_SUMMARY_HOUR', '09:30')

# Breaking News Configuration
BREAKING_NEWS_THRESHOLD = int(os.environ.get('BREAKING_NEWS_THRESHOLD', 15))

# Dangling DNS: proxy of the HTTP probe, 'env', 'direct' or a proxy URL
DANGLING_PROBE_PROXY = os.environ.get('DANGLING_PROBE_PROXY', 'env').strip() or 'env'
# Name servers of the DNS probes, empty for the system resolver
DANGLING_DNS_RESOLVERS = [r.strip() for r in os.environ.get('DANGLING_DNS_RESOLVERS', '').split(',') if r.strip()]
# Hours before a pending name without CNAME is checked again
DANGLING_PENDING_RECHECK_HOURS = int(os.environ.get('DANGLING_PENDING_RECHECK_HOURS', 24))
# A re-check run stops after these minutes and the next one goes on
DANGLING_RECHECK_MAX_MINUTES = int(os.environ.get('DANGLING_RECHECK_MAX_MINUTES', 300))

#Configuration LLM
OPENAI_API_KEY = os.environ.get('OPENAI_API_KEY', '')
OPENAI_MODEL = os.environ.get('OPENAI_MODEL', '')
OPENAI_BASE_URL = os.environ.get('OPENAI_BASE_URL', '')

ANTHROPIC_API_KEY = os.environ.get('ANTHROPIC_API_KEY', '')
ANTHROPIC_MODEL = os.environ.get('ANTHROPIC_MODEL', '')
ANTHROPIC_BASE_URL = os.environ.get('ANTHROPIC_BASE_URL', '')

GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
GEMINI_MODEL = os.environ.get('GEMINI_MODEL', '')
GEMINI_BASE_URL = os.environ.get('GEMINI_BASE_URL', '')

OLLAMA_API_URL = os.environ.get('OLLAMA_API_URL', '')
OLLAMA_MODEL = os.environ.get('OLLAMA_MODEL', '')
OLLAMA_API_KEY = os.environ.get('OLLAMA_API_KEY', '')

# Local AI: the llm container (llama.cpp), used when no other AI answers
LOCAL_LLM_URL = os.environ.get('LOCAL_LLM_URL', 'http://llm:8080/v1')
LOCAL_LLM_MODEL = os.environ.get('LOCAL_LLM_MODEL', 'openai/local-model')
LOCAL_LLM_KEY = os.environ.get('LOCAL_LLM_KEY', '')

#Configuration LLM enterprise
GENERIC_LLM_URL = os.environ.get('GENERIC_LLM_URL', '')
GENERIC_LLM_KEY = os.environ.get('GENERIC_LLM_KEY', '')
GENERIC_LLM_MODEL = os.environ.get('GENERIC_LLM_MODEL', '')

DEFAULT_LLM_PROVIDER = os.environ.get('DEFAULT_LLM_PROVIDER', '')
FALLBACK_LLM_PROVIDER = os.environ.get('FALLBACK_LLM_PROVIDER', 'local_llm')
# Seconds given to each fallback AI before trying the next one (the default AI and the local AI keep 120)
LLM_FALLBACK_TIMEOUT = int(os.environ.get('LLM_FALLBACK_TIMEOUT', 60))

# Context for IA to Threats Watcher
THREATS_WATCHER_CONTEXT = os.environ.get('THREATS_WATCHER_CONTEXT', '')
ORGANIZATION_NAME = os.environ.get('ORGANIZATION_NAME', '')

# Application definition
INSTALLED_APPS = [
    'django.contrib.contenttypes',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'threats_watcher',
    'rest_framework',
    'frontend',
    'data_leak',
    'site_monitoring',
    'dns_finder',
    'common',
    'knox',
    'django.contrib.admindocs',
    'accounts',
    'import_export',
    'cyber_watch',
    'timeline',
    'connectors',
    'drf_spectacular',
    'mozilla_django_oidc',
    'llm_gateway',
]

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'accounts.core.KnoxCookieAuthentication',
        'knox.auth.TokenAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ),
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}

# Limits of the requests that cost the most (see common/api.py): a capture drives a browser, the search reads every module.
# A test run is not limited.
WATCHER_THROTTLES = {'screenshot': '10/min', 'search': '120/min', 'favicon': '600/min'}
if 'test' in sys.argv:
    WATCHER_THROTTLES = {}

SPECTACULAR_SETTINGS = {
    'TITLE': 'Watcher API',
    'DESCRIPTION': 'Watcher - Open Source AI-powered Cyber Threat Intelligence & Hunting Platform. Developed with Django & React JS. ',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'SECURITY': [{'knoxTokenAuth': []}],
    'COMPONENT_SECURITY_SCHEMES': {
        'knoxTokenAuth': {
            'type': 'apiKey',
            'in': 'header',
            'name': 'Authorization',
            'description': 'Knox token authentication. Format: **Token &lt;your_token&gt;**',
        }
    },
}

REST_KNOX = {
  'SECURE_HASH_ALGORITHM': 'hashlib.sha3_512',
  'TOKEN_TTL': timedelta(hours=10),
}

MIDDLEWARE = [
    # First, so that it sees every request and times all the others (the access log, logs/access.log)
    'common.access_log.AccessLogMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'timeline.middleware.CurrentUserMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'watcher.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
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

# OIDC / SSO
# LOGIN_MODE controls both whether OIDC is active and what the login page shows.
#   'form_only' - only the credential form, no SSO (default)
#   'sso_only' - only the SSO button, no username/password form
#   'both' - SSO button AND credential form
LOGIN_MODE = os.environ.get('LOGIN_MODE', 'form_only')
if LOGIN_MODE not in ('form_only', 'sso_only', 'both'):
    LOGIN_MODE = 'form_only'
OIDC_COMPANY_NAME = os.environ.get('OIDC_COMPANY_NAME', '')

# Required when LOGIN_MODE is 'sso_only' or 'both'
OIDC_RP_CLIENT_ID = os.environ.get('OIDC_RP_CLIENT_ID', '')
OIDC_RP_CLIENT_SECRET = os.environ.get('OIDC_RP_CLIENT_SECRET', '')
OIDC_OP_AUTHORIZATION_ENDPOINT = os.environ.get('OIDC_OP_AUTHORIZATION_ENDPOINT', '')
OIDC_OP_TOKEN_ENDPOINT = os.environ.get('OIDC_OP_TOKEN_ENDPOINT', '')
OIDC_OP_USER_ENDPOINT = os.environ.get('OIDC_OP_USER_ENDPOINT', '')
OIDC_OP_JWKS_ENDPOINT = os.environ.get('OIDC_OP_JWKS_ENDPOINT', '')
OIDC_OP_ISSUER = os.environ.get('OIDC_OP_ISSUER', '')
OIDC_RP_SIGN_ALGO = 'RS256'
OIDC_USE_PKCE = True
OIDC_RP_SCOPES = 'openid email profile'

# When False, SSO login only works for users that already exist (created by an admin);
# no new account is auto-created on first OIDC login. Defaults to True for backward compatibility.
OIDC_CREATE_USER = os.environ.get('OIDC_CREATE_USER', 'True')
if OIDC_CREATE_USER == "True":
    OIDC_CREATE_USER = True
if OIDC_CREATE_USER == "False":
    OIDC_CREATE_USER = False

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True

WSGI_APPLICATION = 'watcher.wsgi.application'

# Database
# https://docs.djangoproject.com/en/1.11/ref/settings/#databases
# SECURITY WARNING: In production please set DB_USER and DB_PASSWORD environment variables in the .env file.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'CONN_MAX_AGE': 0,  # runserver opens a thread per request: persistent connections are never reused (Django docs)
        'NAME': os.environ.get('DB_NAME', 'db_watcher'),
        'USER': os.environ.get('DB_USER', 'watcher'),
        'PASSWORD': os.environ.get('DB_PASSWORD', 'Ee5kZm4fWWAmE9hs'),
        'HOST': os.environ.get('DB_HOST', 'db_watcher'),
        'PORT': '3306',
        'OPTIONS': {
            'init_command': "SET sql_mode='STRICT_TRANS_TABLES'",
            "charset": "utf8mb4",
        },
    }
}

# Password validation
# https://docs.djangoproject.com/en/1.11/ref/settings/#auth-password-validators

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

# Internationalization
# https://docs.djangoproject.com/en/1.11/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = os.environ.get('TZ', 'Europe/Paris')

USE_I18N = True

USE_L10N = True

USE_TZ = False

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/1.11/howto/static-files/

STATIC_URL = '/static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'static')

# Local development only: let WhiteNoise pick up a rebuilt frontend bundle without restarting Django.
WHITENOISE_AUTOREFRESH = os.environ.get('WHITENOISE_AUTOREFRESH', '') == '1'


# Create logs directory if it doesn't exist
LOGS_DIR = os.path.join(BASE_DIR, 'logs')
if not os.path.exists(LOGS_DIR):
    os.makedirs(LOGS_DIR)

TRACE_LEVEL = os.environ.get('TRACE_LEVEL', 'INFO')

# Logging configuration
LOGGING = {
    "version": 1,
    'filters': {
        # The health check of Docker asks the web server for `/` every 30 seconds: its line says nothing
        'skip_health_check': {'()': 'common.access_log.HealthCheckFilter'},
    },
    'formatters': {
        # The format Django gives to the lines of its development server (see django.utils.log.DEFAULT_LOGGING)
        'django.server': {
            '()': 'django.utils.log.ServerFormatter',
            'format': '[{server_time}] {message}',
            'style': '{',
        },
        'access': {
            'format': '{asctime} {levelname} {message}',
            'datefmt': '%Y-%m-%d %H:%M:%S',
            'style': '{',
        },
        'verbose': {
            'format': '{levelname} {asctime} | {message}',
            'style': '{',
        },
        'simple': {
            'format': '{levelname} {message}',
            'style': '{',
        },
        'console': {
            'format': '[{asctime}] {levelname} | {message}',
            'datefmt': '%d/%b/%Y %H:%M:%S',
            'style': '{',
        },
    },
    'handlers': {
        'file_access': {
            'level': TRACE_LEVEL,
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(LOGS_DIR, 'access.log'),
            'formatter': 'access',
            'maxBytes': 10 * 1024 * 1024,
            'backupCount': 5,
        },
        'django.server': {
            'level': 'INFO',
            'class': 'logging.StreamHandler',
            'formatter': 'django.server',
        },
        'console': {
            'level': 'DEBUG',
            'class': 'logging.StreamHandler',
            'formatter': 'console',
        },
        'file_common': {
            'level': TRACE_LEVEL,
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(LOGS_DIR, 'common.log'),
            'formatter': 'verbose',
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 5,
        },
        'file_threats_watcher': {
            'level': TRACE_LEVEL,
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(LOGS_DIR, 'threats_watcher.log'),
            'formatter': 'verbose',
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 3,
        },
        'file_data_leak': {
            'level': TRACE_LEVEL,
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(LOGS_DIR, 'data_leak.log'),
            'formatter': 'verbose',
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 3,
        },
        'file_dns_finder': {
            'level': TRACE_LEVEL,
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(LOGS_DIR, 'dns_finder.log'),
            'formatter': 'verbose',
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 3,
        },
        'file_site_monitoring': {
            'level': TRACE_LEVEL,
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(LOGS_DIR, 'site_monitoring.log'),
            'formatter': 'verbose',
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 3,
        },
        'file_cyber_watch': {
            'level': TRACE_LEVEL,
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(LOGS_DIR, 'cyber_watch.log'),
            'formatter': 'verbose',
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 3,
        },
        'file_connectors': {
            'level': TRACE_LEVEL,
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(LOGS_DIR, 'connectors.log'),
            'formatter': 'verbose',
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 3,
        },
    },
    "loggers": {
        'django.server': {
            'handlers': ['django.server'],
            'level': 'INFO',
            'propagate': False,
            'filters': ['skip_health_check'],
        },
        # Django warns about every 4xx ("Bad Request: /api/..."), without saying who: the access log does it with the user.
        # What stays here is the 5xx, with its traceback.
        'django.request': {'level': 'ERROR'},
        # Who did what (common/access_log.py). ACCESS_LOG_CONSOLE=1 also prints it on the console.
        'watcher.access': {
            'handlers': ['file_access'] + (['console'] if os.environ.get('ACCESS_LOG_CONSOLE') == '1' else []),
            'level': TRACE_LEVEL,
            'propagate': False,
        },
        'watcher.common': {
            'handlers': ['file_common', 'console'], 
            'level': TRACE_LEVEL,
            'propagate': False,
        },
        'watcher.threats_watcher': {
            'handlers': ['file_threats_watcher', 'console'],
            'level': TRACE_LEVEL,
            'propagate': False,
        },
        'watcher.data_leak': {
            'handlers': ['file_data_leak', 'console'],
            'level': TRACE_LEVEL,
            'propagate': False,
        },
        'watcher.dns_finder': {
            'handlers': ['file_dns_finder', 'console'],
            'level': TRACE_LEVEL,
            'propagate': False,
        },
        'watcher.site_monitoring': {
            'handlers': ['file_site_monitoring', 'console'],
            'level': TRACE_LEVEL,
            'propagate': False,
        },
        'watcher.cyber_watch': {
            'handlers': ['file_cyber_watch', 'console'],
            'level': TRACE_LEVEL,
            'propagate': False,
        },
        'watcher.connectors': {
            'handlers': ['file_connectors', 'console'],
            'level': TRACE_LEVEL,
            'propagate': False,
        },
        'llm_gateway': {
            'handlers': ['file_common', 'console'],
            'level': TRACE_LEVEL,
            'propagate': False,
        },
        'watcher': {
            'handlers': ['file_common'],
            'level': TRACE_LEVEL,
            'propagate': False,
        },
    },
    "disable_existing_loggers": False
}
