"""Synthetic, socket-free contracts; one explicitly opt-in throwaway SMB integration."""
import errno
import hashlib
import io
import logging
import os
import socket
import stat
import threading
from contextlib import ExitStack
from datetime import datetime, timedelta
from datetime import timezone as utc_timezone
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient
from smbprotocol.exceptions import (
    SMBAuthenticationError,
    SMBOSError,
    SMBResponseException,
)
from smbprotocol.header import SMB2HeaderResponse
from smbprotocol.open import CreateOptions, FilePipePrinterAccessMask

from . import results_folder as folders
from . import results_folder_writer as writer
from ._test_helpers import set_options
from .csv_exports import csv_bytes
from .exam_exports import PASSED_COLUMNS
from .i18n import translate
from .management.commands.run_scheduler import scheduler_tick
from .models import (
    Attempt,
    AuditEvent,
    Exam,
    Identity,
    PassedResultFolder,
    ResultsFolderAccount,
    SystemSettings,
    User,
)
from .runtime_settings import decrypt

FOLDER = r'\\files.example.test\Share\Records'
ACCOUNT = r'EXAMPLE\svc-training'
PASSWORD = 'synthetic-password'
BASE = '/api/results-folder/'
LOCAL = {'ENVIRONMENT_LABEL': '', 'SETTINGS_ENCRYPTION_KEY': '',
             'INTERFACE_LANGUAGES': ['en', 'zh-TW', 'es'], 'INTERFACE_LANGUAGES_SERVER': True}


class NoSockets:
    def setUp(self):
        super().setUp()
        for name in ('socket.socket', 'socket.create_connection', 'socket.getaddrinfo'):
            guard = patch(name, side_effect=AssertionError('No sockets in offline tests'))
            guard.start()
            self.addCleanup(guard.stop)


def response_error(status):
    header = SMB2HeaderResponse()
    header['status'] = status
    return SMBResponseException(header)


@override_settings(**LOCAL)
class FolderValidationTests(NoSockets, SimpleTestCase):
    def test_paths_normalized_and_boundaries(self):
        for value in (FOLDER, FOLDER + '\\', '//files.example.test/Share/Records///'):
            self.assertEqual(folders.validate_folder(value), FOLDER)
        self.assertEqual(folders.validate_folder(r'\\files.example.test\Share'), r'\\files.example.test\Share')
        for value in ('\\\\' + 's' * 253 + '\\Share', '\\\\s\\' + 'a' * 255,
                      '\\\\s\\Share\\' + 'a' * 255):
            self.assertEqual(folders.validate_folder(value), value)
        value = '\\\\s\\' + 'a' * 200 + '\\' + 'b' * 195
        self.assertEqual(len(value), 400)
        self.assertEqual(folders.validate_folder(value), value)
        with self.assertRaises(ValidationError):
            folders.validate_folder(value + 'x')

    def test_every_refused_path_shape(self):
        values = [None, 7, {}, '', 'C:\\Records', '/files.example.test/Share',
                  '\\files.example.test\\Share', '\\\\files.example.test', '\\\\files.example.test\\',
                  '\\\\\\files.example.test\\Share', '\\\\s\\Share\\\\Records', '\\\\s\\\\Share',
                  '\\\\s:445\\Share', '\\\\s_name\\Share', '\\\\[::1]\\Share', '\\\\界\\Share',
                  '\\\\' + 's' * 254 + '\\Share', '\\\\s\\' + 'a' * 256,
                  '\\\\s\\Share\\' + 'a' * 256]
        for part in ('.', '..', 'a:b', 'a*b', 'a?b', 'a"b', 'a<b', 'a>b', 'a|b',
                     'a\nb', 'a\tb', 'a\x00b', 'a\x7fb', 'a\x85b', 'a\u200bb'):
            values.extend(('\\\\s\\' + part, '\\\\s\\Share\\' + part))
        for value in values:
            with self.subTest(value=value), self.assertRaises(ValidationError) as error:
                folders.validate_folder(value)
            self.assertEqual(str(error.exception.detail[0]), folders.FOLDER_MESSAGE)

    def test_accounts_preserved_and_rejected_controls_and_lengths(self):
        for value in (ACCOUNT, 'svc-training@example.test', 'svc-training', 'x' * 200, ' svc-training '):
            self.assertEqual(folders.validate_account(value), value)
        for value in (None, 4, {}, '', ' ', 'x' * 201, 'a\nb', 'a\x00b', 'a\x7fb', 'a\x85b', 'a\u200bb'):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                folders.validate_account(value)


