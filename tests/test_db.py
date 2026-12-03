import importlib.util
import io
import os
import unittest
from contextlib import ExitStack, redirect_stdout
from unittest.mock import create_autospec, patch

from peewee import MySQLDatabase, OperationalError, SqliteDatabase

with patch.dict(os.environ, {"TESTING": "true"}):
    import app as portfolio

TimelinePost = portfolio.TimelinePost

class TestTimelinePost(unittest.TestCase):
    def setUp(self):
        test_db = SqliteDatabase(":memory:")
        resources = ExitStack()
        self.addCleanup(resources.close)
        resources.enter_context(
            test_db.bind_ctx([TimelinePost], bind_refs=False, bind_backrefs=False)
        )
        test_db.connect()
        resources.callback(test_db.close)
        test_db.create_tables([TimelinePost])

    def test_timeline_post(self):
        first_post = TimelinePost.create(name="John Doe",
                                         email='john@example.com', content='Hello world, I\'m John!')
        assert first_post.id == 1
        second_post = TimelinePost.create(name="Jane Doe",
                                          email="jane@example.com", content='Hello world, I\'m Jane!')
        assert second_post.id == 2

        # Get timeline posts and assert that they are correct
        timeline_posts = list(TimelinePost.select().order_by(TimelinePost.created_at.desc()))
        self.assertEqual(len(timeline_posts), 2)
        self.assertEqual(timeline_posts[0].name, 'Jane Doe')
        self.assertEqual(timeline_posts[1].email, 'john@example.com')
        self.assertEqual(
            timeline_posts[0].content,
            'Hello world, I\'m Jane!'
        )


class TestDatabaseStartup(unittest.TestCase):
    def run_startup(self, database, environ):
        # Execute in a fresh module without replacing the app used by other tests.
        spec = importlib.util.spec_from_file_location("app", portfolio.__file__)
        module = importlib.util.module_from_spec(spec)
        output = io.StringIO()
        with patch.dict(os.environ, environ, clear=True), \
             patch("dotenv.load_dotenv"), \
             patch("peewee.MySQLDatabase", return_value=database) as factory, \
             redirect_stdout(output):
            spec.loader.exec_module(module)
        return module, factory, output.getvalue()

    def test_startup_uses_open_connection_to_create_tables(self):
        database = create_autospec(MySQLDatabase, instance=True)
        database.is_closed.return_value = False
        module, factory, output = self.run_startup(database, {
            "MYSQL_DATABASE": "primary_test",
            "MYSQL_DB": "fallback_test",
            "MYSQL_USER": "test_user",
            "MYSQL_PASSWORD": "test_password",
            "MYSQL_HOST": "test_host",
        })

        factory.assert_called_once_with(
            "primary_test", user="test_user", password="test_password",
            host="test_host", port=3306
        )
        database.connect.assert_not_called()
        database.create_tables.assert_called_once_with([module.TimelinePost])
        self.assertNotIn("Database connection deferred", output)

    def test_startup_defers_connection_failure_and_retries_on_request(self):
        database = create_autospec(MySQLDatabase, instance=True)
        database.is_closed.return_value = True
        database.connect.side_effect = [OperationalError("database unavailable"), None]
        module, factory, output = self.run_startup(database, {"MYSQL_DB": "fallback_test"})

        factory.assert_called_once_with(
            "fallback_test", user=None, password=None, host="mysql", port=3306
        )
        database.connect.assert_called_once_with()
        database.create_tables.assert_not_called()
        self.assertIn("Database connection deferred on startup: database unavailable", output)

        with patch.dict(os.environ, {"TESTING": "true"}), module.app.test_request_context("/"):
            module.app.preprocess_request()
        self.assertEqual(database.connect.call_count, 2)
        database.create_tables.assert_called_once_with([module.TimelinePost])
