from unittest.mock import patch

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from .models import Exam, User
from .services import in_exam_audience, visible_exam
from .tests import make_exam


@override_settings(DEBUG=True)
class AdmissionCostTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("catalog-learner")
        owner = User.objects.create_user("catalog-owner", role="instructor")
        self.exam = make_exam(owner)
        self.hidden = make_exam(owner)
        self.hidden.audience = "invitation"
        self.hidden.save()
        Exam.objects.bulk_create([
            Exam(title=f"Other {n}", published=True, owner=owner) for n in range(60)
        ])
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_detail_checks_only_requested_paper_without_widening_access(self):
        with patch("training.services.visible_exam", wraps=visible_exam) as visible:
            for exam, status in [(self.exam, 200), (self.hidden, 404)]:
                visible.reset_mock()
                response = self.client.get(f"/api/exams/{exam.pk}/budget/")
                self.assertEqual(response.status_code, status)
                self.assertEqual({call.args[0].pk for call in visible.call_args_list}, {exam.pk})
        self.assertEqual(self.client.get("/api/exams/not-an-id/").status_code, 404)

    def test_open_paper_checks_active_user_without_loading_group_membership(self):
        with CaptureQueriesContext(connection) as queries:
            self.assertTrue(in_exam_audience(self.exam, self.user))
        self.assertFalse(any("training_learningassignment" in row["sql"] for row in queries))
        self.user.is_active = False
        with self.assertNumQueries(0):
            self.assertFalse(in_exam_audience(self.exam, self.user))