@override_settings(**LOCAL)
class ResultsFolderTests(NoSockets, TestCase):
    def setUp(self):
        super().setUp()
        set_options(as400_results=True)
        self.admin = User.objects.create_user('synthetic-admin', role='admin')
        self.owner = User.objects.create_user('synthetic-owner', role='instructor')
        self.learner = User.objects.create_user('synthetic-learner', employee_id='000123',
                                                email='learner@example.test', department='Safety')
        self.identity = Identity.objects.create(user=self.learner, label='Synthetic learner', key='synthetic-key')
        self.exam = Exam.objects.create(owner=self.owner, title='Synthetic exam')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.fake = SimpleNamespace(write=Mock(side_effect=self.written), test_folder=Mock(), FolderError=writer.FolderError)
        fake_patch = patch.object(folders, 'writer', self.fake)
        fake_patch.start()
        self.addCleanup(fake_patch.stop)
        self.calls = []

    def written(self, folder, account, password, exam_id, body):
        self.calls.append((folder, account, password, exam_id, body))
        return f'exam-{exam_id}-passed-as400.csv', False

    def save_account(self, **extra):
        return self.client.put(BASE, {'account': ACCOUNT, 'password': PASSWORD, **extra}, format='json')

    def add_rule(self, exam=None, **extra):
        return self.client.post(BASE + 'rules/', {'exam': (exam or self.exam).pk, 'folder': FOLDER, **extra}, format='json')

    def rule(self):
        return PassedResultFolder.objects.get(exam=self.exam)

    def attempt(self, **extra):
        values = {'exam': self.exam, 'identity': self.identity, 'number': 1, 'status': 'graded',
                      'pass_score': 70, 'deadline': timezone.now(), 'submitted_at': timezone.now(), 'score': 80, 'passed': True}
        values.update(extra)
        return Attempt.objects.create(**values)

    def ready(self):
        self.assertEqual(self.save_account().status_code, 200)
        self.assertEqual(self.add_rule().status_code, 201)
        self.attempt()

    def test_empty_get_no_settings_dependency_and_exact_contract(self):
        settings_before = list(SystemSettings.objects.values())
        self.assertEqual(self.client.get(BASE).json(), {'account': '', 'password_set': False, 'refused': False, 'rules': []})
        self.assertFalse(ResultsFolderAccount.objects.exists())
        self.assertEqual(list(SystemSettings.objects.values()), settings_before)
        created = self.add_rule(folder='//files.example.test/Share/Records/')
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json(), {'id': self.rule().pk,
            'exam': {'id': self.exam.pk, 'title': self.exam.title, 'record_id': self.exam.record_id},
            'folder': FOLDER, 'file_name': '', 'rows': 0, 'written_at': None, 'error': '', 'retry_at': None})

    def test_secret_encryption_empty_retention_audit_and_no_network_in_requests(self):
        settings_before = list(SystemSettings.objects.values())
        self.ready()
        row = ResultsFolderAccount.objects.get()
        ciphertext = row.password
        self.assertNotEqual(ciphertext, PASSWORD)
        self.assertEqual(decrypt(ciphertext), PASSWORD)
        self.assertEqual(self.save_account(password='').status_code, 200)
        self.assertEqual(ResultsFolderAccount.objects.get().password, ciphertext)
        rule_id = self.rule().pk
        self.assertEqual(self.client.post(BASE + f'rules/{rule_id}/write/').status_code, 202)
        for response in (self.save_account(password=''), self.client.get(BASE)):
            self.assertNotIn(PASSWORD, response.content.decode())
            self.assertNotIn(ciphertext, response.content.decode())
            self.assertNotIn('password', response.json().keys())
        with self.assertLogs('training.results_folder', level='INFO') as logs:
            folders.deliver_passed_results()
        for sensitive in (PASSWORD, ciphertext, ACCOUNT, FOLDER, 'passed-as400.csv'):
            self.assertNotIn(sensitive, str(logs.output))
            self.assertNotIn(sensitive, str(list(AuditEvent.objects.values())))
        self.assertEqual(self.fake.write.call_count, 1)
        self.fake.test_folder.assert_not_called()
        self.assertEqual(AuditEvent.objects.get(action='results_folder.rule.write').detail, {'exam': self.exam.pk})
        self.assertEqual(list(SystemSettings.objects.values()), settings_before)

    def test_account_password_validation_and_encryption_failure(self):
        for value in ('', 'x' * 257, None, 5, {}):
            self.assertEqual(self.save_account(password=value).status_code, 400)
        self.assertFalse(ResultsFolderAccount.objects.exists())
        with override_settings(SETTINGS_ENCRYPTION_KEY='invalid'):
            response = self.save_account()
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(PASSWORD, response.content.decode())
        self.assertEqual(self.save_account(password='x' * 256).status_code, 200)
        for account in ('', None, 'x' * 201, 'a\nb', 'a\x7fb'):
            self.assertEqual(self.save_account(account=account).status_code, 400)

    def routes(self, rule_id=123):
        return [('get', BASE, {}), ('put', BASE, {'account': ACCOUNT, 'password': PASSWORD}),
                ('post', BASE + 'test/', {'folder': FOLDER}),
                ('post', BASE + 'rules/', {'exam': self.exam.pk, 'folder': FOLDER}),
                ('delete', BASE + f'rules/{rule_id}/', {}),
                ('post', BASE + f'rules/{rule_id}/write/', {})]

    def test_every_route_permissions(self):
        for role in ('learner', 'instructor', 'training_admin', 'exam_admin', 'course_creator', 'training_scheduler', 'unknown'):
            user = User.objects.create_user('synthetic-permission-' + role, role=role, is_staff=True, is_superuser=True)
            self.client.force_authenticate(user)
            for method, path, body in self.routes():
                with self.subTest(role=role, method=method, path=path):
                    self.assertEqual(getattr(self.client, method)(path, body, format='json').status_code, 403)
        self.admin.is_active = False
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(BASE).status_code, 403)
        self.client.force_authenticate(None)
        self.assertIn(self.client.get(BASE).status_code, (401, 403))
        self.fake.write.assert_not_called()
        self.fake.test_folder.assert_not_called()

    def test_environment_label_all_routes_and_duty_leave_state_untouched(self):
        self.ready()
        before = list(PassedResultFolder.objects.values())
        credentials = list(ResultsFolderAccount.objects.values())
        for label in ('Testing', ' '):
            with override_settings(ENVIRONMENT_LABEL=label):
                self.assertFalse(folders.available())
                for user in (self.admin, self.learner, None):
                    self.client.force_authenticate(user)
                    for method, path, body in self.routes(self.rule().pk):
                        self.assertEqual(getattr(self.client, method)(path, body, format='json').status_code, 404)
                with self.assertNumQueries(0):
                    folders.deliver_passed_results()
        self.assertEqual(list(PassedResultFolder.objects.values()), before)
        self.assertEqual(list(ResultsFolderAccount.objects.values()), credentials)
        self.fake.write.assert_not_called()
        self.fake.test_folder.assert_not_called()

    def test_disabled_option_hides_all_routes_and_preserves_pending_delivery(self):
        self.ready()
        before = list(PassedResultFolder.objects.values())
        credentials = list(ResultsFolderAccount.objects.values())
        rule_id = self.rule().pk
        set_options(as400_results=False)
        for user in (self.admin, self.learner, None):
            self.client.force_authenticate(user)
            for method, path, body in self.routes(rule_id):
                self.assertEqual(getattr(self.client, method)(path, body, format='json').status_code, 404)
        folders.deliver_passed_results()
        self.assertEqual(list(PassedResultFolder.objects.values()), before)
        self.assertEqual(list(ResultsFolderAccount.objects.values()), credentials)
        self.fake.write.assert_not_called()
        self.fake.test_folder.assert_not_called()

    def test_rule_any_exam_duplicates_invalid_missing_delete_cascade_and_audits(self):
        self.assertEqual(self.add_rule().status_code, 201)
        duplicate = self.add_rule()
        self.assertEqual(duplicate.status_code, 400)
        self.assertEqual(duplicate.json(), ['This exam already has a folder.'])
        for exam in (None, 0, '1', True, -1):
            self.assertEqual(self.client.post(BASE + 'rules/', {'exam': exam, 'folder': FOLDER}, format='json').status_code, 400)
        self.assertEqual(self.client.post(BASE + 'rules/', {'exam': 999999, 'folder': FOLDER}, format='json').status_code, 404)
        for path in ('rules/999999/', 'rules/999999/write/'):
            method = self.client.delete if path.endswith('999999/') else self.client.post
            self.assertEqual(method(BASE + path).status_code, 404)
        rule_id = self.rule().pk
        self.assertEqual(self.client.delete(BASE + f'rules/{rule_id}/').status_code, 204)
        self.assertFalse(PassedResultFolder.objects.exists())
        self.assertTrue(AuditEvent.objects.filter(action='results_folder.rule.delete', target=str(rule_id)).exists())
        self.add_rule()
        self.exam.delete()
        self.assertFalse(PassedResultFolder.objects.exists())
        self.fake.write.assert_not_called()

    def test_empty_no_credentials_and_unreadable_password_do_nothing(self):
        self.add_rule()
        self.attempt()
        folders.deliver_passed_results()
        self.save_account()
        with override_settings(SECRET_KEY='synthetic-changed'):
            folders.deliver_passed_results()
            # The saved password cannot be read any more: it counts as not saved until it is entered again.
            self.assertFalse(self.client.get(BASE).json()['password_set'])
            self.assertEqual(self.client.put(BASE, {'account': ACCOUNT, 'password': ''}, format='json').status_code, 400)
        self.assertTrue(self.client.get(BASE).json()['password_set'])
        ResultsFolderAccount.objects.update(account='')
        folders.deliver_passed_results()
        self.fake.write.assert_not_called()
        self.assertEqual(self.rule().error, '')

    def test_empty_first_pass_same_list_second_person_and_changed_row_match_manual_bytes(self):
        self.save_account()
        self.add_rule()
        before = list(PassedResultFolder.objects.values())
        folders.deliver_passed_results()
        self.fake.write.assert_not_called()
        self.assertEqual(list(PassedResultFolder.objects.values()), before)
        self.attempt()
        folders.deliver_passed_results()
        self.assertEqual(len(self.calls), 1)
        manual = self.client.get(f'/api/exam-exports/?format=ibmi&exam={self.exam.pk}')
        self.assertEqual(manual.status_code, 200)
        self.assertEqual(self.calls[-1][4], manual.content)
        rule = self.rule()
        self.assertEqual(rule.content_hash, hashlib.sha256(manual.content).hexdigest())
        self.assertEqual(rule.rows, 1)
        self.assertIsNotNone(rule.written_at)
        before = list(PassedResultFolder.objects.values())
        folders.deliver_passed_results()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(list(PassedResultFolder.objects.values()), before)
        second = User.objects.create_user('synthetic-second', employee_id='000124')
        second_identity = Identity.objects.create(user=second, label='Second synthetic learner', key='synthetic-second')
        self.attempt(identity=second_identity)
        folders.deliver_passed_results()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.rule().rows, 2)
        self.learner.department = 'Operations'
        self.learner.save()
        folders.deliver_passed_results()
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[-1][4], self.client.get(f'/api/exam-exports/?format=ibmi&exam={self.exam.pk}').content)

    def test_identity_refusal_rechecks_without_delay_and_recovery(self):
        self.ready()
        self.learner.employee_id, self.learner.email = None, ''
        self.learner.save()
        folders.deliver_passed_results()
        self.assertEqual((self.rule().error, self.rule().failures, self.rule().retry_at), ('identity', 0, None))
        folders.deliver_passed_results()
        self.fake.write.assert_not_called()
        self.assertEqual(self.client.get(BASE).json()['rules'][0]['error'], translate(folders.IDENTITY_MESSAGE))
        self.learner.email = 'learner@example.test'
        self.learner.save()
        folders.deliver_passed_results()
        self.assertEqual(self.fake.write.call_count, 1)
        self.assertEqual(self.rule().error, '')

    def test_refusal_is_cleared_when_the_folder_already_holds_the_current_content(self):
        self.ready()
        folders.deliver_passed_results()
        self.assertEqual(self.fake.write.call_count, 1)
        # A later change failed and was then withdrawn: the content is again what the folder holds.
        PassedResultFolder.objects.update(error='unreachable', failures=2, retry_at=timezone.now() - timedelta(minutes=1))
        folders.deliver_passed_results()
        current = self.rule()
        self.assertEqual((current.error, current.failures, current.retry_at), ('', 0, None))
        PassedResultFolder.objects.update(error='identity')
        folders.deliver_passed_results()
        self.assertEqual((self.rule().error, self.fake.write.call_count), ('', 1))

    def test_each_failure_retries_and_preserves_last_success_then_success_clears(self):
        self.ready()
        folders.deliver_passed_results()
        first = self.rule()
        now = timezone.now()
        for code in ('unreachable', 'refused', 'missing', 'denied', 'failed'):
            with self.subTest(code=code):
                PassedResultFolder.objects.update(content_hash='', error='', failures=0, retry_at=None)
                ResultsFolderAccount.objects.update(refused=False)
                self.fake.write.side_effect = writer.FolderError(code, secondary=True)
                with patch('training.results_folder.timezone.now', return_value=now), self.assertLogs('training.results_folder') as logs:
                    folders.deliver_passed_results()
                current = self.rule()
                self.assertEqual((current.error, current.failures, current.retry_at), (code, 1, now + timedelta(minutes=2)))
                self.assertEqual((current.rows, current.file_name, current.written_at), (first.rows, first.file_name, first.written_at))
                self.assertIn(f'code={code}', logs.output[0])
                self.assertIn('secondary=True', logs.output[0])
                self.assertEqual(self.client.get(BASE).json()['rules'][0]['error'], folders.MESSAGES[code])
                self.fake.write.reset_mock()
                folders.deliver_passed_results()
                self.fake.write.assert_not_called()
        ResultsFolderAccount.objects.update(refused=False)
        self.fake.write.side_effect = self.written
        PassedResultFolder.objects.update(retry_at=now)
        with patch('training.results_folder.timezone.now', return_value=now):
            folders.deliver_passed_results()
        current = self.rule()
        self.assertEqual((current.error, current.failures, current.retry_at), ('', 0, None))
        self.assertTrue(current.content_hash)

    def test_backoff_two_four_eight_and_sixty_minute_limit(self):
        self.ready()
        now = timezone.now()
        self.fake.write.side_effect = writer.FolderError('unreachable')
        for failures, minutes in ((0, 2), (1, 4), (2, 8), (4, 32), (5, 60), (10000, 60)):
            PassedResultFolder.objects.update(failures=failures, retry_at=None)
            with patch('training.results_folder.timezone.now', return_value=now):
                folders.deliver_passed_results()
            self.assertEqual(self.rule().retry_at, now + timedelta(minutes=minutes))
            self.assertEqual(self.rule().failures, failures + 1)

    def test_failed_rule_does_not_change_its_written_state_or_block_another_rule(self):
        self.ready()
        second = Exam.objects.create(owner=self.admin, title='Second synthetic exam')
        self.add_rule(second)
        self.attempt(exam=second)
        self.fake.write.side_effect = [writer.FolderError('failed'), ('second.csv', True)]
        folders.deliver_passed_results()
        self.assertEqual(self.fake.write.call_count, 2)
        failed = self.rule()
        self.assertEqual((failed.content_hash, failed.file_name, failed.rows, failed.written_at), ('', '', 0, None))
        successful = PassedResultFolder.objects.get(exam=second)
        self.assertTrue(successful.content_hash)
        self.assertEqual(successful.file_name, 'second.csv')
        self.assertEqual(successful.rows, 1)

    def test_failed_update_retains_hash_and_last_successful_file(self):
        self.ready()
        folders.deliver_passed_results()
        previous = self.rule()
        self.learner.department = 'Operations'
        self.learner.save()
        self.fake.write.side_effect = writer.FolderError('denied')
        folders.deliver_passed_results()
        current = self.rule()
        self.assertEqual((current.content_hash, current.file_name, current.rows, current.written_at),
                         (previous.content_hash, previous.file_name, previous.rows, previous.written_at))
        self.assertEqual(len(self.calls), 1)

    def test_unexpected_writer_failure_is_sanitized_and_other_rules_continue(self):
        self.ready()
        self.fake.write.side_effect = RuntimeError(PASSWORD + ACCOUNT + FOLDER)
        with self.assertLogs('training.results_folder') as logs:
            folders.deliver_passed_results()
        self.assertEqual(self.rule().error, 'failed')
        for value in (PASSWORD, ACCOUNT, FOLDER):
            self.assertNotIn(value, str(logs.output))

    def test_disable_during_write_stops_next_delivery_even_with_a_cached_job_snapshot(self):
        from .models import SystemSettings
        from .runtime_settings import settings_snapshot

        self.ready()
        second = Exam.objects.create(owner=self.admin, title='Second exam')
        self.add_rule(second)
        self.attempt(exam=second)

        def disable(*args):
            SystemSettings.objects.filter(pk=1).update(options={'as400_results': False})
            return self.written(*args)

        self.fake.write.side_effect = disable
        with settings_snapshot():
            folders.deliver_passed_results()
        self.assertEqual(self.fake.write.call_count, 1)
        self.assertIsNone(PassedResultFolder.objects.get(exam=second).written_at)
        set_options(as400_results=True)
        self.fake.write.side_effect = self.written
        folders.deliver_passed_results()
        self.assertEqual([call[3] for call in self.calls], [self.exam.pk, second.pk])

    def test_refused_stops_all_rules_save_account_resumes_all_without_password_change(self):
        self.ready()
        second = Exam.objects.create(owner=self.admin, title='Second synthetic exam')
        self.add_rule(second)
        self.attempt(exam=second)
        self.fake.write.side_effect = writer.FolderError('refused')
        folders.deliver_passed_results()
        self.assertEqual(self.fake.write.call_count, 1)
        self.assertTrue(ResultsFolderAccount.objects.get().refused)
        folders.deliver_passed_results()
        self.assertEqual(self.fake.write.call_count, 1)
        token = ResultsFolderAccount.objects.get().password
        self.save_account(password='')
        self.assertFalse(ResultsFolderAccount.objects.get().refused)
        self.assertEqual(ResultsFolderAccount.objects.get().password, token)
        self.assertFalse(PassedResultFolder.objects.exclude(failures=0, retry_at=None).exists())
        self.fake.write.side_effect = self.written
        folders.deliver_passed_results()
        self.assertEqual(self.fake.write.call_count, 3)

    def test_write_again_clears_only_requested_state_and_does_not_write_in_request(self):
        self.ready()
        folders.deliver_passed_results()
        original = self.rule()
        PassedResultFolder.objects.update(failures=5, retry_at=timezone.now() + timedelta(hours=1), error='denied')
        response = self.client.post(BASE + f'rules/{original.pk}/write/')
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.content, b'')
        current = self.rule()
        self.assertEqual((current.content_hash, current.failures, current.retry_at), ('', 0, None))
        self.assertEqual((current.file_name, current.rows, current.written_at, current.error),
                         (original.file_name, original.rows, original.written_at, 'denied'))
        self.assertEqual(self.fake.write.call_count, 1)
        folders.deliver_passed_results()
        self.assertEqual(self.fake.write.call_count, 2)

    def test_test_route_throttle_each_code_refused_and_success_clears(self):
        self.save_account()
        now = timezone.now()
        for code in ('unreachable', 'refused', 'missing', 'denied', 'failed'):
            ResultsFolderAccount.objects.update(tested_at=None)
            self.fake.test_folder.side_effect = writer.FolderError(code)
            with patch('training.results_folder_views.timezone.now', return_value=now):
                response = self.client.post(BASE + 'test/', {'folder': FOLDER}, format='json')
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {'detail': folders.MESSAGES[code]})
                calls = self.fake.test_folder.call_count
                for offset in (0, 9.999):
                    with patch('training.results_folder_views.timezone.now', return_value=now + timedelta(seconds=offset)):
                        response = self.client.post(BASE + 'test/', {'folder': FOLDER}, format='json')
                    self.assertEqual(response.status_code, 429)
                    self.assertEqual(response.json(), {'detail': 'Wait a moment before the next test.'})
                self.assertEqual(self.fake.test_folder.call_count, calls)
        self.assertTrue(ResultsFolderAccount.objects.get().refused)
        self.fake.test_folder.side_effect = None
        with patch('training.results_folder_views.timezone.now', return_value=now + timedelta(seconds=10)):
            response = self.client.post(BASE + 'test/', {'folder': FOLDER}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'ok': True})
        self.assertFalse(ResultsFolderAccount.objects.get().refused)
        self.fake.test_folder.assert_called_with(FOLDER, ACCOUNT, PASSWORD)

    def test_test_without_credentials_invalid_folder_and_localized_errors(self):
        self.assertEqual(self.client.post(BASE + 'test/', {'folder': FOLDER}, format='json').status_code, 400)
        self.fake.test_folder.assert_not_called()
        self.assertEqual(self.client.post(BASE + 'test/', {'folder': 'C:/Records'}, format='json').status_code, 400)
        self.save_account()
        self.add_rule()
        PassedResultFolder.objects.update(error='denied')
        for locale, message in (('zh-TW', '此帳號無法寫入此資料夾。'), ('es', 'La cuenta no puede escribir en esta carpeta.')):
            self.assertEqual(self.client.get(BASE, HTTP_ACCEPT_LANGUAGE=locale).json()['rules'][0]['error'], message)

    def test_test_success_allows_duty_after_retry_time(self):
        self.ready()
        self.fake.write.side_effect = writer.FolderError('refused')
        folders.deliver_passed_results()
        self.assertEqual(self.client.post(BASE + 'test/', {'folder': FOLDER}, format='json').status_code, 200)
        self.fake.write.side_effect = self.written
        PassedResultFolder.objects.update(retry_at=None)
        folders.deliver_passed_results()
        self.assertEqual(self.fake.write.call_count, 2)

    def test_migration_only_creates_the_two_tables(self):
        migration = MigrationLoader(connection).get_migration('training', '0039_results_folders')
        self.assertEqual([type(operation).__name__ for operation in migration.operations], ['CreateModel', 'CreateModel'])
        self.assertEqual({operation.name for operation in migration.operations}, {'PassedResultFolder', 'ResultsFolderAccount'})


