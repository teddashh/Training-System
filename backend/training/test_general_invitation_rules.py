"""Synthetic live-rule, identity-budget and reversible migration coverage."""
import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import patch

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from ._test_helpers import APIClient, start_attempt
from .general_invitations import general_token, personal_for_general
from .i18n import translate
from .models import Attempt, AttemptBudget, AuditEvent, GeneralInvitation, Identity, Invitation, User
from .services import finalize, identity_for_user
from .tests import make_exam
from .views import guest_info


@override_settings(DEBUG=True, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class GeneralRuleTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 5, 12, tzinfo=dt_timezone.utc)
        self.clock = patch('django.utils.timezone.now', return_value=self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.owner = User.objects.create_user('rule-owner', role='admin')
        self.exam = make_exam(self.owner, limit=2)
        self.exam.style = 'standard'
        self.exam.attempt_reset_minutes = 4320
        self.exam.retry_interval_minutes = 5
        self.exam.starts_at = self.now - timedelta(days=1)
        self.exam.ends_at = self.now + timedelta(days=30)
        self.exam.save()
        self.manager = APIClient()
        self.manager.force_authenticate(self.owner)

    def link(self, *, email='synthetic@example.test', **rules):
        response = self.manager.post('/api/general-invitations/', {'exam': self.exam.pk, **rules}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        link = GeneralInvitation.objects.get(pk=response.data['id'])
        inv = personal_for_general(link, email)
        expected_limit = link.max_attempts if link.own_rules else self.exam.max_attempts
        self.assertEqual(inv.max_attempts, max(1, min(100, expected_limit)))
        self.assertIsNone(guest_info(inv)['invitation_remaining'])
        self.guest = APIClient()
        session = self.guest.session
        session['guest_invitation'] = session['guest_verified_invitation'] = str(inv.pk)
        # Isolate link lifetime from the independent eight-hour login session.
        session.set_expiry(730 * 86400)
        session.save()
        return link, inv

    def fail(self, inv):
        attempt = start_attempt(self.exam.pk, inv.identity, inv)
        finalize(attempt)
        attempt.refresh_from_db()
        self.assertEqual((attempt.status, attempt.passed), ('graded', False))
        return attempt

    def info(self):
        response = self.guest.get('/api/guest/exam/')
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def history_row(self, inv):
        return self.manager.get('/api/invitations/', {'exam': self.exam.pk}).data[0]

    def test_default_window_two_attempts_renewal_and_no_copied_cap(self):
        link, inv = self.link()
        Invitation.objects.filter(pk=inv.pk).update(used=900, max_attempts=1, expires_at=self.now - timedelta(days=1))
        self.exam.starts_at = self.now + timedelta(minutes=1)
        self.exam.save()
        self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 403)
        self.assertEqual(self.info()['next_attempt_at'], self.exam.starts_at)
        with patch('django.utils.timezone.now', return_value=self.now + timedelta(minutes=1)):
            self.fail(inv)
        with patch('django.utils.timezone.now', return_value=self.now + timedelta(minutes=5)):
            self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 403)
        with patch('django.utils.timezone.now', return_value=self.now + timedelta(minutes=6)):
            self.fail(inv)
            info = self.info()
            self.assertEqual(info['remaining'], 0)
            self.assertEqual(info['next_round_at'], self.now + timedelta(minutes=6, days=3))
            self.assertEqual(self.history_row(inv)['remaining_new_attempts'], 0)
        with patch('django.utils.timezone.now', return_value=self.now + timedelta(minutes=5, days=3)):
            self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 403)
        with patch('django.utils.timezone.now', return_value=self.now + timedelta(minutes=6, days=3)):
            self.assertEqual(self.info()['remaining'], 2)
            self.assertEqual(self.history_row(inv)['remaining_new_attempts'], 2)
            self.fail(inv)
        budget = AttemptBudget.objects.get()
        inv.refresh_from_db()
        self.assertEqual((budget.used, budget.round_number, inv.used), (3, 2, 903))
        self.assertFalse(link.own_rules)
        self.assertIsNone(link.expires_at)

    def test_default_reads_exam_edits_and_has_no_expiry_until_disabled(self):
        link, inv = self.link()
        self.fail(inv)
        self.exam.max_attempts = 4
        self.exam.retry_interval_minutes = 60
        self.exam.attempt_reset_minutes = 120
        self.exam.ends_at = None
        self.exam.save()
        info = self.info()
        self.assertEqual((info['remaining'], info['retry_interval_minutes'], info['attempt_reset_minutes']), (3, 60, 120))
        self.assertIsNone(info['expires_at'])
        self.assertIsNone(info['ends_at'])
        self.assertEqual(self.history_row(inv)['max_attempts'], 4)
        self.assertIsNone(self.history_row(inv)['expires_at'])
        with patch('django.utils.timezone.now', return_value=self.now + timedelta(days=365)):
            self.assertEqual(self.manager.get('/api/general-invitations/').data[0]['state'], 'active')
            self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 200)
            self.exam.published = False
            self.exam.save()
            self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 403)
            self.exam.published = True
            self.exam.save()
            self.manager.post(f'/api/general-invitations/{link.pk}/revoke/', {})
            self.assertEqual(self.guest.get('/api/guest/exam/').status_code, 403)
            self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 403)

    def test_default_closes_with_exam_and_ignores_stored_link_dates(self):
        link, inv = self.link()
        GeneralInvitation.objects.filter(pk=link.pk).update(
            expires_at=self.now - timedelta(days=1), starts_at=self.now + timedelta(days=1))
        self.assertEqual(self.info()['ends_at'], self.exam.ends_at)
        self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 200)
        with patch('django.utils.timezone.now', return_value=self.exam.ends_at):
            self.assertEqual(self.info()['ends_at'], self.exam.ends_at)
            self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 403)
            self.assertEqual(self.manager.get('/api/general-invitations/').data[0]['state'], 'expired')
            row = self.history_row(inv)
            self.assertEqual(row['state'], 'expired')
            filtered = self.manager.get('/api/invitations/', {'status': 'expired'}).data
            self.assertEqual([item['id'] for item in filtered], [str(inv.pk)])

    def test_own_numbers_replace_exam_rules_and_budget_override_still_wins(self):
        self.exam.max_attempts = 1
        self.exam.retry_interval_minutes = 525600
        self.exam.attempt_reset_minutes = 0
        self.exam.save()
        link, inv = self.link(own_rules=True, max_attempts=2, attempt_reset_minutes=10, retry_interval_minutes=1)
        self.fail(inv)
        self.assertEqual(self.info()['remaining'], 1)
        self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 403)
        with patch('django.utils.timezone.now', return_value=self.now + timedelta(minutes=1)):
            self.fail(inv)
            self.assertEqual(self.info()['next_round_at'], self.now + timedelta(minutes=11))
        with patch('django.utils.timezone.now', return_value=self.now + timedelta(minutes=11)):
            self.assertEqual(self.history_row(inv)['remaining_new_attempts'], 2)
            self.fail(inv)
        AttemptBudget.objects.update(limit_override=5)
        self.assertEqual(self.info()['remaining'], 4)
        self.assertEqual(self.info()['effective_attempt_limit'], 5)
        self.assertEqual(self.history_row(inv)['remaining_new_attempts'], 4)
        self.assertEqual(self.history_row(inv)['max_attempts'], 5)
        # An account and another link use the same identity budget.
        account = User.objects.create_user('linked-account', email='synthetic@example.test')
        inv.identity.user = account
        inv.identity.save()
        other, shared = self.link()
        self.assertEqual(shared.identity_id, inv.identity_id)
        self.assertEqual(AttemptBudget.objects.filter(exam=self.exam, identity=shared.identity).count(), 1)
        self.assertEqual(self.info()['effective_attempt_limit'], 5)

    def test_own_window_narrows_and_is_rechecked_including_running_sittings(self):
        opening, closing = self.now + timedelta(minutes=1), self.now + timedelta(minutes=20)
        link, inv = self.link(own_rules=True, max_attempts=2, attempt_reset_minutes=0,
                              retry_interval_minutes=0, starts_at=opening.isoformat(), ends_at=closing.isoformat())
        self.assertEqual(self.info()['starts_at'], opening)
        self.assertEqual(self.info()['expires_at'], closing)
        self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 403)
        with patch('django.utils.timezone.now', return_value=opening):
            self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 200)
        with patch('django.utils.timezone.now', return_value=closing):
            self.assertEqual(self.info()['ends_at'], closing)
            self.assertEqual(self.guest.post('/api/guest/exam/', {}).status_code, 403)
            self.assertEqual(self.history_row(inv)['state'], 'expired')
            self.assertEqual(self.manager.get('/api/general-invitations/').data[0]['state'], 'expired')
        # A later exam edit may narrow an already-created link further.
        self.exam.ends_at = self.now + timedelta(minutes=10)
        self.exam.save()
        self.assertEqual(self.info()['ends_at'], self.exam.ends_at)
        link.expires_at = link.starts_at = None
        link.save()
        self.assertEqual(self.info()['starts_at'], self.exam.starts_at)
        self.assertEqual(self.info()['expires_at'], self.exam.ends_at)

    def assert_closing_access(self, style, *, own_rules):
        self.exam.style = style
        self.exam.duration_minutes = 0
        self.exam.retry_interval_minutes = 0
        self.exam.ends_at = self.now + timedelta(minutes=20)
        self.exam.save()
        closing = self.now + timedelta(minutes=10) if own_rules else self.exam.ends_at
        rules = dict(own_rules=True, max_attempts=2, attempt_reset_minutes=0,
                     retry_interval_minutes=0, ends_at=closing.isoformat()) if own_rules else {}
        link, inv = self.link(**rules)
        previous = self.fail(inv)
        started = self.guest.post('/api/guest/exam/', {}, format='json')
        self.assertEqual(started.status_code, 200, started.data)
        attempt = Attempt.objects.get(pk=started.data['id'])
        self.assertEqual(attempt.deadline, closing)
        endpoint = f'/api/attempts/{attempt.pk}/'
        answers = {str(attempt.snapshot[0]['id']): 0}
        saved = self.guest.patch(endpoint, {'answers': answers}, format='json')
        self.assertEqual(saved.status_code, 200, saved.data)

        account = User.objects.create_user('closing-account')
        account_client = APIClient()
        account_client.force_authenticate(account)
        account_attempt = start_attempt(self.exam.pk, identity_for_user(account))
        self.assertEqual(account_attempt.deadline, self.exam.ends_at)

        with patch('django.utils.timezone.now', return_value=closing + timedelta(seconds=1)):
            info = self.info()
            self.assertEqual(info['ends_at'], closing)
            self.assertEqual(info['expires_at'], closing)
            self.assertIsNone(info['active_attempt_id'])
            read = self.guest.get(endpoint)
            self.assertEqual(read.status_code, 200, read.data)
            expected_status = 409 if style == 'internal' else 200
            for method in (self.guest.patch, self.guest.post):
                response = method(endpoint, {'answers': answers}, format='json')
                self.assertEqual(response.status_code, expected_status, response.data)
                if style == 'internal':
                    self.assertEqual(response.data['code'], 'run_expired')
            attempt.refresh_from_db()
            self.assertEqual(attempt.answers, answers)
            self.assertEqual(attempt.status, 'in_progress' if style == 'internal' else 'graded')
            self.assertEqual(AttemptBudget.objects.get(exam=self.exam, identity=inv.identity).used,
                             1 if style == 'internal' else 2)
            result = previous if style == 'internal' else attempt
            self.assertEqual(self.info()['last_result']['id'], str(result.pk))
            self.assertEqual(self.guest.get(f'/api/attempts/{result.pk}/').data['status'], 'graded')
            denied = self.guest.post('/api/guest/exam/', {}, format='json')
            self.assertEqual(denied.status_code, 403, denied.data)
            self.assertEqual(str(denied.data['detail']), translate('This exam is not open or has ended.'))

            newcomer = APIClient()
            denied = newcomer.post('/api/guest/exchange/', {'token': general_token(link)}, format='json')
            self.assertEqual(denied.status_code, 403, denied.data)
            self.assertEqual(str(denied.data['detail']), translate('This invitation is expired or disabled.'))
            pending = newcomer.session
            pending['guest_pending_general'] = str(link.pk)
            pending.save()
            for action, data in (('request', {'email': 'late@example.test'}), ('verify', {'code': '000000'})):
                denied = newcomer.post(f'/api/guest/email/{action}/', data, format='json')
                self.assertEqual(denied.status_code, 403, denied.data)
                self.assertEqual(str(denied.data['detail']), translate('This invitation is expired or disabled.'))
            if own_rules:
                # A different account can still start at this same instant.
                other = User.objects.create_user('after-link-closing-account')
                other_attempt = start_attempt(self.exam.pk, identity_for_user(other))
                self.assertEqual(other_attempt.deadline, self.exam.ends_at)

        # The account's deadline follows the same style-specific save/submit gate.
        with patch('django.utils.timezone.now', return_value=self.exam.ends_at + timedelta(seconds=1)):
            account_endpoint = f'/api/attempts/{account_attempt.pk}/'
            self.assertEqual(account_client.get(account_endpoint).status_code, 200)
            self.assertEqual(account_client.patch(account_endpoint, {'answers': {}}, format='json').status_code, expected_status)
            self.assertEqual(account_client.post(account_endpoint, {'answers': {}}, format='json').status_code, expected_status)
            account_attempt.refresh_from_db()
            self.assertEqual(account_attempt.status, attempt.status)

    def test_exam_closing_keeps_verified_standard_result_access(self):
        self.assert_closing_access('standard', own_rules=False)

    def test_exam_closing_keeps_verified_internal_expiry_access(self):
        self.assert_closing_access('internal', own_rules=False)

    def test_own_closing_caps_standard_deadline_and_keeps_result_access(self):
        self.assert_closing_access('standard', own_rules=True)

    def test_own_closing_caps_internal_deadline_and_keeps_expiry_access(self):
        self.assert_closing_access('internal', own_rules=True)

    def test_internal_restart_caps_before_extra_time_and_preserves_it_after_closing(self):
        self.exam.style = 'internal'
        self.exam.duration_minutes = 60
        self.exam.save()
        closing = self.now + timedelta(minutes=10)
        _, inv = self.link(own_rules=True, max_attempts=2, attempt_reset_minutes=0,
                           retry_interval_minutes=0, ends_at=closing.isoformat())
        attempt = start_attempt(self.exam.pk, inv.identity, inv)
        extended = closing + timedelta(minutes=5)
        Attempt.objects.filter(pk=attempt.pk).update(extra_time_minutes=5, deadline=extended)
        with patch('django.utils.timezone.now', return_value=self.now + timedelta(minutes=1)):
            restarted = start_attempt(self.exam.pk, inv.identity, inv)
            self.assertEqual(restarted.deadline, extended)
        with patch('django.utils.timezone.now', return_value=closing + timedelta(seconds=1)):
            response = self.guest.post('/api/guest/exam/', {}, format='json')
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data['id'], str(attempt.pk))
            attempt.refresh_from_db()
            self.assertEqual(attempt.deadline, extended)
        with patch('django.utils.timezone.now', return_value=extended):
            response = self.guest.post('/api/guest/exam/', {}, format='json')
            self.assertEqual(response.status_code, 403, response.data)
            self.assertEqual(str(response.data['detail']), translate('This exam is not open or has ended.'))

    def test_disabling_link_stops_verified_attempt_read_save_and_submit(self):
        for own in (False, True):
            with self.subTest(own_rules=own):
                # Direct flag update also exercises access independently of copied revocation.
                self.link(email=f'disabled-{own}@example.test', own_rules=own, max_attempts=2,
                          attempt_reset_minutes=0, retry_interval_minutes=0)
                response = self.guest.post('/api/guest/exam/', {}, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                attempt = Attempt.objects.get(pk=response.data['id'])
                GeneralInvitation.objects.filter(pk=attempt.invitation.general_id).update(revoked=True)
                endpoint = f'/api/attempts/{attempt.pk}/'
                for method in (self.guest.get, self.guest.patch, self.guest.post):
                    response = method(endpoint)
                    self.assertEqual(response.status_code, 403, response.data)
                    self.assertEqual(str(response.data['detail']), translate('This invitation is expired or disabled.'))

    def test_stale_days_payload_is_rejected_without_creating_or_auditing(self):
        counts = (GeneralInvitation.objects.count(), Invitation.objects.count(), AuditEvent.objects.count())
        response = self.manager.post('/api/general-invitations/',
                                     {'exam': self.exam.pk, 'max_attempts': 2, 'days': 7}, format='json')
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(str(response.data['days'][0]), translate('Use the exam rules or set rules for this link.'))
        self.assertEqual((GeneralInvitation.objects.count(), Invitation.objects.count(), AuditEvent.objects.count()), counts)

    def test_internal_restarts_ignore_copied_cap_and_waits_count_from_submission(self):
        self.exam.style = 'internal'
        self.exam.save()
        link, inv = self.link(own_rules=True, max_attempts=3, attempt_reset_minutes=0, retry_interval_minutes=1)
        Invitation.objects.filter(pk=inv.pk).update(used=50, expires_at=self.now - timedelta(days=1))
        first = start_attempt(self.exam.pk, inv.identity, inv)
        again = start_attempt(self.exam.pk, inv.identity, inv)
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(AttemptBudget.objects.get().used, 0)
        finalize(again)
        self.assertEqual(self.info()['remaining'], 2)
        with self.assertRaises(PermissionDenied):
            start_attempt(self.exam.pk, inv.identity, inv)
        with patch('django.utils.timezone.now', return_value=self.now + timedelta(minutes=1)):
            self.fail(inv)

    def test_validation_dates_and_numeric_bounds_at_fields(self):
        base = {'exam': self.exam.pk, 'own_rules': True, 'max_attempts': 2,
                'attempt_reset_minutes': 0, 'retry_interval_minutes': 0}
        cases = [
            ('starts_at', (self.exam.starts_at - timedelta(seconds=1)).isoformat(), 'The opening time cannot be before the exam opens.'),
            ('ends_at', (self.exam.ends_at + timedelta(seconds=1)).isoformat(), 'The closing time cannot be after the exam closes.'),
            ('ends_at', self.exam.starts_at.isoformat(), 'The closing time must be after the opening time.'),
            ('max_attempts', 0, None),
            ('attempt_reset_minutes', -1, None), ('attempt_reset_minutes', 525601, None),
            ('retry_interval_minutes', -1, None), ('retry_interval_minutes', 525601, None),
            ('retry_interval_minutes', 1.5, None),
        ]
        for field, value, message in cases:
            with self.subTest(field=field, value=value):
                response = self.manager.post('/api/general-invitations/', {**base, field: value}, format='json')
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn(field, response.data)
                if message:
                    self.assertIn(message, str(response.data[field]))
        response = self.manager.post('/api/general-invitations/', {**base, 'starts_at': self.exam.starts_at.isoformat(),
                                    'ends_at': self.exam.ends_at.isoformat(), 'retry_interval_minutes': 525600,
                                    'attempt_reset_minutes': 525600, 'max_attempts': 100}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        # Match the exam API, which does not share its UI's 100-attempt cap.
        response = self.manager.post('/api/general-invitations/', {**base, 'max_attempts': 101}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['max_attempts'], 101)


class GeneralRulesMigrationTests(TransactionTestCase):
    def test_three_legacy_rows_and_reverse_null_dates_and_clamped_limits(self):
        before = [('training', '0037_definition_versions')]
        after = [('training', '0038_general_invitation_rules')]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        now = datetime(2026, 12, 5, 12, tzinfo=dt_timezone.utc)
        with patch('django.utils.timezone.now', return_value=now):
            try:
                executor.migrate(before)
                apps = executor.loader.project_state(before).apps
                owner = apps.get_model('training', 'User').objects.create(username='migration-owner')
                exam = apps.get_model('training', 'Exam').objects.create(owner_id=owner.pk, title='Synthetic', max_attempts=2,
                    attempt_reset_minutes=4320, retry_interval_minutes=7, ends_at=now + timedelta(days=14))
                Link = apps.get_model('training', 'GeneralInvitation')
                old = [Link.objects.create(exam_id=exam.pk, created_by_id=owner.pk, max_attempts=limit,
                       token_hash=str(uuid.uuid4()), expires_at=now + timedelta(days=index + 1))
                       for index, limit in enumerate((1, 2, 2))]
                executor = MigrationExecutor(connection)
                executor.migrate(after)
                apps = executor.loader.project_state(after).apps
                Link = apps.get_model('training', 'GeneralInvitation')
                for source in old:
                    link = Link.objects.get(pk=source.pk)
                    self.assertEqual((link.own_rules, link.max_attempts, link.attempt_reset_minutes, link.retry_interval_minutes),
                                     (True, source.max_attempts, 0, 7))
                    self.assertIsNone(link.starts_at)
                    self.assertEqual(link.expires_at, source.expires_at)
                inherited = Link.objects.create(exam_id=exam.pk, created_by_id=owner.pk, token_hash='inherited', own_rules=False)
                apps.get_model('training', 'Exam').objects.filter(pk=exam.pk).update(max_attempts=200)
                undated_exam = apps.get_model('training', 'Exam').objects.create(owner_id=owner.pk, title='Undated')
                undated = Link.objects.create(exam_id=undated_exam.pk, created_by_id=owner.pk, token_hash='undated',
                                             own_rules=True, max_attempts=0)
                explicit = Link.objects.create(exam_id=exam.pk, created_by_id=owner.pk, token_hash='explicit',
                    own_rules=True, max_attempts=200, expires_at=now + timedelta(days=2))
                executor = MigrationExecutor(connection)
                executor.migrate(before)
                Link = executor.loader.project_state(before).apps.get_model('training', 'GeneralInvitation')
                self.assertEqual(Link.objects.get(pk=inherited.pk).expires_at, exam.ends_at)
                self.assertEqual(Link.objects.get(pk=inherited.pk).max_attempts, 100)
                self.assertEqual(Link.objects.get(pk=undated.pk).expires_at, now + timedelta(days=90))
                self.assertEqual(Link.objects.get(pk=undated.pk).max_attempts, 1)
                self.assertEqual(Link.objects.get(pk=explicit.pk).expires_at, explicit.expires_at)
                self.assertEqual(Link.objects.get(pk=explicit.pk).max_attempts, 100)
                self.assertFalse(Link.objects.filter(expires_at=None).exists())
                for source in old:
                    restored = Link.objects.get(pk=source.pk)
                    self.assertEqual((restored.max_attempts, restored.expires_at),
                                     (source.max_attempts, source.expires_at))
            finally:
                MigrationExecutor(connection).migrate(latest)
