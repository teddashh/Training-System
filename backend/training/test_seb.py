"""Protocol interoperability with ephemeral settings, never a real deployment key."""

import gzip
import json
import plistlib
import secrets
from datetime import timedelta
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Attempt, AuditEvent, Exam, Identity, Invitation, Question, User
from .services import hash_token


@patch.dict("os.environ", {"DEMO_MODE": "false"})
class BrowserPolicyTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user('seb-author', role='instructor')
        self.outsider = User.objects.create_user('seb-other', role='instructor')
        self.learner = User.objects.create_user('seb-student')
        self.exam = Exam.objects.create(owner=self.manager, title='Kiosk assessment', published=True, style='standard')
        self.q = Question.objects.create(exam=self.exam, type='essay', description='Report', allow_file_upload=True)
        self.client = APIClient()
        self.client.force_authenticate(self.manager)
        self.base = f'/api/exams/{self.exam.pk}/'
        self.policy = self.base + 'seb/'
        self.download = self.policy + 'download/'

    def configure(self, mode='generated', revision=0, **fields):
        return self.client.post(self.policy, {'mode': mode, 'revision': revision, **fields}, format='multipart')

    def guest(self):
        inv = Invitation.objects.create(
            exam=self.exam, created_by=self.manager, identity=Identity.objects.create(key='guest:seb'), token_hash=hash_token(secrets.token_urlsafe()),
            expires_at=timezone.now() + timedelta(hours=2))
        guest = APIClient()
        session = guest.session
        session['guest_invitation'] = str(inv.pk)
        session.save()
        return guest, inv

    def test_scope_generated_plist_and_download(self):
        self.assertEqual(self.client.get(self.download).status_code, 404)
        self.assertEqual(self.client.get(self.policy).data['mode'], 'off')
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.configure().status_code, 403)
        self.client.force_authenticate(self.manager)
        with override_settings(APP_BASE_PATH='/training', APP_ORIGIN='https://example.test'):
            saved = self.configure()
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.data['revision'], 1)
            self.assertEqual(self.configure('off', 0).status_code, 409)
            self.client.force_authenticate(self.learner)
            self.assertEqual(self.client.get(self.policy).status_code, 403)
            self.assertTrue(self.client.get(self.base).data['seb_required'])
            file = self.client.get(self.download)
            self.assertIn('no-store', file['Cache-Control'])
            self.assertIn('.seb', file['Content-Disposition'])
            settings = plistlib.loads(file.content)
            self.assertEqual(settings['startURL'], f'https://example.test/training/seb/{self.exam.pk}')
            self.assertTrue(settings['sendBrowserExamKey'])
            self.assertTrue(settings['allowDownUploads'])
            self.assertNotIn('configKey', settings)
        self.exam.audience = 'course'
        self.exam.save()
        self.assertEqual(self.client.get(self.download).status_code, 403)
        guest, inv = self.guest()
        self.assertTrue(guest.get('/api/guest/exam/').data['seb_required'])
        self.assertEqual(guest.get(self.download).status_code, 200)
        inv.revoked = True
        inv.save()
        self.assertEqual(guest.get(self.download).status_code, 403)

    def test_custom_requires_password_protected_exam_file_and_write_only_config_key(self):
        key = secrets.token_hex(32)
        opaque = gzip.compress(b'pswd' + secrets.token_bytes(128))
        for payload, value in [(opaque, ''), (opaque, 'x' * 64), (b'plain', key),
                               (gzip.compress(b'pwcc' + secrets.token_bytes(128)), key),
                               (gzip.compress(b'pswd' + b'x' * 2**21), key)]:
            response = self.configure('custom', file=SimpleUploadedFile('test.seb', payload), config_key=value)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(key, str(response.data))
        response = self.configure('custom', file=SimpleUploadedFile('test.seb', opaque), config_key=key)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(self.download).content, opaque)
        self.assertNotIn(key, str(list(AuditEvent.objects.values())))
        self.assertNotIn(key, str(self.client.get(self.base).data))
        self.assertNotIn(key, str(self.client.get(self.policy).data))
        self.assertNotIn(key, str(response.data))
        from .models import ExamBrowserProfile
        self.assertNotIn(key, ExamBrowserProfile.objects.get(exam=self.exam).encrypted_key)
        self.assertEqual(self.configure('off', 1).status_code, 200)
        self.assertFalse(ExamBrowserProfile.objects.exists())
        self.assertFalse(Attempt.objects.exists())

    def test_copy_requires_its_own_published_policy(self):
        from .duplication import duplicate_exam

        self.assertEqual(self.configure().status_code, 200)
        self.exam.refresh_from_db()
        clone = duplicate_exam(self.exam, self.manager)
        self.assertFalse(clone.published)
        self.assertEqual(clone.seb_mode, 'generated')
        self.assertNotEqual(plistlib.loads(self.client.get(f'/api/exams/{clone.pk}/seb/download/').content)['startURL'],
                            plistlib.loads(self.client.get(self.download).content)['startURL'])

    def setup_policy(self):
        from hashlib import sha256

        self.assertEqual(self.configure().status_code, 200)
        document = plistlib.loads(self.client.get(self.download).content)
        ordered = dict(sorted(document.items(), key=lambda entry: entry[0].casefold()))
        self.config = sha256(json.dumps(ordered, separators=(',', ':')).encode('utf-8')).hexdigest()
        self.client.force_authenticate(self.learner)
        self.start = self.base + 'start/'

    def proof(self, path, *, page=False):
        from hashlib import sha256

        from django.conf import settings
        url = settings.APP_ORIGIN + settings.APP_BASE_PATH + path.split('#')[0]
        proof = sha256((url + self.config).encode('utf-8')).hexdigest()
        if page:
            return {'HTTP_X_TRAINING_SEB_CONFIGKEYHASH': proof, 'HTTP_REFERER': url}
        return {'HTTP_X_SAFEEXAMBROWSER_CONFIGKEYHASH': proof}

    @override_settings(APP_ORIGIN='https://example.test', APP_BASE_PATH='/training')
    def test_header_protocol_checks_session_paths_before_charging_and_writing(self):
        self.setup_policy()
        self.assertEqual(self.client.post(self.start, {}).status_code, 403)
        other = self.proof(self.start)
        self.assertEqual(self.client.post(self.start + '?page=1', {}, **other).status_code, 403)
        self.assertFalse(Attempt.objects.exists())
        response = self.client.post(self.start + '?page=1', {}, **self.proof(self.start + '?page=1'))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data['seb_required'])
        self.assertNotIn(self.config, str(response.data))
        self.assertEqual(self.client.post(self.start, {}).status_code, 403)
        attempt = Attempt.objects.get()
        url = f'/api/attempts/{attempt.pk}/'
        heartbeat = url + 'heartbeat/'
        data = {'answers': {str(self.q.pk): 'independent work'}}
        denied = self.client.get(url)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.data['code'], 'seb_required')
        self.assertEqual(str(denied.data['exam_id']), str(self.exam.pk))
        self.assertNotIn('questions', denied.data)
        self.assertEqual(self.client.patch(url, data, format='json').status_code, 403)
        self.assertEqual(self.client.post(heartbeat, {}, **other).status_code, 403)
        self.assertEqual(self.client.post(url, data, format='json').status_code, 403)
        attempt.refresh_from_db()
        self.assertEqual(attempt.answers, {})
        self.assertEqual(attempt.status, 'in_progress')
        self.assertEqual(self.client.get(url, **self.proof(url)).status_code, 200)
        self.assertEqual(self.client.post(heartbeat, {}, **self.proof(heartbeat)).status_code, 200)
        self.assertEqual(self.client.patch(url, data, format='json', **self.proof(url)).status_code, 200)
        self.client.force_authenticate(self.manager)
        self.assertEqual(self.configure('off', 1).status_code, 409)
        self.client.force_authenticate(self.learner)
        self.assertEqual(self.client.post(url, data, format='json', **self.proof(url)).status_code, 200)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_guest_internal_runs_current_invite_and_javascript_page_proof(self):
        self.exam.style = 'internal'
        self.exam.save(update_fields=['style'])
        self.setup_policy()
        guest, inv = self.guest()
        self.assertEqual(guest.post('/api/guest/exam/', {}).status_code, 403)
        inv.refresh_from_db()
        self.assertEqual(inv.used, 0)
        self.assertFalse(Attempt.objects.exists())
        response = guest.post('/api/guest/exam/', {}, **self.proof('/invite', page=True))
        self.assertEqual(response.status_code, 200, response.data)
        attempt = Attempt.objects.get()
        path = f'/api/attempts/{attempt.pk}/'
        run = {'HTTP_X_ATTEMPT_RUN': response.data['run']}
        self.assertEqual(guest.get(path, **run).status_code, 403)
        self.assertEqual(guest.get(path, **run, **self.proof('/invite', page=True)).status_code, 403)
        headers = self.proof(f'/attempt/{attempt.pk}?guest=1', page=True)
        self.assertEqual(guest.get(path, **run, **headers).status_code, 200)
        inv.revoked = True
        inv.save()
        self.assertEqual(guest.get(path, **run, **headers).status_code, 403)

    def test_direct_files_bound_to_browser_and_no_phone_grant(self):
        uploaded = self.client.post('/api/question-attachments/', {
            'file': SimpleUploadedFile('sample.txt', b'read'),
        }, format='multipart')
        self.q.attachments = uploaded.data
        self.q.save()
        self.setup_policy()
        started = self.client.post(self.start, {}, **self.proof(self.start)).data
        base = f"/api/attempts/{started['id']}/questions/{self.q.pk}/"
        attachment = base + 'attachments/' + uploaded.data[0]['key'] + '/'
        self.assertEqual(self.client.get(attachment).status_code, 403)
        self.assertEqual(self.client.get(attachment, **self.proof(attachment)).content, b'read')
        answer = base + 'answer/'
        for headers, expected in (({}, 403), (self.proof(answer), 200)):
            result = self.client.post(answer, {'file': SimpleUploadedFile('answer.txt', b'work')},
                                      format='multipart', **headers)
            self.assertEqual(result.status_code, expected)
        self.assertEqual(self.client.get(answer).status_code, 403)
        self.assertEqual(self.client.delete(answer).status_code, 403)
        self.assertEqual(self.client.post(base + 'phone/', {}, **self.proof(base + 'phone/')).status_code, 403)
        self.assertEqual(self.client.get(answer, **self.proof(answer)).content, b'work')

    def test_custom_key_failure_and_demo_writes_fail_closed(self):
        from .models import ExamBrowserProfile
        self.config = secrets.token_hex(32)
        data = gzip.compress(b'pswd' + secrets.token_bytes(128))
        with patch.dict('os.environ', {'DEMO_MODE': 'true'}):
            self.assertEqual(self.configure().status_code, 403)
        self.assertEqual(self.configure('custom', config_key=self.config,
                                        file=SimpleUploadedFile('test.seb', data)).status_code, 200)
        self.client.force_authenticate(self.learner)
        self.start = self.base + 'start/'
        response = self.client.post(self.start, {}, **self.proof(self.start))
        self.assertEqual(response.status_code, 200)
        ExamBrowserProfile.objects.filter(exam=self.exam).update(encrypted_key='corrupt')
        self.assertEqual(self.client.post(self.start, {}, **self.proof(self.start)).status_code, 403)
