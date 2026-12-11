"""Zero-duration exams retain admission, grading and real deadline rules."""

import io
import json
import re
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from unittest import skipUnless
from unittest.mock import patch

from django.contrib import admin
from django.core.management import call_command
from django.db import connection, connections, transaction
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from ._test_helpers import APIClient

from .models import (
    Attempt,
    AttemptBudget,
    AttemptReopening,
    AttemptTimeExtension,
    AuditEvent,
    Exam,
    ExamPreview,
    Invitation,
    User,
)
from .services import finalize_if_expired, hash_token, identity_for_user
from ._test_helpers import start_attempt
from .tests import make_exam
from .timing import NO_TIME_LIMIT


class DeadlineCheckingClient(APIClient):
    def request(self, **kwargs):
        response = super().request(**kwargs)
        # The sentinel as a date (9998-12-31 in a zone west of UTC); other runs of 9s are ids or fractions.
        if re.search(rb"999[89]-\d\d-\d\d", response.content):
            raise AssertionError("The storage sentinel reached a response body.")
        return response


@override_settings(DEBUG=True)
class UntimedExamTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("untimed-owner", role="instructor")
        self.learner = User.objects.create_user("untimed-learner", "untimed@example.com")
        self.identity = identity_for_user(self.learner)
        self.exam = make_exam(self.owner)
        self.exam.duration_minutes = 0
        self.exam.save()
        self.manager = DeadlineCheckingClient()
        self.manager.force_authenticate(self.owner)
        self.participant = DeadlineCheckingClient()
        self.participant.force_authenticate(self.learner)
        self.exam_url = f"/api/exams/{self.exam.pk}/"

    def start(self, client=None):
        response = (client or self.participant).post(self.exam_url + "start/", {})
        self.assertEqual(response.status_code, 200, response.content)
        return Attempt.objects.get(pk=response.data["id"]), response

    def detail_url(self, attempt):
        return f"/api/attempts/{attempt.pk}/"

    def set_closing_time(self, value):
        response = self.manager.patch(
            self.exam_url,
            {"ends_at": value.isoformat() if value else None},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response

    def assert_deadline_payloads(self, attempt, deadline):
        detail = self.detail_url(attempt)
        self.assertEqual(self.participant.get(detail).data["deadline"], deadline)
        self.assertEqual(
            self.participant.post(detail + "heartbeat/", {}).data["deadline"], deadline
        )
        rows = self.manager.get(self.exam_url + "monitor/").data["results"]
        row = next(row for row in rows if row["id"] == str(attempt.pk))
        self.assertEqual(row["deadline"], deadline)

    def assert_no_attempt_updates(self, queries):
        writes = [
            query["sql"] for query in queries
            if query["sql"].upper().startswith('UPDATE "TRAINING_ATTEMPT" ')
        ]
        self.assertEqual(writes, [])

    def submit(self, attempt, *, correct=False, client=None):
        attempt.refresh_from_db()
        response = (client or self.participant).post(
            self.detail_url(attempt),
            {
                "answers": {str(attempt.snapshot[0]["id"]): int(correct)},
                "answer_revision": attempt.answer_revision,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "graded")
        self.assertEqual(attempt.score, 100 if correct else 0)
        self.assertIs(attempt.passed, correct)
        return response

    def test_api_create_accepts_zero_and_refuses_negative(self):
        payload = {"title": "No clock", "duration_minutes": 0}
        response = self.manager.post("/api/exams/", payload, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        url = f"/api/exams/{response.data['id']}/"
        self.assertEqual(self.manager.get(url).data["duration_minutes"], 0)
        self.assertEqual(Exam.objects.get(pk=response.data["id"]).duration_minutes, 0)
        response = self.manager.post(
            "/api/exams/", {**payload, "duration_minutes": -1}, format="json"
        )
        self.assertEqual(response.status_code, 400)

    def test_api_update_accepts_zero_and_refuses_negative(self):
        self.exam.duration_minutes = 30
        self.exam.save()
        response = self.manager.patch(
            self.exam_url, {"duration_minutes": 0}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.manager.get(self.exam_url).data["duration_minutes"], 0)
        response = self.manager.patch(
            self.exam_url, {"duration_minutes": -1}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.duration_minutes, 0)

    def test_start_stores_sentinel_and_hides_it_on_all_timing_responses(self):
        attempt, response = self.start()
        self.assertEqual(attempt.deadline, NO_TIME_LIMIT)
        self.assertIsNone(response.data["deadline"])
        detail = self.detail_url(attempt)
        self.assertIsNone(self.participant.get(detail).data["deadline"])
        self.assertIsNone(self.participant.post(detail + "heartbeat/", {}).data["deadline"])
        row = self.manager.get(self.exam_url + "monitor/").data["results"][0]
        self.assertIsNone(row["deadline"])
        self.assertIsNone(self.manager.get(detail + "inspection/").data["deadline"])
        # A sentinel follows a later closing time, even if minutes also change.
        self.exam.duration_minutes = 1
        self.exam.ends_at = timezone.now() + timedelta(minutes=1)
        self.exam.save()
        resumed, response = self.start()
        self.assertEqual(resumed.pk, attempt.pk)
        self.assertEqual(resumed.deadline, self.exam.ends_at)
        self.assertEqual(response.data["deadline"], self.exam.ends_at)

    def test_closing_time_is_a_real_deadline_and_expires(self):
        now = timezone.now()
        self.exam.ends_at = now + timedelta(minutes=12)
        self.exam.save()
        attempt, response = self.start()
        self.assertEqual(attempt.deadline, self.exam.ends_at)
        self.assertEqual(response.data["deadline"], self.exam.ends_at)
        with patch("django.utils.timezone.now", return_value=self.exam.ends_at):
            self.assertEqual(
                self.participant.get(self.detail_url(attempt)).data["code"], "run_expired"
            )

    def test_closing_time_set_later_updates_payloads_and_expires_saved_answers(self):
        attempt, _ = self.start()
        answers = {str(attempt.snapshot[0]["id"]): 1}
        saved = self.participant.patch(
            self.detail_url(attempt), {"answers": answers}, format="json"
        )
        self.assertEqual(saved.status_code, 200, saved.content)
        closing = timezone.now() + timedelta(minutes=12)
        self.set_closing_time(closing)
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, closing)
        self.assert_deadline_payloads(attempt, closing)
        listing = self.participant.get("/api/exams/").data
        row = next(row for row in listing if row["id"] == self.exam.pk)
        self.assertIsNone(row["active_attempt_id"])
        self.assertEqual(timezone.datetime.fromisoformat(row["ends_at"]), closing)
        before = Attempt.objects.values().get(pk=attempt.pk)
        with CaptureQueriesContext(connection) as queries:
            self.set_closing_time(closing)
        self.assert_no_attempt_updates(queries)
        self.assertEqual(Attempt.objects.values().get(pk=attempt.pk), before)
        with patch("django.utils.timezone.now", return_value=closing):
            output = io.StringIO()
            call_command("expire_attempts", stdout=output)
            attempt.refresh_from_db()
            self.assertEqual(attempt.status, "in_progress")
            self.participant.post(self.detail_url(attempt) + "heartbeat/", {})
        self.assertIn("Finalized 0 expired attempts.", output.getvalue())
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "in_progress")
        self.assertEqual(attempt.answers, answers)
        self.assertIsNone(attempt.score)
        self.assertIsNone(attempt.passed)
        self.assertIsNone(attempt.submitted_at)
        listing = self.participant.get("/api/exams/").data
        row = next(row for row in listing if row["id"] == self.exam.pk)
        self.assertIsNone(row["active_attempt_id"])

    def test_past_closing_time_expires_open_attempt_and_refuses_new_start(self):
        attempt, _ = self.start()
        closing = timezone.now() - timedelta(minutes=1)
        self.set_closing_time(closing)
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, closing)
        self.assertEqual(attempt.status, "in_progress")
        call_command("expire_attempts", stdout=io.StringIO())
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "in_progress")
        self.assertEqual(AttemptBudget.objects.get().used, 0)
        response = self.participant.post(self.exam_url + "start/", {})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["detail"], "This exam is not open yet or has already closed.")

    def test_closing_time_moves_later_then_earlier_than_original(self):
        original = timezone.now() + timedelta(hours=1)
        self.set_closing_time(original)
        attempt, _ = self.start()
        self.assertEqual(attempt.deadline, original)
        for closing in (original + timedelta(hours=1), original - timedelta(minutes=30)):
            with self.subTest(closing=closing):
                self.set_closing_time(closing)
                attempt.refresh_from_db()
                self.assertEqual(attempt.deadline, closing)
                self.assert_deadline_payloads(attempt, closing)

    def test_removing_closing_time_restores_no_time_limit(self):
        self.set_closing_time(timezone.now() + timedelta(hours=1))
        attempt, _ = self.start()
        self.set_closing_time(None)
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, NO_TIME_LIMIT)
        self.assert_deadline_payloads(attempt, None)

    def test_timed_attempts_including_capped_deadline_ignore_closing_time_edits(self):
        self.exam.duration_minutes = 30
        self.exam.save()
        first, _ = self.start()
        first_deadline = first.deadline
        original_closing = timezone.now() + timedelta(minutes=10)
        self.set_closing_time(original_closing)
        other = User.objects.create_user("timed-capped")
        other_client = DeadlineCheckingClient()
        other_client.force_authenticate(other)
        capped, _ = self.start(other_client)
        self.assertEqual(capped.deadline, original_closing)
        for closing in (original_closing + timedelta(minutes=5), None):
            with self.subTest(closing=closing):
                first.refresh_from_db()
                self.assertEqual(first.deadline, first_deadline)
                self.set_closing_time(closing)
                first.refresh_from_db()
                capped.refresh_from_db()
                self.assertEqual(first.deadline, first_deadline)
                self.assertEqual(capped.deadline, original_closing)

    def test_expired_submitted_and_other_exam_attempts_are_untouched(self):
        submitted, _ = self.start()
        self.submit(submitted)
        expired, _ = self.start()
        expired_deadline = timezone.now() - timedelta(minutes=1)
        Attempt.objects.filter(pk=expired.pk).update(deadline=expired_deadline)
        other_exam = make_exam(self.owner)
        other_exam.duration_minutes = 0
        other_exam.save()
        response = self.participant.post(f"/api/exams/{other_exam.pk}/start/", {})
        self.assertEqual(response.status_code, 200)
        other = Attempt.objects.get(pk=response.data["id"])
        before = {
            row.pk: Attempt.objects.values().get(pk=row.pk)
            for row in (submitted, expired, other)
        }
        for closing in (timezone.now() + timedelta(hours=1), None):
            self.set_closing_time(closing)
            for row in (submitted, expired, other):
                with self.subTest(attempt=row.pk, closing=closing):
                    self.assertEqual(Attempt.objects.values().get(pk=row.pk), before[row.pk])
        # An expired deadline equal to the old closing time must not be revived.
        self.set_closing_time(timezone.now() + timedelta(minutes=10))
        running_user = User.objects.create_user("expired-closing")
        client = DeadlineCheckingClient()
        client.force_authenticate(running_user)
        capped, _ = self.start(client)
        expired_closing = capped.deadline
        with patch("django.utils.timezone.now", return_value=expired_closing):
            self.set_closing_time(expired_closing + timedelta(hours=1))
        capped.refresh_from_db()
        self.assertEqual(capped.status, "in_progress")
        self.assertEqual(capped.deadline, expired_closing)

    def test_duration_only_edit_is_frozen_but_sentinel_still_gets_closing_time(self):
        attempt, _ = self.start()
        response = self.manager.patch(
            self.exam_url, {"duration_minutes": 30}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, NO_TIME_LIMIT)
        closing = timezone.now() + timedelta(hours=1)
        self.set_closing_time(closing)
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, closing)
        response = self.manager.patch(
            self.exam_url, {"duration_minutes": 0}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, closing)

    def test_update_fields_and_unchanged_closing_time_do_not_write_attempts(self):
        attempt, _ = self.start()
        self.exam.ends_at = timezone.now() + timedelta(hours=1)
        self.exam.title = "Renamed"
        with CaptureQueriesContext(connection) as queries:
            self.exam.save(update_fields=["title"])
        self.assert_no_attempt_updates(queries)
        self.exam.refresh_from_db()
        self.assertIsNone(self.exam.ends_at)
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, NO_TIME_LIMIT)
        with CaptureQueriesContext(connection) as queries:
            self.exam.save()
        self.assert_no_attempt_updates(queries)
        closing = timezone.now() + timedelta(hours=1)
        self.set_closing_time(closing)
        self.exam.refresh_from_db()
        with CaptureQueriesContext(connection) as queries:
            self.exam.save(update_fields=["ends_at"])
        self.assert_no_attempt_updates(queries)
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, closing)

    def test_model_save_applies_rule_using_only_persisted_duration(self):
        attempt, _ = self.start()
        self.exam.ends_at = timezone.now() + timedelta(hours=1)
        self.exam.save()
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, self.exam.ends_at)
        # The in-memory minutes are excluded from this write; stored minutes stay 0.
        self.exam.duration_minutes = 30
        self.exam.ends_at = None
        self.exam.save(update_fields=["ends_at"])
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, NO_TIME_LIMIT)
        self.assertEqual(Exam.objects.get(pk=self.exam.pk).duration_minutes, 0)

    def test_exam_update_audit_has_count_and_times_only_when_attempts_move(self):
        first, _ = self.start()
        other = User.objects.create_user("audit-untimed")
        client = DeadlineCheckingClient()
        client.force_authenticate(other)
        self.start(client)
        closing = timezone.now() + timedelta(hours=1)
        later = closing + timedelta(hours=1)
        for old, new in ((None, closing), (closing, later), (later, None)):
            count = AuditEvent.objects.filter(action="exam.updated").count()
            self.set_closing_time(new)
            self.assertEqual(AuditEvent.objects.filter(action="exam.updated").count(), count + 1)
            event = AuditEvent.objects.filter(action="exam.updated").latest("pk")
            self.assertEqual(event.target, str(self.exam.pk))
            self.assertEqual(event.actor, self.owner)
            # API validation can localize the saved time; ISO offsets may differ.
            detail = dict(event.detail)
            for key in ("old_ends_at", "new_ends_at"):
                if detail[key] is not None:
                    detail[key] = timezone.datetime.fromisoformat(detail[key])
            self.assertEqual(detail, {
                "attempts_moved": 2,
                "old_ends_at": old,
                "new_ends_at": new,
            })
        self.set_closing_time(None)
        self.assertEqual(AuditEvent.objects.filter(action="exam.updated").latest("pk").detail, {})
        self.manager.patch(self.exam_url, {"title": "Renamed"}, format="json")
        self.assertEqual(AuditEvent.objects.filter(action="exam.updated").latest("pk").detail, {})
        self.submit(first)
        self.set_closing_time(closing)
        self.submit(Attempt.objects.exclude(pk=first.pk).get(), client=client)
        self.set_closing_time(closing + timedelta(hours=1))
        self.assertEqual(AuditEvent.objects.filter(action="exam.updated").latest("pk").detail, {})

    def test_thirty_days_later_expiry_and_read_paths_keep_it_open_then_submit_grades(self):
        attempt, _ = self.start()
        later = attempt.started_at + timedelta(days=30)
        with patch("django.utils.timezone.now", return_value=later):
            call_command("expire_attempts", stdout=io.StringIO())
            attempt.refresh_from_db()
            finalize_if_expired(attempt)
            detail = self.detail_url(attempt)
            self.assertEqual(self.participant.get(detail).data["status"], "in_progress")
            self.assertEqual(
                self.participant.post(detail + "heartbeat/", {}).data["status"],
                "in_progress",
            )
            monitor = self.manager.get(self.exam_url + "monitor/").data
            self.assertEqual(monitor["summary"]["in_progress"], 1)
            self.assertIsNone(monitor["results"][0]["deadline"])
            self.assertEqual(
                self.manager.get("/api/results/", {"page": 1}).data["summary"]["in_progress"],
                1,
            )
            self.assertEqual(self.manager.get("/api/results/export/").status_code, 200)
            self.assertEqual(
                self.manager.get(detail + "inspection/").data["status"], "in_progress"
            )
            self.assertIsNone(self.participant.get(self.exam_url).data["active_attempt_id"])
            self.assertEqual(self.participant.get("/api/exams/").status_code, 200)
            attempt.refresh_from_db()
            self.assertEqual(attempt.status, "in_progress")
            self.assertEqual(attempt.deadline, NO_TIME_LIMIT)
            self.assertEqual(self.start()[0].pk, attempt.pk)
            saved = self.participant.patch(
                detail, {"answers": {str(attempt.snapshot[0]["id"]): 1}}, format="json"
            )
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.data["status"], "in_progress")
            attempt.refresh_from_db()
            self.assertEqual(attempt.answers, {str(attempt.snapshot[0]["id"]): 1})
            self.assertEqual(AuditEvent.objects.filter(action="attempt.submitted").count(), 0)
            self.submit(attempt, correct=True)

    def test_resume_retake_has_passed_and_max_attempts_are_unchanged(self):
        first, _ = self.start()
        self.assertEqual(self.start()[0].pk, first.pk)
        self.assertEqual(AttemptBudget.objects.get().used, 0)
        self.submit(first, correct=True)
        review = self.manager.get(f"/api/results/{first.pk}/review/")
        self.assertEqual(review.status_code, 200)
        self.assertIsNone(review.data["deadline"])
        before = self.participant.get(self.exam_url).data
        self.assertTrue(before["has_passed"])
        self.assertEqual(before["attempts_remaining"], 1)
        second, _ = self.start()
        self.assertNotEqual(second.pk, first.pk)
        self.assertEqual(second.number, 2)
        during = self.participant.get(self.exam_url).data
        self.assertTrue(during["has_passed"])
        self.assertIsNone(during["active_attempt_id"])
        self.submit(second)
        response = self.participant.post(self.exam_url + "start/", {})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.data["detail"], "No attempts remain for this exam."
        )
        after = self.participant.get(self.exam_url).data
        self.assertTrue(after["has_passed"])
        self.assertEqual(after["attempts_remaining"], 0)
        self.assertEqual(Attempt.objects.count(), 2)

    def test_retry_spacing_is_measured_from_previous_start(self):
        self.exam.retry_interval_minutes = 60
        self.exam.save()
        first, _ = self.start()
        with patch("django.utils.timezone.now", return_value=first.started_at + timedelta(minutes=50)):
            self.submit(first)
        eligible = first.started_at + timedelta(minutes=60)
        with patch("django.utils.timezone.now", return_value=eligible - timedelta(microseconds=1)):
            response = self.participant.post(self.exam_url + "start/", {})
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.data["code"], "retry_wait")
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        with patch("django.utils.timezone.now", return_value=eligible):
            second, _ = self.start()
        self.assertEqual(second.number, 2)
        self.assertEqual(second.started_at, eligible)

    def test_failed_round_renews_but_a_pass_prevents_another_round(self):
        self.exam.max_attempts = 1
        self.exam.attempt_reset_minutes = 20
        self.exam.save()
        first, _ = self.start()
        self.submit(first)
        eligible = first.graded_at + timedelta(minutes=20)
        with patch("django.utils.timezone.now", return_value=eligible - timedelta(microseconds=1)):
            response = self.participant.post(self.exam_url + "start/", {})
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.data["code"], "round_wait")
        with patch("django.utils.timezone.now", return_value=eligible):
            second, _ = self.start()
            self.submit(second, correct=True)
        budget = AttemptBudget.objects.get()
        self.assertEqual((budget.used, budget.round_number, budget.round_start_used), (2, 2, 1))
        with patch("django.utils.timezone.now", return_value=eligible + timedelta(days=1)):
            response = self.participant.post(self.exam_url + "start/", {})
            self.assertEqual(response.status_code, 403)
            self.assertEqual(
                response.data["detail"], "No attempts remain for this exam."
            )

    def test_invitation_limit_and_guest_resume_are_unchanged(self):
        invitation = Invitation.objects.create(
            exam=self.exam,
            identity=self.identity,
            created_by=self.owner,
            token_hash=hash_token("untimed-test-invitation"),
            max_attempts=1,
            expires_at=timezone.now() + timedelta(days=2),
        )
        guest = DeadlineCheckingClient()
        self.assertEqual(
            guest.post("/api/guest/exchange/", {"token": "untimed-test-invitation"}).status_code,
            200,
        )
        response = guest.post("/api/guest/exam/", {})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["deadline"])
        attempt = Attempt.objects.get(pk=response.data["id"])
        self.assertEqual(attempt.deadline, NO_TIME_LIMIT)
        self.assertEqual(guest.post("/api/guest/exam/", {}).data["id"], str(attempt.pk))
        self.assertEqual(self.start()[0].pk, attempt.pk)
        self.assertIsNone(guest.get("/api/guest/exam/").data["active_attempt_id"])
        invitation.refresh_from_db()
        self.assertEqual(invitation.used, 0)
        guest.post("/api/guest/exam/", {})
        self.submit(attempt, client=guest)
        response = guest.post("/api/guest/exam/", {})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["detail"], "This invitation has no remaining attempts.")
        self.assertEqual(AttemptBudget.objects.get().used, 1)

    def test_extension_of_untimed_attempt_is_rejected_without_any_writes(self):
        attempt, _ = self.start()
        before = Attempt.objects.values().get(pk=attempt.pk)
        audit_count = AuditEvent.objects.count()
        response = self.manager.post(
            self.detail_url(attempt) + "extensions/",
            {"request_id": str(uuid.uuid4()), "minutes": 10, "reason": "Interruption"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["detail"], "This attempt has no time limit.")
        self.assertEqual(AttemptTimeExtension.objects.count(), 0)
        self.assertEqual(AuditEvent.objects.count(), audit_count)
        self.assertEqual(Attempt.objects.values().get(pk=attempt.pk), before)

    def test_real_deadline_on_zero_duration_exam_can_still_be_extended(self):
        attempt, _ = self.start()
        self.assertEqual(attempt.deadline, NO_TIME_LIMIT)
        closing = timezone.now() + timedelta(minutes=10)
        self.set_closing_time(closing)
        response = self.manager.post(
            self.detail_url(attempt) + "extensions/",
            {"request_id": str(uuid.uuid4()), "minutes": 5, "reason": "Interruption"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, closing + timedelta(minutes=5))
        extended = attempt.deadline
        for closing in (closing + timedelta(minutes=20), None):
            self.set_closing_time(closing)
            attempt.refresh_from_db()
            self.assertEqual(attempt.deadline, extended)

    def test_reopening_replaces_sentinel_and_preserves_null_previous_evidence(self):
        attempt, _ = self.start()
        self.submit(attempt, correct=True)
        detail = self.detail_url(attempt)
        now = timezone.now()
        with patch("django.utils.timezone.now", return_value=now):
            response = self.manager.post(
                detail + "reopenings/",
                {
                    "request_id": str(uuid.uuid4()),
                    "minutes": 15,
                    "reason": "Restore submission",
                    "answer_revision": attempt.answer_revision,
                    "submitted_at": attempt.submitted_at.isoformat(),
                },
                format="json",
            )
        self.assertEqual(response.status_code, 201, response.content)
        record = AttemptReopening.objects.get()
        self.assertIsNone(record.previous_submission["deadline"])
        previous = self.manager.get(detail + f"reopenings/{record.pk}/")
        self.assertEqual(previous.status_code, 200)
        self.assertIsNone(previous.data["deadline"])
        self.assertEqual(self.manager.get(detail + "reopenings/").status_code, 200)
        attempt.refresh_from_db()
        deadline = now + timedelta(minutes=15)
        self.assertEqual(attempt.deadline, deadline)
        self.assertEqual(self.participant.get(detail).data["deadline"], deadline)
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        for closing in (now + timedelta(hours=1), now + timedelta(hours=2), None):
            self.set_closing_time(closing)
            attempt.refresh_from_db()
            self.assertEqual(attempt.deadline, deadline)
        with patch("django.utils.timezone.now", return_value=deadline):
            self.assertEqual(self.participant.get(detail).data["status"], "graded")
        attempt.refresh_from_db()
        self.assertEqual(attempt.score, 100)
        for event in AuditEvent.objects.all():
            self.assertNotIn("9999", json.dumps(event.detail))

    def test_learner_preview_uses_sentinel_and_unrestricted_preview_stays_null(self):
        now = timezone.now()
        with patch("django.utils.timezone.now", return_value=now):
            for mode, stored in (("learner", NO_TIME_LIMIT), ("unrestricted", None)):
                with self.subTest(mode=mode):
                    response = self.manager.post(self.exam_url + "previews/", {"mode": mode})
                    self.assertEqual(response.status_code, 201, response.content)
                    preview = ExamPreview.objects.get(pk=response.data["id"])
                    self.assertEqual(preview.deadline, stored)
                    self.assertIsNone(response.data["deadline"])
                    self.assertEqual(preview.expires_at, now + timedelta(days=7))
                    self.assertEqual(preview.status, "in_progress")
                    preview_url = f"/api/previews/{preview.pk}/"
                    with patch("django.utils.timezone.now", return_value=now + timedelta(days=1)):
                        call_command("expire_attempts", stdout=io.StringIO())
                        read = self.manager.get(preview_url)
                        self.assertEqual(read.status_code, 200)
                        self.assertIsNone(read.data["deadline"])
                        self.assertEqual(read.data["status"], "in_progress")
            self.exam.ends_at = now + timedelta(minutes=10)
            self.exam.save()
            response = self.manager.post(self.exam_url + "previews/", {"mode": "learner"})
            self.assertEqual(response.status_code, 201)
            preview = ExamPreview.objects.get(pk=response.data["id"])
            self.assertEqual(preview.deadline, self.exam.ends_at)
            self.assertEqual(response.data["deadline"], self.exam.ends_at)

    def test_thirty_minute_exam_still_expires_and_timed_extension_still_works(self):
        self.exam.duration_minutes = 30
        self.exam.save()
        now = timezone.now()
        with patch("django.utils.timezone.now", return_value=now):
            attempt, response = self.start()
        self.assertEqual(attempt.deadline, now + timedelta(minutes=30))
        self.assertEqual(response.data["deadline"], attempt.deadline)
        with patch("django.utils.timezone.now", return_value=attempt.deadline):
            call_command("expire_attempts", stdout=io.StringIO())
            attempt.refresh_from_db()
            self.assertEqual(attempt.status, "in_progress")
            self.participant.post(self.detail_url(attempt) + "heartbeat/", {})
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "in_progress")
        self.assertIsNone(attempt.submitted_at)
        second, _ = self.start()
        original = second.deadline
        response = self.manager.post(
            self.detail_url(second) + "extensions/",
            {"request_id": str(uuid.uuid4()), "minutes": 10, "reason": "Interruption"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        second.refresh_from_db()
        self.assertEqual(second.deadline, original + timedelta(minutes=10))

    def test_bundle_import_accepts_zero(self):
        bundle = {
            "format": "exam-bundle/1",
            "exam": {"title": "Imported untimed", "duration_minutes": 0},
            "questions": [
                {"description": "Choose", "type": "single", "options": ["No", "Yes"], "solution": [1]}
            ],
        }
        with tempfile.NamedTemporaryFile(mode="w+", suffix=".json") as source:
            json.dump(bundle, source)
            source.flush()
            call_command("import_exam_bundle", source.name, owner=self.owner.username, stdout=io.StringIO())
        imported = Exam.objects.get(title="Imported untimed")
        self.assertEqual(imported.duration_minutes, 0)
        self.assertFalse(imported.published)
        self.assertEqual(imported.questions.count(), 1)

    def test_native_admin_hides_sentinel_and_preserves_untimed_and_real_deadlines(self):
        attempt, _ = self.start()
        staff = User.objects.create_user(
            "untimed-admin", role="admin", is_staff=True, is_superuser=True
        )
        client = DeadlineCheckingClient()
        client.force_login(staff)
        url = f"/admin/data/training/attempt/{attempt.pk}/change/"
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context['adminform'].form.initial['deadline'])
        request = RequestFactory().get(url)
        request.user = staff
        form_class = admin.site._registry[Attempt].get_form(
            request, attempt, fields=('deadline', 'extra_time_minutes')
        )
        form = form_class(
            {'deadline_0': '', 'deadline_1': '', 'extra_time_minutes': 1}, instance=attempt
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, NO_TIME_LIMIT)
        self.assertEqual(attempt.extra_time_minutes, 1)
        deadline = timezone.now().replace(microsecond=0) + timedelta(minutes=30)
        local = timezone.localtime(deadline)
        form = form_class(
            {
                'deadline_0': local.strftime('%Y-%m-%d'),
                'deadline_1': local.strftime('%H:%M:%S'),
                'extra_time_minutes': 1,
            },
            instance=attempt,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, deadline)
        self.assertEqual(client.get(url).status_code, 200)


@skipUnless(connection.vendor == "postgresql", "Row-lock verification requires PostgreSQL.")
class ClosingTimeSerializationTests(TransactionTestCase):
    def check_serialization(self, *, start_first):
        user = User.objects.create_user("closing-race")
        identity = identity_for_user(user)
        exam = make_exam(user)
        exam.duration_minutes = 0
        exam.save()
        closing = timezone.now() + timedelta(hours=1)
        waiting = Event()

        def observe_exam_lock(execute, sql, params, many, context):
            # The exam mutex is taken without the key (FOR NO KEY UPDATE); see services._start_attempt.
            if 'FROM "training_exam"' in sql and 'FOR NO KEY UPDATE' in sql:
                waiting.set()
            return execute(sql, params, many, context)

        def competing_operation():
            try:
                with connection.execute_wrapper(observe_exam_lock):
                    if start_first:
                        changed = Exam.objects.get(pk=exam.pk)
                        changed.ends_at = closing
                        changed.save()
                    else:
                        start_attempt(exam.pk, identity)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                if start_first:
                    start_attempt(exam.pk, identity)
                else:
                    exam.ends_at = closing
                    exam.save()
                future = pool.submit(competing_operation)
                self.assertTrue(waiting.wait(timeout=5), "Competing path must lock the exam.")
                self.assertFalse(future.done())
            future.result(timeout=10)
        attempt = Attempt.objects.get(exam=exam)
        self.assertEqual(attempt.deadline, closing)
        self.assertEqual(attempt.status, "in_progress")

    def test_start_commits_before_closing_time_save(self):
        self.check_serialization(start_first=True)

    def test_closing_time_save_commits_before_start(self):
        self.check_serialization(start_first=False)
