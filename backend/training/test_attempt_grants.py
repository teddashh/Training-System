from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIClient

from .models import AttemptBudget, Invitation, User
from .services import finalize, hash_token, identity_for_user, start_attempt
from .tests import make_exam
from .views import guest_info


@override_settings(DEBUG=True)
class AttemptGrantTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("grant-owner", role="instructor")
        self.learner = User.objects.create_user("grant-learner")
        self.identity = identity_for_user(self.learner)
        self.exam = make_exam(self.owner, limit=1)
        self.path = f"/api/exams/{self.exam.pk}/budget/"
        self.staff = APIClient()
        self.staff.force_authenticate(self.owner)
        self.client = APIClient()
        self.client.force_authenticate(self.learner)
        self.start = timezone.now() + timedelta(minutes=5)
        self.end = self.start + timedelta(minutes=15)
        self.data = {
            "key": self.learner.username,
            "operation": "grant",
            "starts_at": self.start.isoformat(),
            "ends_at": self.end.isoformat(),
        }

    def change(self, **values):
        return self.staff.post(self.path, self.data | values, format="json")

    def finish(self):
        attempt = start_attempt(self.exam.pk, self.identity)
        finalize(attempt)
        return attempt

    def test_scope_invalid_window_and_revoke(self):
        self.assertEqual(
            self.client.post(self.path, self.data, format="json").status_code, 403
        )
        self.assertEqual(self.change().status_code, 400)
        self.finish()
        for invalid in [
            {"starts_at": self.end.isoformat()},
            {"ends_at": "invalid"},
            {"ends_at": None},
            {"operation": "other", "limit": 100},
        ]:
            self.assertEqual(self.change(**invalid).status_code, 400)
        self.assertEqual(self.change().status_code, 200)
        self.assertEqual(self.change().status_code, 400)
        self.assertEqual(self.change(operation="revoke").status_code, 200)
        with (
            patch("django.utils.timezone.now", return_value=self.start),
            self.assertRaises(PermissionDenied),
        ):
            start_attempt(self.exam.pk, self.identity)
        self.assertIsNone(AttemptBudget.objects.get().limit_override)

    def test_exact_boundary_single_use_and_renewal(self):
        self.exam.attempt_reset_minutes = 60
        self.exam.save()
        self.finish()
        self.assertEqual(self.change().status_code, 200)
        pending = self.client.get(self.path).data
        self.assertEqual(pending["attempts_remaining"], 0)
        info = self.client.get(f"/api/exams/{self.exam.pk}/").data
        self.assertEqual(info["extra_expires_at"], self.end.isoformat())
        self.assertEqual(pending["next_attempt_at"], self.start.isoformat())
        with self.assertRaises(PermissionDenied):
            start_attempt(self.exam.pk, self.identity)
        with patch("django.utils.timezone.now", return_value=self.start):
            data = self.client.get(f"/api/exams/{self.exam.pk}/").data
            self.assertEqual(
                (data["attempts_remaining"], data["effective_attempt_limit"]), (1, 2)
            )
            self.assertIsNone(data["next_round_at"])
            second = start_attempt(self.exam.pk, self.identity)
            self.assertEqual(start_attempt(self.exam.pk, self.identity).pk, second.pk)
            finalize(second)
            with self.assertRaises(PermissionDenied):
                start_attempt(self.exam.pk, self.identity)
        with patch(
            "django.utils.timezone.now", return_value=self.start + timedelta(minutes=60)
        ):
            self.assertEqual(self.client.get(self.path).data["attempts_remaining"], 1)
            self.assertEqual(self.finish().number, 3)

    def test_expiry_and_independent_guest_limit(self):
        self.finish()
        self.assertEqual(self.change().status_code, 200)
        invitation = Invitation.objects.create(
            exam=self.exam,
            identity=self.identity,
            max_attempts=1,
            used=1,
            created_by=self.owner,
            token_hash=hash_token("sample"),
            expires_at=self.end + timedelta(days=1),
        )
        with patch("django.utils.timezone.now", return_value=self.start):
            self.assertEqual(guest_info(invitation)["remaining"], 0)
            with self.assertRaises(PermissionDenied):
                start_attempt(self.exam.pk, self.identity, invitation)
            invitation.used = 0
            invitation.save()
            self.assertEqual(guest_info(invitation)["remaining"], 1)
            history = self.staff.get("/api/invitations/", {"exam": self.exam.pk})
            self.assertEqual(history.data[0]["remaining_new_attempts"], 1)
        with patch("django.utils.timezone.now", return_value=self.end), self.assertRaises(PermissionDenied):
            start_attempt(self.exam.pk, self.identity)

    def test_internal_sitting_finishes_after_expiry_without_another_start(self):
        self.exam.style = "internal"
        self.exam.save()
        self.finish()
        self.assertEqual(self.change().status_code, 200)
        with patch("django.utils.timezone.now", return_value=self.start):
            active = start_attempt(self.exam.pk, self.identity)
        with patch("django.utils.timezone.now", return_value=self.end):
            finalize(active)
            self.assertEqual(AttemptBudget.objects.get().used, 2)
            with self.assertRaises(PermissionDenied):
                start_attempt(self.exam.pk, self.identity)
