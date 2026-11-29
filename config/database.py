from urllib.parse import parse_qs, unquote, urlparse

from django.core.exceptions import ImproperlyConfigured

LIBPQ_OPTIONS = ("sslmode", "channel_binding", "connect_timeout", "sslrootcert")


def sqlite_config(path):
    return {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": path,
    }


def postgres_config(url):
    """Turn a Neon (or any Postgres) URL into Django's DATABASES entry.

    A host containing ``-pooler`` is Neon's PgBouncer endpoint. Persistent
    connections and server-side cursors break in that mode, so both are off.
    A direct host keeps a short-lived connection and checks it before reuse,
    which survives Neon suspending the compute.
    """
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise ImproperlyConfigured("DATABASE_URL must start with postgres:// or postgresql://.")
    if not parsed.hostname or not parsed.path or parsed.path == "/":
        raise ImproperlyConfigured("DATABASE_URL needs a host and a database name.")

    query = parse_qs(parsed.query)
    options = {}
    for key in LIBPQ_OPTIONS:
        values = query.get(key)
        if values and values[0]:
            options[key] = values[0]
    options.setdefault("sslmode", "require")

    host = parsed.hostname
    pooled = "-pooler" in host
    config = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": unquote(parsed.path.lstrip("/")),
        "USER": unquote(parsed.username or ""),
        "PASSWORD": unquote(parsed.password or ""),
        "HOST": host,
        "PORT": str(parsed.port or 5432),
        "CONN_MAX_AGE": 0 if pooled else 60,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": options,
    }
    if pooled:
        config["DISABLE_SERVER_SIDE_CURSORS"] = True
    return config