class FakeFile(io.BytesIO):
    def __init__(self, fake, path):
        super().__init__()
        self.fake, self.path = fake, path
        self.write_calls = 0

    def write(self, body):
        self.write_calls += 1
        if self.fake.write_error:
            raise self.fake.write_error
        return super().write(body)

    def close(self):
        if not self.closed:
            self.fake.closed_files.append((self.path, self.getvalue(), self.write_calls))
        super().close()
        if self.fake.close_error:
            raise self.fake.close_error


class FakeSMB:
    def __init__(self):
        self.connections, self.opened, self.closed_files = [], [], []
        self.options, self.open_errors = [], []
        self.connect_error = self.session_error = self.stat_error = self.write_error = self.close_error = None
        self.disconnect_error = None
        self.file_mode = stat.S_IFDIR
        self._pool = SimpleNamespace(Connection=self.make_connection)
        self.ClientConfig = lambda: SimpleNamespace(client_guid='synthetic-client-guid')

    def make_connection(self, client_guid, server, port, **options):
        item = Mock()
        item.connect.side_effect = self.connect_error
        item.disconnect.side_effect = self.disconnect_error
        self.connections.append((client_guid, server, port, options, item))
        return item

    def register_session(self, server, **options):
        self.options.append(options)
        if self.session_error:
            raise self.session_error

    def stat(self, folder, **options):
        self.options.append(options)
        if self.stat_error:
            raise self.stat_error
        return SimpleNamespace(st_mode=self.file_mode)

    def open_file(self, path, **options):
        self.options.append(options)
        self.opened.append((path, options))
        if self.open_errors:
            error = self.open_errors.pop(0)
            if error:
                raise error
        return FakeFile(self, path)


