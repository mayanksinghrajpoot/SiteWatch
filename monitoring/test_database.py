import os
import tempfile
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from config.database import postgres_config
from config.env import load_env_file


class PostgresConfigTests(SimpleTestCase):
    def test_direct_neon_url_keeps_a_short_connection(self):
        config = postgres_config(
            "postgresql://neondb_owner:p%40ss@ep-cool.ap-southeast-1.aws.neon.tech/neondb?channel_binding=require"
        )
        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["NAME"], "neondb")
        self.assertEqual(config["USER"], "neondb_owner")
        self.assertEqual(config["PASSWORD"], "p@ss")
        self.assertEqual(config["PORT"], "5432")
        self.assertEqual(config["CONN_MAX_AGE"], 60)
        self.assertTrue(config["CONN_HEALTH_CHECKS"])
        self.assertEqual(config["OPTIONS"]["sslmode"], "require")
        self.assertEqual(config["OPTIONS"]["channel_binding"], "require")
        self.assertNotIn("DISABLE_SERVER_SIDE_CURSORS", config)

    def test_pooler_disables_persistent_connections_and_server_cursors(self):
        config = postgres_config(
            "postgresql://neondb_owner:secret@ep-cool-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
        )
        self.assertEqual(config["CONN_MAX_AGE"], 0)
        self.assertTrue(config["DISABLE_SERVER_SIDE_CURSORS"])
        self.assertEqual(config["OPTIONS"]["sslmode"], "require")

    def test_non_postgres_url_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            postgres_config("mysql://user:pass@localhost/sitewatch")


class EnvFileTests(SimpleTestCase):
    def test_load_does_not_override_existing_variables(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text('DATABASE_URL=postgresql://from-file/db\nexport DJANGO_DEBUG="0"\n# comment\n')
            previous_url = os.environ.get("DATABASE_URL")
            previous_debug = os.environ.get("DJANGO_DEBUG")
            os.environ["DATABASE_URL"] = "postgresql://already-set/db"
            os.environ.pop("DJANGO_DEBUG", None)
            try:
                load_env_file(path)
                self.assertEqual(os.environ["DATABASE_URL"], "postgresql://already-set/db")
                self.assertEqual(os.environ["DJANGO_DEBUG"], "0")
            finally:
                if previous_url is None:
                    os.environ.pop("DATABASE_URL", None)
                else:
                    os.environ["DATABASE_URL"] = previous_url
                if previous_debug is None:
                    os.environ.pop("DJANGO_DEBUG", None)
                else:
                    os.environ["DJANGO_DEBUG"] = previous_debug
