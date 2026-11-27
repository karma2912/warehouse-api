"""
Django settings for the warehouse API.

Everything environment-specific is read from environment variables so the same
code runs locally (SQLite) and when hosted (DATABASE_URL, e.g. Postgres).
A local .env file is loaded if python-dotenv is installed; real environment
variables always take precedence over it.
"""
import os
import sys
import warnings
from datetime import timedelta
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")  # does not override variables already set
except ImportError:
    pass


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def env_list(name, default=""):
    """Comma-separated env var -> list of non-empty, trimmed items."""
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


# --- Core -------------------------------------------------------------------

DEBUG = env_bool("DEBUG", False)

# A hosted deployment always has DATABASE_URL (it needs a persistent database), so a
# missing SECRET_KEY there is a configuration error. Locally (DEBUG, or SQLite-only
# evaluation with no env vars) an insecure fallback keeps `migrate`/`test` zero-config.
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG or not DATABASE_URL:
        SECRET_KEY = "local-only-insecure-secret-key"
    else:
        raise ImproperlyConfigured("SECRET_KEY must be set for a hosted (DATABASE_URL) deployment.")

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")
# Render sets this to the service's own hostname (xxx.onrender.com).
if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):
    ALLOWED_HOSTS.append(os.environ["RENDER_EXTERNAL_HOSTNAME"])

# Hosted, HTTPS ends at the provider's proxy, which forwards plain HTTP and says so in
# this header; without it Django would think every request was insecure.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Origins must not end with "/" (django-cors-headers rejects them), so strip it
# in case a value such as "http://127.0.0.1:5173/" is supplied.
CORS_ALLOWED_ORIGINS = [o.rstrip("/") for o in env_list("CORS_ALLOWED_ORIGINS")]
CSRF_TRUSTED_ORIGINS = [o.rstrip("/") for o in env_list("CSRF_TRUSTED_ORIGINS")]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "warehouse",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",  # must come before CommonMiddleware
    "django.middleware.common.CommonMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

AUTH_USER_MODEL = "warehouse.User"

# --- Database -----------------------------------------------------------------
# DATABASE_URL (hosted) wins if set; otherwise SQLite at SQLITE_PATH (local evaluation).

if DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=600,  # reuse connections between requests
            conn_health_checks=True,  # Neon suspends idle databases; reconnect if the old link died
            ssl_require=env_bool("DATABASE_SSL_REQUIRE", True),  # Neon requires sslmode=require
        )
    }
    # Needed if DATABASE_URL points at a connection pooler (e.g. Neon's "-pooler" host).
    DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("SQLITE_PATH") or str(BASE_DIR / "db.sqlite3"),
            "OPTIONS": {
                # Wait for a lock instead of failing immediately with "database is locked".
                "timeout": 20,
                # Take the write lock at the start of every transaction.atomic() block,
                # so concurrent load/unload requests are serialised on SQLite.
                "transaction_mode": "IMMEDIATE",
            },
        }
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Auth ----------------------------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Real password hashing is deliberately slow; during `manage.py test` speed matters more.
if len(sys.argv) > 1 and sys.argv[1] == "test":
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Login tokens stop working this long after login (the user simply logs in again).
AUTH_TOKEN_TTL = timedelta(days=7)

REST_FRAMEWORK = {
    # Token only (no session auth): the UI sends "Authorization: Token <key>",
    # so there are no cookies and no CSRF handling across origins.
    "DEFAULT_AUTHENTICATION_CLASSES": ["warehouse.authentication.MultiTokenAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["warehouse.permissions.IsActiveUser"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "EXCEPTION_HANDLER": "warehouse.exceptions.api_exception_handler",
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

# --- Time ------------------------------------------------------------------------

LANGUAGE_CODE = "en-us"
TIME_ZONE = os.environ.get("TIME_ZONE", "Asia/Kolkata")
USE_I18N = True
USE_TZ = True

# --- Static files (served by WhiteNoise) ----------------------------------------------

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Until `collectstatic` has run (e.g. local evaluation) the folder doesn't exist; that's fine.
warnings.filterwarnings("ignore", message="No directory at", category=UserWarning)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

# --- Logging ---------------------------------------------------------------------------
# Print warnings and errors (with tracebacks) to the console, so they appear in the
# hosting provider's logs. Django only does this by default when DEBUG is on.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    # 4xx responses (wrong role, conflicts, ...) are normal; only log real 5xx errors.
    "loggers": {"django.request": {"level": "ERROR"}},
}
