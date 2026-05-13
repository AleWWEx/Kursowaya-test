"""
Настройки для автотестов: SQLite в памяти (без PostgreSQL).
Запуск: python manage.py test --settings=config.test_settings
"""
from .settings import *  # noqa: F403

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]
