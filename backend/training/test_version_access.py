"""History authorization and read-only API contracts, using synthetic definitions."""
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from .models import User


@override_settings(DEBUG=True)
class VersionAccessTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("version-owner", role="instructor")
        self.other = User.objects.create_user("version-other", role="instructor")
        self.learner = User.objects.create_user("version-learner", role="learner")
        self.admin = User.objects.create_user("version-admin", role="admin")
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        course = self.client.post("/api/courses/", {"title": "Synthetic training"}, format="json")
        self.assertEqual(course.status_code, 201, course.data)
        self.course = course.data
        exam = self.client.post("/api/exams/", {
            "title": "Synthetic exam", "courses": [self.course["id"]],
            "questions": [{"type": "single", "description": "Private question content",
                           "options": ["Private correct option", "Other"], "solution": [0], "points": 1}],
        }, format="json")
        self.assertEqual(exam.status_code, 201, exam.data)
        self.exam = exam.data

    def histories(self):
        return [(f"/api/courses/{self.course['id']}/versions/", self.course, "TRN"),
                (f"/api/exams/{self.exam['id']}/versions/", self.exam, "EXAM")]

    def test_history_is_manager_scoped_metadata_without_writes_or_authored_content(self):
        for user in (self.owner, self.admin):
            self.client.force_authenticate(user)
            for url, entity, prefix in self.histories():
                with CaptureQueriesContext(connection) as queries:
                    response = self.client.get(url)
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response["Cache-Control"], "no-store")
                self.assertEqual(response.data["record_id"], f"{prefix}-{entity['id']:06d}")
                versions = response.data["versions"]
                self.assertTrue(versions)
                self.assertEqual(response.data["current_version"], versions[0]["number"])
                for version in versions:
                    self.assertEqual(set(version), {"number", "created_at", "actor", "baseline", "content_hash"})
                self.assertNotIn("Private correct option", str(response.data))
                self.assertNotIn("Private question content", str(response.data))
                self.assertFalse(any(q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
                                     for q in queries.captured_queries))

    def test_other_organizers_learners_and_anonymous_cannot_read_history(self):
        for user, expected in ((self.other, 404), (self.learner, 403)):
            self.client.force_authenticate(user)
            for url, _, _ in self.histories():
                self.assertEqual(self.client.get(url).status_code, expected)
        self.client.force_authenticate(None)
        for url, _, _ in self.histories():
            self.assertIn(self.client.get(url).status_code, (401, 403))

    def test_identifiers_and_version_numbers_cannot_be_written_by_clients(self):
        for kind, entity, prefix in (("courses", self.course, "TRN"), ("exams", self.exam, "EXAM")):
            response = self.client.patch(f"/api/{kind}/{entity['id']}/", {
                "record_id": "FORGED", "current_version": 9999,
            }, format="json")
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["record_id"], f"{prefix}-{entity['id']:06d}")
            self.assertNotEqual(response.data["current_version"], 9999)
            url = f"/api/{kind}/{entity['id']}/versions/"
            self.assertEqual(self.client.post(url, {}, format="json").status_code, 405)
