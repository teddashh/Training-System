"""Submission budgets and per-sitting run admission (2026-11-20 contract)."""
import importlib
import io
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.apps import apps
from django.core.management import call_command
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIClient

from .models import (
    Attempt,
    AttemptBudget,
    AttemptReopening,
    AttemptTimeExtension,
    AuditEvent,
    GeneralInvitation,
    Invitation,
    User,
)
from .services import (
    finalize,
    hash_token,
    identity_for_user,
    public_start_attempt,
    start_attempt,
)
from .tests import make_exam


@override_settings(DEBUG=True)
class QuizRulesTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('rules-owner', role='instructor')
        self.user = User.objects.create_user('rules-person')
        self.identity = identity_for_user(self.user)
        self.exam = make_exam(self.owner, limit=3)
        self.exam.duration_minutes = 10
        self.exam.retry_interval_minutes = 60
        self.exam.save()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.manager = APIClient()
        self.manager.force_authenticate(self.owner)
        self.inv = Invitation.objects.create(
            exam=self.exam, identity=self.identity, created_by=self.owner,
            token_hash=hash_token('rules-link'), max_attempts=3,
            expires_at=timezone.now() + timedelta(days=1),
        )

    def start(self, guest=False):
        if guest:
            return self.client.post('/api/guest/exam/', {}, format='json')
        return self.client.post(f'/api/exams/{self.exam.pk}/start/', {}, format='json')

    def fixture(self, invitation=True):
        attempt = start_attempt(self.exam.pk, self.identity, self.inv if invitation else None)
        self.url = f'/api/attempts/{attempt.pk}/'
        self.header = {'HTTP_X_ATTEMPT_RUN': public_start_attempt(attempt)['run']}
        return attempt

    def assert_used(self, count):
        self.assertEqual(AttemptBudget.objects.get(exam=self.exam, identity=self.identity).used, count)
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.used, count)

    def guest(self):
        self.client.force_authenticate(None)
        session = self.client.session
        session['guest_invitation'] = str(self.inv.pk)
        session.save()

    def other_invitation(self, used=0):
        return Invitation.objects.create(
            exam=self.exam, identity=self.identity, created_by=self.owner,
            token_hash=hash_token('rules-link-b'), max_attempts=3, used=used,
            expires_at=timezone.now() + timedelta(days=1),
        )

    def test_restart_rebinds_to_current_link_and_charges_only_that_link_once(self):
        attempt = self.fixture()
        self.inv.revoked = True
        self.inv.save()
        current = self.other_invitation()
        restarted = start_attempt(self.exam.pk, self.identity, current)
        self.assertEqual((restarted.pk, restarted.number), (attempt.pk, attempt.number))
        attempt.refresh_from_db()
        self.assertEqual(attempt.invitation_id, current.pk)
        self.assert_used(0)
        for _ in range(2):
            response = self.client.post(self.url, {}, format='json', HTTP_X_ATTEMPT_RUN=restarted.run)
            self.assertEqual(response.status_code, 200)
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        self.inv.refresh_from_db()
        current.refresh_from_db()
        self.assertEqual((self.inv.used, current.used), (0, 1))

    def test_restart_through_revoked_link_changes_nothing(self):
        attempt = self.fixture()
        self.inv.revoked = True
        self.inv.save()
        before = Attempt.objects.values().get(pk=attempt.pk)
        audit_count = AuditEvent.objects.count()
        with self.assertRaisesMessage(PermissionDenied, 'This invitation has expired or is no longer active.'):
            start_attempt(self.exam.pk, self.identity, self.inv)
        self.assertEqual(Attempt.objects.values().get(pk=attempt.pk), before)
        self.assertEqual(AuditEvent.objects.count(), audit_count)
        self.assert_used(0)

    def test_restart_through_exhausted_link_preserves_original_binding(self):
        attempt = self.fixture()
        exhausted = self.other_invitation(used=3)
        before = Attempt.objects.values().get(pk=attempt.pk)
        audit_count = AuditEvent.objects.count()
        with self.assertRaisesMessage(PermissionDenied, 'This invitation has no remaining attempts.'):
            start_attempt(self.exam.pk, self.identity, exhausted)
        self.assertEqual(Attempt.objects.values().get(pk=attempt.pk), before)
        attempt.refresh_from_db()
        self.assertEqual(attempt.invitation_id, self.inv.pk)
        self.assertEqual(AuditEvent.objects.count(), audit_count)
        self.assert_used(0)
        exhausted.refresh_from_db()
        self.assertEqual(exhausted.used, exhausted.max_attempts)

    def test_account_restart_unbinds_link_and_charges_only_budget(self):
        attempt = self.fixture()
        response = self.start()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['id'], str(attempt.pk))
        attempt.refresh_from_db()
        self.assertIsNone(attempt.invitation_id)
        self.assert_used(0)
        for _ in range(2):
            submitted = self.client.post(self.url, {}, format='json', HTTP_X_ATTEMPT_RUN=response.data['run'])
            self.assertEqual(submitted.status_code, 200)
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.used, 0)

    def test_run_errors_use_translation(self):
        attempt = self.fixture()
        with patch('training.services.translate', return_value='translated run error') as translate:
            response = self.client.patch(self.url, {}, format='json')
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.data, {'code': 'run_ended', 'detail': 'translated run error'})
            translate.assert_called_once_with('This quiz was left or started again. Start it again to continue.')
        attempt.deadline = timezone.now() - timedelta(seconds=121)
        attempt.save()
        with patch('training.services.translate', return_value='translated timeout') as translate:
            response = self.client.post(self.url + 'heartbeat/', {}, **self.header)
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.data, {'code': 'run_expired', 'detail': 'translated timeout'})
            translate.assert_called_once_with('Time is up. Nothing was submitted and no attempt was used. Start again from the beginning.')

    def test_migration_forward_backward_restores_old_rule_counters_and_safe_number(self):
        finalized = self.fixture()
        finalize(finalized)
        self.exam.retry_interval_minutes = 0
        self.exam.save()
        opened = self.fixture()
        AttemptBudget.objects.filter(exam=self.exam, identity=self.identity).update(used=2)
        Invitation.objects.filter(pk=self.inv.pk).update(used=2)
        migration = importlib.import_module('training.migrations.0032_refund_unsubmitted_attempts')
        editor = SimpleNamespace(connection=connection)
        migration.refund_unsubmitted(apps, editor)
        self.assert_used(1)
        migration.charge_unsubmitted(apps, editor)
        self.assert_used(2)
        budget = AttemptBudget.objects.get()
        self.assertEqual(opened.number, 2)
        self.assertEqual(budget.used + 1, 3)
        self.assertFalse(Attempt.objects.filter(exam=self.exam, identity=self.identity, number=budget.used + 1).exists())

    def test_backward_migration_charges_new_rule_rows_without_number_collision(self):
        attempt = self.fixture()
        self.assert_used(0)
        migration = importlib.import_module('training.migrations.0032_refund_unsubmitted_attempts')
        migration.charge_unsubmitted(apps, SimpleNamespace(connection=connection))
        self.assert_used(1)
        budget = AttemptBudget.objects.get()
        self.assertEqual(attempt.number, 1)
        self.assertEqual(budget.used + 1, 2)
        self.assertFalse(Attempt.objects.filter(exam=self.exam, identity=self.identity, number=budget.used + 1).exists())

    def test_backward_migration_creates_missing_budget(self):
        attempt = self.fixture(invitation=False)
        AttemptBudget.objects.filter(exam=self.exam, identity=self.identity).delete()
        migration = importlib.import_module('training.migrations.0032_refund_unsubmitted_attempts')
        migration.charge_unsubmitted(apps, SimpleNamespace(connection=connection))
        budget = AttemptBudget.objects.get(exam=self.exam, identity=self.identity)
        self.assertEqual((budget.used, budget.round_start_used), (1, 0))
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.used, 0)
        self.assertEqual(attempt.number, 1)
        self.assertFalse(Attempt.objects.filter(exam=self.exam, identity=self.identity, number=budget.used + 1).exists())

    def test_migration_clamped_refund_then_backward_ends_one_above_round_start(self):
        self.fixture()
        AttemptBudget.objects.filter(exam=self.exam, identity=self.identity).update(used=3, round_start_used=3)
        migration = importlib.import_module('training.migrations.0032_refund_unsubmitted_attempts')
        editor = SimpleNamespace(connection=connection)
        migration.refund_unsubmitted(apps, editor)
        budget = AttemptBudget.objects.get()
        self.assertEqual((budget.used, budget.round_start_used), (3, 3))
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.used, 0)
        migration.charge_unsubmitted(apps, editor)
        budget.refresh_from_db()
        self.assertEqual((budget.used, budget.round_start_used), (4, 3))
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.used, 1)

    def test_backward_migration_leaves_submitted_and_reopened_rows_unchanged(self):
        finalized = self.fixture()
        finalize(finalized)
        self.exam.retry_interval_minutes = 0
        self.exam.save()
        reopened = self.fixture()
        finalize(reopened)
        Attempt.objects.filter(pk=reopened.pk).update(status='in_progress', reopen_count=1)
        before = list(Attempt.objects.order_by('number').values())
        migration = importlib.import_module('training.migrations.0032_refund_unsubmitted_attempts')
        migration.charge_unsubmitted(apps, SimpleNamespace(connection=connection))
        self.assert_used(2)
        self.assertEqual(list(Attempt.objects.order_by('number').values()), before)

    def test_start_and_submit_charge_once_even_with_a_stale_finalizer(self):
        attempt = self.fixture()
        self.assert_used(0)
        stale = Attempt.objects.get(pk=attempt.pk)
        response = self.client.post(self.url, {}, format='json', **self.header)
        self.assertEqual(response.status_code, 200)
        finalize(stale)
        self.assert_used(1)
        self.assertEqual(AuditEvent.objects.filter(action='attempt.submitted', target=str(attempt.pk)).count(), 1)

    def test_restart_same_row_redraws_clears_and_resets_clock_and_policies(self):
        attempt = self.fixture()
        old = attempt.run
        key = str(attempt.snapshot[0]['id'])
        attempt.answers = {key: 1}
        attempt.extra_time_minutes = 7
        attempt.last_saved_at = timezone.now()
        attempt.deadline = timezone.now() - timedelta(days=1)
        attempt.unlocked_question_count = 2
        attempt.save()
        self.exam.pass_score = 90
        self.exam.allow_skip = False
        self.exam.save()
        paper = [{**attempt.snapshot[0], 'description': 'Fresh paper'}]
        now = timezone.now()
        with patch('training.services.question_snapshot', return_value=paper) as draw:
            restarted = start_attempt(self.exam.pk, self.identity)
        draw.assert_called_once()
        self.assertEqual((restarted.pk, restarted.number), (attempt.pk, 1))
        self.assertEqual(restarted.answers, {})
        self.assertEqual(restarted.snapshot, paper)
        self.assertEqual(restarted.pass_score, 90)
        self.assertFalse(restarted.allow_skip)
        self.assertEqual(restarted.unlocked_question_count, 1)
        self.assertEqual(restarted.answer_revision, attempt.answer_revision + 1)
        self.assertIsNone(restarted.last_saved_at)
        self.assertGreaterEqual(restarted.started_at, now)
        self.assertEqual(restarted.last_seen_at, restarted.started_at)
        self.assertEqual(restarted.deadline, restarted.started_at + timedelta(minutes=17))
        self.assertNotEqual(restarted.run, old)
        self.assertRegex(restarted.run, r'^[0-9a-f]{32}$')
        event = AuditEvent.objects.get(action='attempt.restarted')
        self.assertEqual(event.detail, {'exam': self.exam.pk, 'number': 1, 'discarded_answers': 1})
        self.assert_used(0)
        self.assertEqual(Attempt.objects.count(), 1)

    def test_closed_restart_only_with_future_own_deadline_keeps_it(self):
        attempt = self.fixture()
        self.exam.ends_at = timezone.now() - timedelta(minutes=1)
        self.exam.save()
        attempt.deadline = timezone.now() - timedelta(seconds=1)
        attempt.save()
        with self.assertRaises(PermissionDenied):
            start_attempt(self.exam.pk, self.identity)
        attempt.deadline = timezone.now() + timedelta(minutes=20)
        attempt.extra_time_minutes = 30
        attempt.save()
        restarted = start_attempt(self.exam.pk, self.identity)
        self.assertEqual(restarted.deadline, attempt.deadline)
        self.assert_used(0)

    def test_restart_rechecks_published_audience_invitation_and_opening(self):
        attempt = self.fixture()
        self.exam.published = False
        self.exam.save()
        with self.assertRaises(PermissionDenied):
            start_attempt(self.exam.pk, self.identity)
        self.exam.published = True
        self.exam.audience = 'invitation'
        self.exam.save()
        with self.assertRaises(PermissionDenied):
            start_attempt(self.exam.pk, self.identity)
        self.inv.revoked = True
        self.inv.save()
        with self.assertRaises(PermissionDenied):
            start_attempt(self.exam.pk, self.identity, self.inv)
        self.inv.revoked = False
        self.inv.save()
        self.exam.starts_at = timezone.now() + timedelta(hours=1)
        self.exam.save()
        with self.assertRaises(PermissionDenied):
            start_attempt(self.exam.pk, self.identity, self.inv)
        attempt.refresh_from_db()
        self.assert_used(0)

    def test_missing_and_old_runs_reject_every_mutation_without_saving(self):
        attempt = self.fixture()
        old = attempt.run
        start_attempt(self.exam.pk, self.identity)
        before = Attempt.objects.values().get(pk=attempt.pk)
        for header in [{}, {'HTTP_X_ATTEMPT_RUN': old}]:
            for method, url in [('patch', self.url), ('post', self.url), ('post', self.url + 'heartbeat/')]:
                response = getattr(self.client, method)(url, {'answers': {}}, format='json', **header)
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.data['code'], 'run_ended')
                self.assertEqual(response.data['detail'], 'This exam session is no longer active. Restart the exam to continue.')
        self.assertEqual(Attempt.objects.values().get(pk=attempt.pk), before)
        self.assert_used(0)

    def test_get_without_current_run_is_minimal_and_does_not_finalize(self):
        attempt = self.fixture()
        attempt.deadline = timezone.now() - timedelta(seconds=10)
        attempt.save()
        before = Attempt.objects.values().get(pk=attempt.pk)
        for header in [{}, {'HTTP_X_ATTEMPT_RUN': '0' * 32}]:
            response = self.client.get(self.url, **header)
            self.assertEqual(response.data, {'id': str(attempt.pk), 'exam_id': self.exam.pk,
                                            'title': self.exam.title, 'status': 'in_progress', 'left': True})
        self.assertEqual(Attempt.objects.values().get(pk=attempt.pk), before)
        self.assert_used(0)

    def test_deadline_rejects_every_player_path_without_grading_or_charging(self):
        for guest in (False, True):
            for late in (0, 1, 119, 120, 121):
                for method, suffix in [('get', ''), ('patch', ''), ('post', ''), ('post', 'heartbeat/')]:
                    with self.subTest(guest=guest, late=late, method=method, suffix=suffix):
                        attempt = self.fixture()
                        if guest:
                            self.guest()
                        key = str(attempt.snapshot[0]['id'])
                        attempt.answers = {key: 1}
                        now = timezone.now()
                        attempt.deadline = now - timedelta(seconds=late)
                        attempt.save()
                        before = Attempt.objects.values().get(pk=attempt.pk)
                        with patch('training.services.timezone.now', return_value=now):
                            response = getattr(self.client, method)(self.url + suffix,
                                {'answers': {key: 0}}, format='json', **self.header)
                        self.assertEqual(response.status_code, 200 if method == 'get' else 409)
                        self.assertEqual(response.data['code'], 'run_expired')
                        if method == 'get':
                            self.assertTrue(response.data['left'])
                            self.assertNotIn('answers', response.data)
                        self.assertEqual(Attempt.objects.values().get(pk=attempt.pk), before)
                        self.assert_used(0)
                        self.assertFalse(AuditEvent.objects.filter(action='attempt.submitted').exists())
                        restarted = start_attempt(self.exam.pk, self.identity, self.inv)
                        self.assertEqual(restarted.pk, attempt.pk)
                        self.assertEqual(restarted.answers, {})
                        self.assertNotEqual(restarted.run, attempt.run)
                        self.assertGreater(restarted.deadline, now)

    def test_after_grace_nothing_grades_and_start_restarts_free(self):
        attempt = self.fixture()
        attempt.deadline = timezone.now() - timedelta(seconds=121)
        attempt.save()
        before = Attempt.objects.values().get(pk=attempt.pk)
        for method, suffix in [('patch', ''), ('post', ''), ('post', 'heartbeat/')]:
            response = getattr(self.client, method)(self.url + suffix, {}, **self.header)
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.data['code'], 'run_expired')
            self.assertEqual(response.data['detail'], 'The time limit has expired. The exam was not submitted and no attempt was recorded. Restart the exam to continue.')
        self.assertTrue(self.client.get(self.url, **self.header).data['left'])
        self.assertEqual(Attempt.objects.values().get(pk=attempt.pk), before)
        restarted = start_attempt(self.exam.pk, self.identity)
        self.assertEqual(restarted.pk, attempt.pk)
        self.assertGreater(restarted.deadline, timezone.now())
        self.assert_used(0)
        self.assertFalse(AuditEvent.objects.filter(action='attempt.submitted').exists())

    def test_background_paths_leave_unsubmitted_but_finalize_reopened(self):
        attempt = self.fixture()
        attempt.deadline = timezone.now() - timedelta(minutes=10)
        attempt.save()
        checks = [lambda: call_command('expire_attempts', stdout=io.StringIO()),
                  lambda: self.manager.get(f'/api/exams/{self.exam.pk}/monitor/'),
                  lambda: self.manager.get('/api/results/'),
                  lambda: self.manager.get(self.url + 'inspection/')]
        for check in checks:
            check()
            attempt.refresh_from_db()
            self.assertEqual(attempt.status, 'in_progress')
            self.assert_used(0)
        finalize(attempt)
        self.assert_used(1)
        for check in checks:
            Attempt.objects.filter(pk=attempt.pk).update(status='in_progress', reopen_count=1)
            check()
            attempt.refresh_from_db()
            self.assertEqual(attempt.status, 'graded')
            self.assert_used(1)

    def test_reopened_resume_answers_no_run_and_no_new_charge(self):
        attempt = self.fixture()
        key = str(attempt.snapshot[0]['id'])
        attempt.answers = {key: 1}
        finalize(attempt)
        attempt.status = 'in_progress'
        attempt.reopen_count = 1
        attempt.save()
        before = Attempt.objects.values().get(pk=attempt.pk)
        restarted = start_attempt(self.exam.pk, self.identity)
        self.assertEqual(Attempt.objects.values().get(pk=attempt.pk), before)
        self.assertEqual(public_start_attempt(restarted)['run'], '')
        self.assertEqual(self.client.get(self.url).data['answers'], {key: 1})
        response = self.client.post(self.url, {'answer_revision': attempt.answer_revision}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assert_used(1)

    def test_limit_one_leave_restart_submit_then_refuse_and_wait_only_after_submission(self):
        self.exam.max_attempts = self.inv.max_attempts = 1
        self.exam.save()
        self.inv.save()
        attempt = self.fixture()
        restarted = start_attempt(self.exam.pk, self.identity, self.inv)
        self.assertEqual(restarted.pk, attempt.pk)
        self.assert_used(0)
        data = self.client.get(f'/api/exams/{self.exam.pk}/').data
        self.assertIsNone(data['next_attempt_at'])
        self.assertIsNone(data['active_attempt_id'])
        self.assertEqual(data['attempts_remaining'], 1)
        finalize(restarted)
        with self.assertRaises(PermissionDenied):
            start_attempt(self.exam.pk, self.identity, self.inv)
        self.exam.max_attempts = 3
        self.exam.save()
        with self.assertRaises(PermissionDenied) as denial:
            start_attempt(self.exam.pk, self.identity)
        self.assertEqual(denial.exception.detail['code'], 'retry_wait')
        self.assertIsNotNone(self.client.get(f'/api/exams/{self.exam.pk}/').data['next_attempt_at'])

    def test_number_uses_highest_row_not_counter(self):
        attempt = self.fixture()
        Attempt.objects.filter(pk=attempt.pk).update(number=7)
        self.assertEqual(start_attempt(self.exam.pk, self.identity, self.inv).number, 7)
        finalize(Attempt.objects.get(pk=attempt.pk))
        self.exam.retry_interval_minutes = 0
        self.exam.save()
        self.assertEqual(start_attempt(self.exam.pk, self.identity, self.inv).number, 8)
        self.assert_used(1)

    def test_both_start_answers_carry_run_get_never_does(self):
        account = self.start()
        self.assertEqual(account.status_code, 200)
        self.assertRegex(account.data['run'], r'^[0-9a-f]{32}$')
        url = f"/api/attempts/{account.data['id']}/"
        self.assertNotIn('run', self.client.get(url, HTTP_X_ATTEMPT_RUN=account.data['run']).data)
        self.guest()
        guest = self.start(guest=True)
        self.assertEqual(guest.status_code, 200)
        self.assertNotEqual(account.data['run'], guest.data['run'])
        self.assertEqual(account.data['id'], guest.data['id'])
        self.assertNotIn('run', self.client.get(url, HTTP_X_ATTEMPT_RUN=guest.data['run']).data)
        self.assertNotIn('run', self.client.get(url).data)

    def test_guest_end_flushes_all_keys_and_is_idempotent_and_csrf_protected(self):
        self.guest()
        session = self.client.session
        for key in ['guest_pending_general', 'guest_pending_invitation', 'guest_verified', 'other']:
            session[key] = 'fixture'
        session.save()
        self.assertEqual(self.client.post('/api/guest/end/').data, {'ok': True})
        self.assertEqual(dict(self.client.session), {})
        self.assertEqual(self.client.post('/api/guest/end/').data, {'ok': True})
        protected = APIClient(enforce_csrf_checks=True)
        self.assertEqual(protected.post('/api/guest/end/').status_code, 403)

    def test_two_people_on_one_general_link_count_independently(self):
        general = GeneralInvitation.objects.create(
            exam=self.exam, created_by=self.owner, token_hash=hash_token('rules-general'),
            max_attempts=1, expires_at=timezone.now() + timedelta(days=1),
        )
        self.inv.general = general
        self.inv.save()
        other = User.objects.create_user('rules-other')
        identity = identity_for_user(other)
        inv = Invitation.objects.create(
            exam=self.exam, identity=identity, general=general, created_by=self.owner,
            token_hash=hash_token('rules-other-link'), max_attempts=1,
            expires_at=general.expires_at,
        )
        first = self.fixture()
        second = start_attempt(self.exam.pk, identity, inv)
        finalize(first)
        self.assert_used(1)
        inv.refresh_from_db()
        self.assertEqual(inv.used, 0)
        finalize(second)
        inv.refresh_from_db()
        self.assertEqual(inv.used, 1)
        self.assertEqual(AttemptBudget.objects.get(identity=identity).used, 1)

    def test_data_migration_refunds_with_floors_only_never_submitted(self):
        attempt = self.fixture()
        original = attempt.run
        budget = AttemptBudget.objects.get()
        budget.used = 3
        budget.round_start_used = 1
        budget.save()
        self.inv.used = 2
        self.inv.save()
        migration = importlib.import_module('training.migrations.0032_refund_unsubmitted_attempts')
        migration.refund_unsubmitted(apps, SimpleNamespace(connection=connection))
        budget.refresh_from_db()
        self.assertEqual(budget.used, 2)
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.used, 1)
        attempt.refresh_from_db()
        self.assertRegex(attempt.run, r'^[0-9a-f]{32}$')
        self.assertNotEqual(original, attempt.run)
        budget.used = budget.round_start_used
        budget.save()
        self.inv.used = 0
        self.inv.save()
        migration.refund_unsubmitted(apps, SimpleNamespace(connection=connection))
        budget.refresh_from_db()
        self.inv.refresh_from_db()
        self.assertEqual(budget.used, budget.round_start_used)
        self.assertEqual(self.inv.used, 0)
        Attempt.objects.filter(pk=attempt.pk).update(reopen_count=1)
        migration.refund_unsubmitted(apps, SimpleNamespace(connection=connection))
        budget.refresh_from_db()
        self.assertEqual(budget.used, budget.round_start_used)

    def test_reopening_discards_unsubmitted_and_extensions_with_one_audit(self):
        attempt = self.fixture()
        finalize(attempt)
        self.exam.retry_interval_minutes = 0
        self.exam.save()
        unused = start_attempt(self.exam.pk, self.identity)
        extension = AttemptTimeExtension.objects.create(
            id=uuid.uuid4(), attempt=unused, actor=self.owner, minutes=10,
            reason='extra time', previous_deadline=unused.deadline,
            new_deadline=unused.deadline + timedelta(minutes=10),
        )
        response = self.manager.post(self.url + 'reopenings/', {
            'request_id': str(uuid.uuid4()), 'minutes': 10, 'reason': 'Resume submission',
            'answer_revision': attempt.answer_revision, 'submitted_at': attempt.submitted_at.isoformat(),
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertFalse(Attempt.objects.filter(pk=unused.pk).exists())
        self.assertFalse(AttemptTimeExtension.objects.filter(pk=extension.pk).exists())
        self.assertEqual(AuditEvent.objects.filter(action='attempt.discarded', target=str(unused.pk)).count(), 1)
        self.assertEqual(AttemptReopening.objects.filter(attempt=attempt).count(), 1)
        self.assertEqual(Attempt.objects.filter(status='in_progress').count(), 1)
        self.assert_used(1)

    def test_restart_ignores_budget_round_and_wait_but_untimed_stays_untimed(self):
        from .timing import NO_TIME_LIMIT
        attempt = self.fixture()
        self.exam.duration_minutes = 0
        self.exam.max_attempts = 1
        self.exam.attempt_reset_minutes = 60
        self.exam.save()
        attempt.extra_time_minutes = 20
        attempt.save()
        restarted = start_attempt(self.exam.pk, self.identity)
        self.assertEqual(restarted.deadline, NO_TIME_LIMIT)
        self.assertEqual(restarted.extra_time_minutes, 20)
        self.assert_used(0)
        self.assertIsNone(self.client.get(f'/api/exams/{self.exam.pk}/').data['active_attempt_id'])

    def test_submit_before_deadline_counts_once_and_finished_get_never_exposes_run(self):
        attempt = self.fixture()
        now = timezone.now()
        attempt.deadline = now + timedelta(microseconds=1)
        attempt.save()
        with patch('training.services.timezone.now', return_value=now):
            response = self.client.post(self.url, {}, format='json', **self.header)
        self.assertEqual(response.status_code, 200)
        self.assert_used(1)
        read = self.client.get(self.url)
        self.assertEqual(read.data['status'], 'graded')
        self.assertNotIn('run', read.data)

    def test_expired_reopened_start_finalizes_without_charge_then_new_start_counts_nothing(self):
        attempt = self.fixture()
        finalize(attempt)
        self.exam.retry_interval_minutes = 0
        self.exam.save()
        Attempt.objects.filter(pk=attempt.pk).update(
            status='in_progress', reopen_count=1, deadline=timezone.now() - timedelta(days=2),
        )
        new = start_attempt(self.exam.pk, self.identity, self.inv)
        self.assertNotEqual(new.pk, attempt.pk)
        self.assertEqual(new.number, 2)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'graded')
        self.assert_used(1)

    def test_rounds_and_invitation_sql_use_submission_counts_with_number_gaps(self):
        self.exam.max_attempts = 1
        self.exam.retry_interval_minutes = 0
        self.exam.attempt_reset_minutes = 1
        self.exam.save()
        attempt = self.fixture()
        Attempt.objects.filter(pk=attempt.pk).update(number=7)
        attempt.refresh_from_db()
        finalize(attempt)
        when = attempt.graded_at + timedelta(minutes=1)
        with patch('django.utils.timezone.now', return_value=when):
            renewed = start_attempt(self.exam.pk, self.identity, self.inv)
            self.assertEqual(renewed.number, 8)
            budget = AttemptBudget.objects.get()
            self.assertEqual((budget.used, budget.round_start_used, budget.round_number), (1, 1, 2))
            self.assert_used(1)
            rows = self.manager.get('/api/invitations/?page=1').data['results']
            self.assertEqual(rows[0]['remaining_new_attempts'], 1)
            self.assertFalse(rows[0]['can_resume'])
            finalize(renewed)
        next_round = renewed.graded_at + timedelta(minutes=1)
        with patch('django.utils.timezone.now', return_value=next_round):
            data = self.client.get(f'/api/exams/{self.exam.pk}/').data
            self.assertEqual((data['round_number'], data['attempts_remaining']), (3, 1))
            rows = self.manager.get('/api/invitations/?page=1').data['results']
            self.assertEqual(rows[0]['remaining_new_attempts'], 1)

    def test_reopened_reads_resume_and_finished_migration_rows_are_untouched(self):
        attempt = self.fixture()
        finalize(attempt)
        budget = AttemptBudget.objects.values().get()
        invitation = Invitation.objects.values().get(pk=self.inv.pk)
        migration = importlib.import_module('training.migrations.0032_refund_unsubmitted_attempts')
        migration.refund_unsubmitted(apps, SimpleNamespace(connection=connection))
        self.assertEqual(AttemptBudget.objects.values().get(), budget)
        self.assertEqual(Invitation.objects.values().get(pk=self.inv.pk), invitation)
        Attempt.objects.filter(pk=attempt.pk).update(status='in_progress', reopen_count=1)
        response = self.client.get(self.url)
        self.assertNotIn('run', response.data)
        self.assertNotIn('left', response.data)
        data = self.client.get(f'/api/exams/{self.exam.pk}/').data
        self.assertEqual(data['active_attempt_id'], str(attempt.pk))
        self.assertIsNotNone(data['next_attempt_at'])
        self.guest()
        info = self.client.get('/api/guest/exam/').data
        self.assertEqual(info['active_attempt_id'], str(attempt.pk))
        self.assertIsNotNone(info['next_attempt_at'])


@skipUnless(connection.vendor == 'postgresql', 'PostgreSQL row locks required.')
@override_settings(DEBUG=True)
class QuizRuleLockTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user('rules-race')
        self.identity = identity_for_user(self.user)
        self.exam = make_exam(self.user, limit=1)
        self.inv = Invitation.objects.create(
            exam=self.exam, identity=self.identity, created_by=self.user,
            token_hash=hash_token('rules-race-link'), max_attempts=1,
            expires_at=timezone.now() + timedelta(days=1),
        )
        self.attempt = start_attempt(self.exam.pk, self.identity, self.inv)

    def assert_counted_once(self):
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.used, 1)
        self.assertEqual(AuditEvent.objects.filter(action='attempt.submitted').count(), 1)

    def test_simultaneous_finalizers_charge_once(self):
        ready = Barrier(2)

        def submit():
            try:
                stale = Attempt.objects.get(pk=self.attempt.pk)
                ready.wait(timeout=5)
                finalize(stale)
                return stale.status
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit) for _ in range(2)]
            self.assertEqual([f.result(timeout=10) for f in futures], ['graded', 'graded'])
        self.assert_counted_once()

    def test_start_waits_for_submission_and_rereads_budget_and_invitation(self):
        waiting = Event()

        def observe(execute, sql, params, many, context):
            if 'FROM "training_attempt"' in sql and 'FOR UPDATE' in sql:
                waiting.set()
            return execute(sql, params, many, context)

        def start():
            try:
                with connection.execute_wrapper(observe):
                    try:
                        start_attempt(self.exam.pk, self.identity, self.inv)
                    except PermissionDenied:
                        return 'refused'
                return 'started'
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                row = Attempt.objects.select_for_update().get(pk=self.attempt.pk)
                pending = pool.submit(start)
                self.assertTrue(waiting.wait(timeout=5))
                self.assertFalse(pending.done())
                finalize(row)
            self.assertEqual(pending.result(timeout=10), 'refused')
        self.assert_counted_once()
        self.assertEqual(Attempt.objects.count(), 1)

    def test_submit_waits_for_restart_then_refuses_old_run_without_deadlock(self):
        waiting = Event()
        old_run = self.attempt.run

        def observe(execute, sql, params, many, context):
            if 'FROM "training_attempt"' in sql and 'FOR UPDATE' in sql:
                waiting.set()
            return execute(sql, params, many, context)

        def submit():
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=self.user.pk))
                with connection.execute_wrapper(observe):
                    response = client.post(
                        f'/api/attempts/{self.attempt.pk}/', {}, format='json',
                        HTTP_X_ATTEMPT_RUN=old_run,
                    )
                return response.status_code, response.data['code']
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                restarted = start_attempt(self.exam.pk, self.identity, self.inv)
                pending = pool.submit(submit)
                self.assertTrue(waiting.wait(timeout=5))
                self.assertFalse(pending.done())
            self.assertEqual(pending.result(timeout=10), (409, 'run_ended'))
        self.assertNotEqual(restarted.run, old_run)
        self.assertEqual(AttemptBudget.objects.get().used, 0)
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.used, 0)
        self.assertFalse(AuditEvent.objects.filter(action='attempt.submitted').exists())

    def test_start_racing_a_real_submission_never_deadlocks(self):
        # The submit view updates the attempt twice (answers, then the result), so
        # its COMMIT rechecks the foreign keys while a start may hold the exam lock
        # and wait for this attempt.
        ready = Barrier(2)
        url = f'/api/attempts/{self.attempt.pk}/'

        def submit():
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=self.user.pk))
                ready.wait(timeout=5)
                return client.post(url, {}, format='json',
                                   HTTP_X_ATTEMPT_RUN=self.attempt.run).status_code
            finally:
                connections.close_all()

        def start():
            try:
                ready.wait(timeout=5)
                try:
                    start_attempt(self.exam.pk, self.identity, self.inv)
                except PermissionDenied:
                    return 'refused'
                return 'started'
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            submitting, starting = pool.submit(submit), pool.submit(start)
            outcome = submitting.result(timeout=10), starting.result(timeout=10)
        self.assertIn(outcome, [(200, 'refused'), (409, 'started')])
        self.inv.refresh_from_db()
        used = 1 if outcome[0] == 200 else 0
        self.assertEqual((AttemptBudget.objects.get().used, self.inv.used), (used, used))
        self.assertEqual(Attempt.objects.count(), 1)

    def test_reopening_racing_newer_submission_never_discards_a_submission(self):
        self.exam.max_attempts = 3
        self.exam.save()
        self.user.role = 'instructor'
        self.user.save()
        self.inv.max_attempts = 3
        self.inv.save()
        finalize(self.attempt)
        newer = start_attempt(self.exam.pk, self.identity, self.inv)
        ready = Barrier(2)
        payload = {
            'request_id': str(uuid.uuid4()), 'minutes': 10, 'reason': 'Restore submission',
            'answer_revision': self.attempt.answer_revision,
            'submitted_at': self.attempt.submitted_at.isoformat(),
        }

        def request(reopening):
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=self.user.pk))
                ready.wait(timeout=5)
                if reopening:
                    return client.post(f'/api/attempts/{self.attempt.pk}/reopenings/',
                                       payload, format='json').status_code
                return client.post(f'/api/attempts/{newer.pk}/', {}, format='json',
                                   HTTP_X_ATTEMPT_RUN=newer.run).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            reopen = pool.submit(request, True)
            submit = pool.submit(request, False)
            statuses = reopen.result(timeout=10), submit.result(timeout=10)
        self.assertIn(statuses, [(201, 404), (409, 200)])
        self.inv.refresh_from_db()
        if statuses[0] == 201:
            self.assert_counted_once()
            self.assertFalse(Attempt.objects.filter(pk=newer.pk).exists())
            self.assertEqual(Attempt.objects.get(pk=self.attempt.pk).status, 'in_progress')
        else:
            self.assertEqual(Attempt.objects.get(pk=newer.pk).status, 'graded')
            self.assertEqual(Attempt.objects.get(pk=self.attempt.pk).status, 'graded')
            self.assertEqual(AttemptBudget.objects.get().used, 2)
            self.assertEqual(self.inv.used, 2)
            self.assertFalse(AuditEvent.objects.filter(action='attempt.discarded').exists())
