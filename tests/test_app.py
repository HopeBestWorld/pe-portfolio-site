import os
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

from peewee import SqliteDatabase

with patch.dict(os.environ, {"TESTING": "true"}):
    import app as portfolio

class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        self.resources.enter_context(patch.dict(os.environ, {"TESTING": "true"}))

        self.database = SqliteDatabase(":memory:")
        self.resources.enter_context(self.database.bind_ctx([portfolio.TimelinePost]))
        self.resources.enter_context(patch.object(portfolio, "db", self.database))
        self.database.connect()
        self.resources.callback(self.database.close)
        self.client = portfolio.app.test_client()

    def test_home(self):
        response = self.client.get("/")
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "<title>Hope Best</title>" in html
        assert "software engineer and graduate student" in html
        assert "UnitedHealth Group" in html
        assert "Cornell University" in html

    def test_timeline(self):
        response = self.client.get("/api/timeline_post")
        assert response.status_code == 200
        assert response.is_json

        json = response.get_json()
        assert "timeline_posts" in json
        assert len(json["timeline_posts"]) == 0

        # POST a new timeline post and check the response
        post_response = self.client.post("/api/timeline_post", data={
            "name": "Test User",
            "email": "test@example.com",
            "content": "Hello world"
        })
        assert post_response.status_code == 200
        post_json = post_response.get_json()
        assert post_json["name"] == "Test User"
        assert post_json["email"] == "test@example.com"

        # GET again and confirm the new post is included
        response = self.client.get("/api/timeline_post")
        json = response.get_json()
        assert len(json["timeline_posts"]) == 1
        assert json["timeline_posts"][0]["content"] == "Hello world"

        # Check that the timeline page renders
        page_response = self.client.get("/timeline")
        assert page_response.status_code == 200
        html = page_response.get_data(as_text=True)
        assert "<title>Timeline</title>" in html

    def test_malformed_timeline_post(self):
        # POST request missing name
        response = self.client.post("/api/timeline_post",
                                    data={"email": "john@emxample.com", "content": "Hello world, I'm John!"})
        assert response.status_code == 400
        html = response.get_data(as_text=True)
        assert "Invalid name" in html

        # POST request with empty content
        response = self.client.post("/api/timeline_post",
                                    data={"name": "John Doe", "email": "john@example.com", "content": ""})
        assert response.status_code == 400
        html = response.get_data(as_text=True)
        assert "Invalid content" in html

        # POST request with malformed email
        response = self.client.post("/api/timeline_post",
                                    data={"name": "John Doe", "email": "not-an-email", "content": "Hello world, I'm John!"})
        assert response.status_code == 400
        html = response.get_data(as_text=True)
        assert "Invalid email" in html

    def test_post_validation_boundaries(self):
        endpoint = "/api/timeline_post"
        valid = {"name": "A", "email": "a@b.co", "content": "Z"}
        for field, value in (
            ("name", ""),
            ("email", None),
            ("email", ""),
            ("email", "a@b"),
            ("email", "a b@c.co"),
            ("email", "a@@b.co"),
            ("content", None),
        ):
            with self.subTest(field=field, value=value):
                payload = dict(valid, **{field: value})
                if value is None:
                    del payload[field]
                response = self.client.post(endpoint, data=payload)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_data(as_text=True), f"Invalid {field}")

        self.assertEqual(self.client.get(endpoint).get_json(), {"timeline_posts": []})
        response = self.client.post(endpoint, data=valid)
        self.assertEqual(response.status_code, 200)
        created = response.get_json()
        self.assertEqual({field: created[field] for field in valid}, valid)
        self.assertEqual(self.client.get(endpoint).get_json(), {"timeline_posts": [created]})

    def test_hobbies_page(self):
        response = self.client.get("/hobbies")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("<title>Hope&#39;s Hobbies</title>", html)
        self.assertIn('alt="Long-Distance Running"', html)
        self.assertIn('alt="Swimming"', html)
        self.assertIn("swimming competitively since I was seven years old", html)
        self.assertIn('href="/timeline"', html)

    def test_delete_removes_only_the_requested_post(self):
        endpoint = "/api/timeline_post"
        posts = []
        for name in ("First", "Second"):
            response = self.client.post(
                endpoint, data={"name": name, "email": "test@example.com", "content": name}
            )
            self.assertEqual(response.status_code, 200)
            posts.append(response.get_json())
        post_id = posts[0]["id"]

        response = self.client.delete(endpoint, data={"id": str(post_id)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(),
                         {"message": f"Successfully deleted post with id {post_id}"})
        self.assertEqual(self.client.get(endpoint).get_json(), {"timeline_posts": [posts[1]]})

        response = self.client.delete(endpoint, data={"id": str(post_id)})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json(), {"error": "Post not found"})

    def test_delete_requires_an_id(self):
        for data in ({}, {"id": ""}):
            with self.subTest(data=data):
                response = self.client.delete("/api/timeline_post", data=data)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json(), {"error": "Missing 'id' parameter"})

    def test_delete_unknown_id(self):
        response = self.client.delete("/api/timeline_post", data={"id": "0"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json(), {"error": "Post not found"})

    def test_request_reconnects_and_creates_tables(self):
        self.database.close()
        response = self.client.get("/api/timeline_post")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"timeline_posts": []})
        self.assertFalse(self.database.is_closed())
        self.assertTrue(portfolio.TimelinePost.table_exists())

    def test_request_closes_database_after_success(self):
        with patch.dict(os.environ, {"TESTING": "false"}):
            response = self.client.get("/api/timeline_post")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.database.is_closed())

    def test_request_closes_database_after_view_exception(self):
        error = RuntimeError("Unexpected view failure")
        with patch.dict(os.environ, {"TESTING": "false"}), \
             patch.dict(portfolio.app.config, {"PROPAGATE_EXCEPTIONS": True}), \
             patch.dict(portfolio.app.view_functions, {"index": Mock(side_effect=error)}):
            with self.assertRaisesRegex(RuntimeError, "Unexpected view failure"):
                self.client.get("/")
        self.assertTrue(self.database.is_closed())

    def test_teardown_leaves_closed_database_alone(self):
        self.database.close()
        with patch.dict(os.environ, {"TESTING": "false"}), \
             patch.object(self.database, "close", wraps=self.database.close) as close:
            with portfolio.app.test_request_context("/"):
                pass
        close.assert_not_called()