@override_settings(**LOCAL)
class SMBWriterTests(NoSockets, SimpleTestCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeSMB()
        fake_patch = patch.object(writer, 'smbclient', self.fake)
        fake_patch.start()
        self.addCleanup(fake_patch.stop)
        self.now = datetime(2026, 12, 10, 15, 4, 5, tzinfo=utc_timezone(timedelta(hours=-5)))
        self.body = b'"Exam","Participant"\r\n"Synthetic","Synthetic learner"\r\n'

    def write(self):
        return writer.write(FOLDER, ACCOUNT, PASSWORD, 23, self.body, now=self.now)

    def closed(self):
        for _, _, _, _, item in self.fake.connections:
            item.disconnect.assert_called()
        for options in self.fake.options:
            self.assertEqual(options['connection_cache'], {})

    def test_first_name_replaced_exclusive_one_write_closed_private_connections(self):
        self.assertEqual(self.write(), ('exam-23-passed-as400.csv', False))
        path, options = self.fake.opened[0]
        self.assertEqual(path, FOLDER + r'\exam-23-passed-as400.csv')
        self.assertEqual(options['mode'], 'wb')
        self.assertIsNone(options['share_access'])
        self.assertEqual(self.fake.closed_files, [(path, self.body, 1)])
        self.assertEqual(self.fake.connections[0][1:4], ('files.example.test', 445, {'require_signing': True}))
        self.fake.connections[0][4].connect.assert_called_once_with(timeout=15)
        for options in self.fake.options:
            self.assertEqual(options['username'], ACCOUNT)
            self.assertEqual(options['password'], PASSWORD)
            self.assertEqual(options['port'], 445)
            self.assertEqual(options['auth_protocol'], 'negotiate')
            self.assertEqual(options['connection_timeout'], 15)
            self.assertTrue(options['require_signing'])
            self.assertIs(options['connection_cache'], self.fake.options[0]['connection_cache'])
        self.closed()
        self.write()
        self.assertIsNot(self.fake.options[0]['connection_cache'], self.fake.options[-1]['connection_cache'])

    def test_each_file_reason_falls_back_to_exclusive_utc_second_name(self):
        for status in (0xC0000022, 0xC0000043, 0xC0000054, 0xC0000055, 0xC0000056, 0xC0000121):
            for error in (response_error(status), SMBOSError(status, FOLDER)):
                self.fake.opened.clear()
                self.fake.open_errors = [error]
                self.assertEqual(self.write(), ('exam-23-passed-as400-20261210-200405.csv', True))
                self.assertEqual([options['mode'] for _, options in self.fake.opened], ['wb', 'xb'])
                self.assertTrue(all(options['share_access'] is None for _, options in self.fake.opened))
                self.assertEqual(self.fake.closed_files[-1][1:], (self.body, 1))
                self.closed()

    def test_write_and_close_file_conflicts_fall_back_after_closing_primary(self):
        for where in ('write_error', 'close_error'):
            self.fake.opened.clear()
            self.fake.closed_files.clear()
            # Fail once, then clear the cause before the fallback is opened.
            original_open = self.fake.open_file
            def open_once(path, *, where=where, original_open=original_open, **options):
                if options['mode'] == 'xb':
                    setattr(self.fake, where, None)
                return original_open(path, **options)
            setattr(self.fake, where, SMBOSError(0xC0000043, FOLDER))
            with patch.object(self.fake, 'open_file', side_effect=open_once):
                self.assertTrue(self.write()[1])
            self.assertEqual(len(self.fake.closed_files), 2)
            self.assertEqual(self.fake.closed_files[-1][1:], (self.body, 1))
            self.closed()

    def test_connection_and_signin_reasons_never_fall_back_and_are_closed(self):
        for where in ('connect_error', 'session_error', 'stat_error'):
            for error, code in ((TimeoutError(PASSWORD), 'unreachable'),
                                (response_error(0xC000006D), 'refused'),
                                (SMBOSError(0xC0000022, FOLDER), 'denied')):
                setattr(self.fake, where, error)
                with self.assertRaises(writer.FolderError) as caught:
                    self.write()
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(str(caught.exception), code)
                self.assertEqual(self.fake.opened, [])
                self.closed()
                setattr(self.fake, where, None)

    def test_all_ntstatus_codes_both_raw_and_wrapped(self):
        expected = {
            # No such user, wrong password, failed/restricted logon, hours/workstation,
            # expired password, disabled/expired/locked account, password must change.
            'refused': (0xC0000064, 0xC000006A, 0xC000006D, 0xC000006E, 0xC000006F,
                        0xC0000070, 0xC0000071, 0xC0000072, 0xC000015B, 0xC0000193,
                        0xC0000224, 0xC0000234),
            'unreachable': (0xC00000B5, 0xC00000BE, 0xC00000C9, 0xC0000236, 0xC000023D),
            'missing': (0xC000000F, 0xC0000034, 0xC000003A, 0xC00000CC, 0xC0000103),
            'denied': (0xC0000022, 0xC0000043, 0xC0000054, 0xC0000055, 0xC0000056,
                       0xC0000121, 0xC0000035, 0xC0000061, 0xC00000CA),
            'failed': (0xDEADBEEF,),
        }
        for code, statuses in expected.items():
            for status in statuses:
                for error in (response_error(status), SMBOSError(status, FOLDER)):
                    with self.subTest(code=code, status=hex(status)):
                        self.assertEqual(writer.error_code(error), code)

    def test_other_error_classification(self):
        for error, code in ((OSError(errno.ECONNREFUSED, PASSWORD), 'unreachable'),
                            (socket.gaierror(-2, 'synthetic unresolved server'), 'unreachable'),
                            (OSError(errno.EHOSTUNREACH, PASSWORD), 'unreachable'),
                            (TimeoutError(PASSWORD), 'unreachable'), (ConnectionResetError(), 'unreachable'),
                            (OSError(errno.ENOENT, FOLDER), 'missing'),
                            (PermissionError(PASSWORD), 'failed'),
                            (OSError(errno.EACCES, FOLDER), 'denied'),
                            (SMBAuthenticationError(PASSWORD), 'refused'), (RuntimeError(PASSWORD), 'failed')):
            self.assertEqual(writer.error_code(error), code)

    def test_failed_connection_from_the_transport_is_unreachable_and_ntlm_block_is_refused(self):
        # smbprotocol's transport raises ValueError from the socket error.
        for cause in (ConnectionRefusedError(errno.ECONNREFUSED, PASSWORD), socket.gaierror(-2, 'synthetic'),
                      OSError(errno.EHOSTUNREACH, PASSWORD), TimeoutError(PASSWORD)):
            error = ValueError(PASSWORD)
            error.__cause__ = cause
            self.assertEqual(writer.error_code(error), 'unreachable')
        self.assertEqual(writer.error_code(ValueError(PASSWORD)), 'failed')
        for error in (response_error(0xC0000418), SMBOSError(0xC0000418, FOLDER)):
            self.assertEqual(writer.error_code(error), 'refused')
        # Before sign-in, a failure without an SMB status (the library's negotiation timeout) is "not reached".
        self.fake.connect_error = RuntimeError(PASSWORD)
        with self.assertRaises(writer.FolderError) as caught:
            self.write()
        self.assertEqual(caught.exception.code, 'unreachable')
        self.assertEqual(self.fake.opened, [])
        self.closed()

    def test_timeout_closes_remaining_connections_when_first_worker_removes_its_cache(self):
        first, second = Mock(), Mock()
        caches = [{'a': first}, {'b': second}]
        first.disconnect.side_effect = lambda **kwargs: caches.pop(0)
        with (
            patch.object(writer, '_open', caches),
            patch.object(writer, '_stuck', None),
            patch.object(writer, 'threading'),
            self.assertRaises(writer.FolderError),
        ):
            writer.bounded(Mock())
        first.disconnect.assert_called_once_with(close=False)
        second.disconnect.assert_called_once_with(close=False)

    def test_a_server_that_stops_answering_is_cut_off_at_the_time_limit(self):
        release, entered = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def stalled(folder, **options):
            entered.set()
            release.wait(10)
            raise SMBOSError(0xC000020C, FOLDER)  # what the cut connection then reports

        self.fake.stat = stalled
        with patch.object(writer, 'LIMIT', 0.2):
            with self.assertRaises(writer.FolderError) as caught:
                self.write()
            self.assertEqual(caught.exception.code, 'unreachable')
            self.assertTrue(entered.is_set())
            # Cut from outside: the transport is closed without the graceful SMB close.
            self.fake.connections[0][4].disconnect.assert_called_with(close=False)
            # Until that task has ended no new connection is made, by a write or by a test.
            for again in (self.write, lambda: writer.test_folder(FOLDER, ACCOUNT, PASSWORD)):
                with self.assertRaises(writer.FolderError) as caught:
                    again()
                self.assertEqual(caught.exception.code, 'unreachable')
            self.assertEqual(len(self.fake.connections), 1)
            release.set()
            writer._stuck.join(5)
            self.assertFalse(writer._stuck.is_alive())
            self.assertEqual(writer._open, [])
            self.fake.stat = lambda folder, **options: SimpleNamespace(st_mode=stat.S_IFDIR)
            self.assertEqual(self.write(), ('exam-23-passed-as400.csv', False))
            self.assertEqual(len(self.fake.connections), 2)

    def test_nonfile_statuses_no_second_name_and_collision_no_overwrite(self):
        for status, code in ((0xC000006D, 'refused'), (0xC00000B5, 'unreachable'),
                             (0xC000003A, 'missing'), (0xDEADBEEF, 'failed')):
            self.fake.opened.clear()
            self.fake.open_errors = [response_error(status)]
            with self.assertRaises(writer.FolderError) as caught:
                self.write()
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(len(self.fake.opened), 1)
            self.closed()
        for status, code in ((0xC0000035, 'denied'), (0xC0000022, 'denied'),
                             (0xC000006D, 'refused'), (0xC00000B5, 'unreachable'),
                             (0xC000003A, 'missing'), (0xDEADBEEF, 'denied')):
            self.fake.open_errors = [response_error(0xC0000043), response_error(status)]
            with self.assertRaises(writer.FolderError) as caught:
                self.write()
            self.assertEqual(caught.exception.code, code)
            self.assertTrue(caught.exception.secondary)
            self.closed()

    def test_test_file_empty_delete_on_close_and_exclusive(self):
        writer.test_folder(FOLDER, ACCOUNT, PASSWORD)
        path, options = self.fake.opened[0]
        self.assertRegex(path[len(FOLDER):], r'^\\training-test-[a-f0-9]{8}\.tmp$')
        self.assertEqual(options['mode'], 'xb')
        self.assertIsNone(options['share_access'])
        self.assertEqual(options['create_options'], CreateOptions.FILE_DELETE_ON_CLOSE)
        self.assertEqual(options['desired_access'], FilePipePrinterAccessMask.FILE_WRITE_DATA | FilePipePrinterAccessMask.DELETE)
        self.assertEqual(self.fake.closed_files[0][1:], (b'', 0))
        self.closed()

    def test_missing_folder_is_not_created_and_test_failure_cleans_up(self):
        self.fake.file_mode = stat.S_IFREG
        for operation in (self.write, lambda: writer.test_folder(FOLDER, ACCOUNT, PASSWORD)):
            with self.assertRaises(writer.FolderError) as caught:
                operation()
            self.assertEqual(caught.exception.code, 'missing')
            self.assertEqual(self.fake.opened, [])
            self.closed()
        self.fake.file_mode = stat.S_IFDIR
        self.fake.open_errors = [SMBOSError(0xC0000022, FOLDER)]
        with self.assertRaises(writer.FolderError) as caught:
            writer.test_folder(FOLDER, ACCOUNT, PASSWORD)
        self.assertEqual(caught.exception.code, 'denied')
        self.closed()

    def test_failed_disconnect_still_forces_transport_close_without_logging_exception(self):
        self.fake.disconnect_error = [RuntimeError(PASSWORD), None]
        with self.assertNoLogs('training.results_folder'):
            self.write()
        self.assertEqual(self.fake.connections[0][4].disconnect.call_count, 2)
        self.fake.connections[0][4].disconnect.assert_called_with(close=False)
        self.closed()

    def test_every_connection_in_private_cache_is_closed_even_after_one_close_fails(self):
        extra = Mock()
        original_register = self.fake.register_session
        def register(server, **options):
            options['connection_cache']['other.example.test:445'] = extra
            original_register(server, **options)
        self.fake.disconnect_error = [RuntimeError(PASSWORD), None]
        self.fake.session_error = response_error(0xC000006D)
        with (
            patch.object(self.fake, 'register_session', side_effect=register),
            self.assertRaises(writer.FolderError),
        ):
            self.write()
        extra.disconnect.assert_called_once_with(timeout=15)
        self.closed()

    def test_provider_logs_do_not_reach_application_handlers(self):
        with self.assertNoLogs(level='DEBUG'):
            for name in ('smbprotocol.session', 'smbprotocol.connection', 'smbclient._io', 'spnego._ntlm'):
                logging.getLogger(name).warning(PASSWORD + FOLDER + ACCOUNT)


class FolderSchedulerTests(NoSockets, SimpleTestCase):
    def test_new_duty_runs_after_others_and_each_failure_is_isolated(self):
        names = ('call_command', 'complete_ended_sessions', 'produce_reminders',
                 'deliver_queued', 'scheduled_sync', 'deliver_passed_results')
        for failed in (None, *names):
            calls = []
            with ExitStack() as stack:
                for name in names:
                    def duty(*args, name=name, calls=calls, failed=failed):
                        calls.append(name)
                        if name == failed:
                            raise RuntimeError(PASSWORD)
                    stack.enter_context(patch('training.management.commands.run_scheduler.' + name, side_effect=duty))
                if failed:
                    logs = stack.enter_context(self.assertLogs('training.notifications'))
                scheduler_tick()
                scheduler_tick()
                self.assertEqual(calls, list(names) * 2)
                if failed:
                    self.assertEqual(len(logs.output), 2)
                    self.assertNotIn(PASSWORD, str(logs.output))


@skipUnless(all(os.environ.get(name) for name in ('SMB_TEST_FOLDER', 'SMB_TEST_ACCOUNT', 'SMB_TEST_PASSWORD')),
            'Requires an explicitly configured throwaway SMB server')
@override_settings(**LOCAL)
class RealSMBTests(TestCase):
    """Owner-run only. Leaves CSV files in the throwaway folder; never deletes them."""
    def test_route_primary_locked_fallback_and_wrong_password(self):
        set_options(as400_results=True)
        import uuid

        import smbclient
        folder = folders.validate_folder(os.environ['SMB_TEST_FOLDER'])
        account = folders.validate_account(os.environ['SMB_TEST_ACCOUNT'])
        password = os.environ['SMB_TEST_PASSWORD']
        admin = User.objects.create_user('synthetic-smb-admin', role='admin')
        client = APIClient()
        client.force_authenticate(admin)
        self.assertEqual(client.put(BASE, {'account': account, 'password': password}, format='json').status_code, 200)
        # A real write refusal is intentionally surfaced only as a code/sentence.
        self.assertEqual(client.post(BASE + 'test/', {'folder': folder}, format='json').status_code, 200)
        exam_id = 1000000 + uuid.uuid4().int % 100000000
        body = csv_bytes(PASSED_COLUMNS, [], spreadsheet=False)
        name, secondary = writer.write(folder, account, password, exam_id, body)
        self.assertFalse(secondary)
        self.assertEqual(name, f'exam-{exam_id}-passed-as400.csv')
        with (
            writer.connection(folder, account, password) as options,
            smbclient.open_file(folder + '\\' + name, mode='rb', share_access='r', **options),
        ):
            fallback, secondary = writer.write(folder, account, password, exam_id, body)
        self.assertTrue(secondary)
        self.assertRegex(fallback, rf'^exam-{exam_id}-passed-as400-\d{{8}}-\d{{6}}\.csv$')
        client.put(BASE, {'account': account, 'password': 'synthetic-wrong-' + uuid.uuid4().hex}, format='json')
        ResultsFolderAccount.objects.update(tested_at=None)
        response = client.post(BASE + 'test/', {'folder': folder}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'detail': folders.MESSAGES['refused']})
        self.assertTrue(ResultsFolderAccount.objects.get().refused)
